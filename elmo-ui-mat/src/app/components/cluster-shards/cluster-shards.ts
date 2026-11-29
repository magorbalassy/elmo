import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, debounceTime, distinctUntilChanged, forkJoin, map, merge, of, skip, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, ICellRendererParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { SelectSearchComponent, matchesSearch } from '../select-search/select-search';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';
import { formatDuration } from '../cluster-tasks/cluster-tasks';
import { ExplainTarget, ShardExplainComponent } from './shard-explain';
import { UNASSIGNED_REASONS } from '../../shared/shards';

// Shard as returned by the shards endpoints (prepared in backend/collector.py)
export interface Shard {
  index: string;
  shard: number;
  prirep: 'p' | 'r';
  state: string;
  docs?: number | null;
  store?: number | null;
  node?: string | null;
  relocating_to?: string | null;
  unassigned_reason?: string | null;
  unassigned_for?: number | null;
  unassigned_details?: string | null;
}

interface Recovery {
  index: string;
  shard: number;
  type: string;
  stage: string;
  source_node?: string | null;
  target_node: string;
  time_ms?: number | null;
  files_percent?: number | null;
  bytes_percent?: number | null;
  bytes_total?: number | null;
  bytes_recovered?: number | null;
  translog_percent?: number | null;
  bytes_per_sec?: number | null;
}

interface ShardsSummary {
  total: number;
  primaries: number;
  states: Record<string, number>;
  unassigned_primaries: number;
  unassigned_reasons: Record<string, number>;
  problems_total: number;
  problems: Shard[];
  recoveries: Recovery[];
  poll_interval: number;
  collected_at: number;
}

interface ShardList {
  total: number;
  matching: number;
  limit: number;
  shards: Shard[];
  nodes: string[];
}

export const SHARD_LIMITS = [100, 500, 1000, 5000];
export const SHARD_STATES = ['STARTED', 'UNASSIGNED', 'INITIALIZING', 'RELOCATING'];

function stateCell(s?: Shard): string {
  if (!s) return '';
  const cls = s.state === 'UNASSIGNED' ? (s.prirep === 'p' ? 'state-red' : 'state-yellow') : s.state === 'STARTED' ? '' : 'state-moving';
  return `<span class="${cls}">${escapeHtml(s.state)}</span>`;
}

function nodeCell(s?: Shard): string {
  if (!s?.node) return '<span class="muted">-</span>';
  return escapeHtml(s.node) + (s.relocating_to ? ` <span class="muted">→</span> ${escapeHtml(s.relocating_to)}` : '');
}

function percentBar(value?: number | null): string {
  if (value === null || value === undefined || value < 0) return '-';
  return `<div class="cell-bar"><div class="bar"><div class="fill" style="width:${Math.min(value, 100)}%"></div></div>`
    + `<span class="cell-value">${value.toFixed(1)}%</span></div>`;
}

@Component({
  selector: 'app-cluster-shards',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    AgGridAngular,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatTooltipModule,
    RefreshControlComponent,
    SelectSearchComponent,
    ShardExplainComponent
  ],
  templateUrl: './cluster-shards.html',
  styleUrl: './cluster-shards.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class ClusterShardsComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private themeService = inject(ThemeService);

  polling = new ClusterPolling();
  uuid = signal('');

  readonly limits = SHARD_LIMITS;
  readonly states = SHARD_STATES;
  readonly reasonHelp = UNASSIGNED_REASONS;

  // Problems table: filter by unassigned reason (chip click)
  reasonFilter = signal('');
  // All shards table: filters applied by the backend
  search = signal('');
  stateFilter = signal('');
  nodeFilter = signal('');
  nodeSearch = signal('');
  shownNodes = computed(() => (this.list()?.nodes ?? []).filter(n => matchesSearch(this.nodeSearch(), n)));
  limit = signal<number>(loadSetting('shards.limit', 500));

  summary = signal<ShardsSummary | null>(null);
  list = signal<ShardList | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);
  explain = signal<ExplainTarget | null>(null);

  theme = computed(() => gridTheme(this.themeService.isDark()));
  reasons = computed(() => Object.entries(this.summary()?.unassigned_reasons ?? {}).map(([reason, count]) => ({ reason, count })));
  problems = computed(() => {
    const reason = this.reasonFilter();
    const all = this.summary()?.problems ?? [];
    return reason ? all.filter(s => s.state === 'UNASSIGNED' && (s.unassigned_reason || 'unknown') === reason) : all;
  });
  count = (state: string) => this.summary()?.states[state] ?? 0;

  readonly bytes = formatBytes;
  readonly duration = formatDuration;
  readonly getShardId = (p: GetRowIdParams<Shard>) =>
    `${p.data.index}/${p.data.shard}/${p.data.prirep}/${p.data.node ?? ''}/${p.data.state}/${p.data.unassigned_for ?? ''}`;
  readonly getRecoveryId = (p: GetRowIdParams<Recovery>) => `${p.data.index}/${p.data.shard}/${p.data.target_node}`;
  readonly defaultColDef: ColDef = { sortable: true, resizable: true };

  private readonly indexCol: ColDef<Shard> = { field: 'index', headerName: 'Index', flex: 1, minWidth: 220, tooltipField: 'index' };
  private readonly shardCol: ColDef<Shard> = { field: 'shard', headerName: 'Shard', type: 'numericColumn', width: 80 };
  private readonly prirepCol: ColDef<Shard> = {
    field: 'prirep', headerName: 'Copy', width: 85, valueFormatter: p => p.value === 'p' ? 'primary' : 'replica',
  };
  private readonly stateCol: ColDef<Shard> = {
    field: 'state', headerName: 'State', width: 125, cellRenderer: (p: ICellRendererParams<Shard>) => stateCell(p.data),
  };
  private readonly nodeCol: ColDef<Shard> = {
    field: 'node', headerName: 'Node', width: 260, cellRenderer: (p: ICellRendererParams<Shard>) => nodeCell(p.data),
    tooltipValueGetter: p => p.data?.relocating_to ? `Relocating from ${p.data.node} to ${p.data.relocating_to}` : p.data?.node ?? '',
  };

  readonly problemColumns: ColDef<Shard>[] = [
    this.indexCol, this.shardCol, this.prirepCol, this.stateCol,
    {
      field: 'unassigned_reason', headerName: 'Reason', width: 170,
      tooltipValueGetter: p => p.value ? UNASSIGNED_REASONS[p.value] ?? p.value : '',
    },
    {
      field: 'unassigned_for', headerName: 'Unassigned for', type: 'numericColumn', width: 125,
      valueFormatter: p => p.value === null || p.value === undefined ? '-' : formatDuration(p.value),
    },
    this.nodeCol,
    {
      field: 'unassigned_details', headerName: 'Details', width: 260, tooltipField: 'unassigned_details',
      cellRenderer: (p: ICellRendererParams<Shard>) => p.value ? `<span class="mono">${escapeHtml(p.value)}</span>` : '',
    },
  ];

  readonly shardColumns: ColDef<Shard>[] = [
    this.indexCol, this.shardCol, this.prirepCol, this.stateCol,
    {
      field: 'docs', headerName: 'Docs', type: 'numericColumn', width: 120,
      valueFormatter: p => p.value === null || p.value === undefined ? '-' : p.value.toLocaleString(),
    },
    {
      field: 'store', headerName: 'Size', type: 'numericColumn', width: 100, sort: 'desc',
      valueFormatter: p => formatBytes(p.value),
    },
    this.nodeCol,
  ];

  readonly recoveryColumns: ColDef<Recovery>[] = [
    { field: 'index', headerName: 'Index', flex: 1, minWidth: 200, tooltipField: 'index' },
    { field: 'shard', headerName: 'Shard', type: 'numericColumn', width: 80 },
    {
      field: 'type', headerName: 'Type', width: 130,
      headerTooltip: 'peer: copied from another node (replica build, relocation); existing_store: local data after a restart; snapshot: restore; empty_store: new primary',
    },
    { field: 'stage', headerName: 'Stage', width: 100, headerTooltip: 'init → index (copying files) → verify_index → translog (replaying operations) → finalize → done' },
    {
      colId: 'nodes', headerName: 'From → to', width: 280,
      valueGetter: p => `${p.data?.source_node ?? '-'} → ${p.data?.target_node ?? '-'}`,
    },
    {
      field: 'bytes_percent', headerName: 'Bytes', width: 140, cellRenderer: (p: ICellRendererParams<Recovery>) => percentBar(p.value),
      tooltipValueGetter: p => `${formatBytes(p.data?.bytes_recovered)} of ${formatBytes(p.data?.bytes_total)}`,
    },
    { field: 'files_percent', headerName: 'Files', width: 140, cellRenderer: (p: ICellRendererParams<Recovery>) => percentBar(p.value) },
    {
      field: 'translog_percent', headerName: 'Translog', width: 140, cellRenderer: (p: ICellRendererParams<Recovery>) => percentBar(p.value),
    },
    { field: 'bytes_total', headerName: 'Size', type: 'numericColumn', width: 95, valueFormatter: p => formatBytes(p.value) },
    {
      field: 'bytes_per_sec', headerName: 'Speed', type: 'numericColumn', width: 100,
      headerTooltip: 'Average since the recovery started (recovered bytes / elapsed time)',
      valueFormatter: p => p.value === null || p.value === undefined ? '-' : `${formatBytes(p.value)}/s`,
    },
    {
      field: 'time_ms', headerName: 'Elapsed', type: 'numericColumn', width: 100, sort: 'desc',
      valueFormatter: p => formatDuration(p.value),
    },
  ];

  constructor() {
    effect(() => saveSetting('shards.limit', this.limit()));

    // Filters of the all shards table: ask the backend again (it filters its cached sample, no ES call)
    const listParams = computed(() => ({ limit: this.limit(), search: this.search().trim(), state: this.stateFilter(), node: this.nodeFilter() }));
    const listChanges$ = toObservable(listParams).pipe(skip(1), debounceTime(300), distinctUntilChanged((a, b) => JSON.stringify(a) === JSON.stringify(b)));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.summary.set(null);
        this.list.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.reasonFilter.set('');
        this.search.set('');
        this.stateFilter.set('');
        this.nodeFilter.set('');
        this.explain.set(null);
      }),
      switchMap(uuid => merge(
        this.polling.ticks$.pipe(map(manual => ({ manual, summary: true }))),
        listChanges$.pipe(map(() => ({ manual: false, summary: false }))),
      ).pipe(
        switchMap(({ manual, summary }) => {
          this.fetching.set(true);
          const failed = of({ success: false, error: 'Failed to connect to backend' } as StandardResponse);
          return forkJoin({
            summary: summary ? this.backend.getShards(uuid, manual).pipe(catchError(() => failed)) : of(null),
            list: this.backend.getShardList(uuid, manual, listParams()).pipe(catchError(() => failed)),
          });
        })
      )),
      takeUntilDestroyed()
    ).subscribe(({ summary, list }) => {
      this.fetching.set(false);
      const failed = [summary, list].find(r => r && !r.success);
      if (failed) {
        this.error.set(failed.error || 'Failed to load shards');
        return;
      }
      if (summary) {
        this.polling.sync(summary.data);
        this.summary.set(summary.data);
        this.lastUpdated.set(new Date(summary.data.collected_at * 1000));
      }
      this.list.set(list!.data);
      this.error.set('');
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  toggleReason(reason: string): void {
    this.reasonFilter.update(r => r === reason ? '' : reason);
  }

  hasFilters(): boolean {
    return !!this.search() || !!this.stateFilter() || !!this.nodeFilter();
  }

  clearFilters(): void {
    this.search.set('');
    this.stateFilter.set('');
    this.nodeFilter.set('');
  }

  onShardClicked(e: RowClickedEvent<Shard>): void {
    const s = e.data;
    if (!s) return;
    this.explain.set({ index: s.index, shard: s.shard, primary: s.prirep === 'p', node: s.state === 'UNASSIGNED' ? null : s.node ?? null });
  }
}
