import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, debounceTime, distinctUntilChanged, map, merge, of, skip, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, ICellRendererParams, IRowNode, PostSortRowsParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, IndexFilters, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';
import { formatRate } from '../../shared/nodes';
import { IndexDetailComponent } from './index-detail';

// Row of GET /api/clusters/{uuid}/indices (prepared in backend/index_summary.py): an index, or (view "streams")
// a data stream with its backing indices in `children`
export interface IndexRow {
  kind: 'index' | 'stream';
  index: string;
  health?: string | null;
  status?: string | null;
  pri?: number | null;
  rep?: number | null;
  docs?: number | null;
  docs_deleted?: number | null;
  store?: number | null;
  pri_store?: number | null;
  created?: number | null;
  data_stream?: string | null;
  is_write?: boolean;
  system?: boolean;
  index_rate?: number | null;
  search_rate?: number | null;
  backing?: number;
  write_index?: string | null;
  ilm_policy?: string | null;
  template?: string | null;
  children?: IndexRow[];
}

interface IndicesData {
  total: number;
  health: Record<string, number>;
  status: Record<string, number>;
  data_streams: number;
  system: number;
  store: number;
  docs: number;
  matching: number;
  limit: number;
  rows: IndexRow[];
  rates: boolean;
  poll_interval: number;
  collected_at: number;
}

// Grid row: a top-level row, or a backing index of an expanded data stream (parent = stream name)
type GridRow = IndexRow & { parent?: string };

export const INDEX_LIMITS = [100, 500, 1000, 5000];
export const INDEX_SORTS = [
  { value: 'size', label: 'Size' },
  { value: 'docs', label: 'Docs' },
  { value: 'index_rate', label: 'Indexing rate' },
  { value: 'search_rate', label: 'Search rate' },
];

const HEALTH_COLORS: Record<string, string> = { green: '#43a047', yellow: '#fbc02d', red: '#e53935' };

function healthDot(health?: string | null): string {
  return health ? `<span class="dot" style="background:${HEALTH_COLORS[health] ?? '#9e9e9e'}" title="${escapeHtml(health)}"></span>` : '';
}

@Component({
  selector: 'app-cluster-indices',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    AgGridAngular,
    MatButtonModule,
    MatButtonToggleModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatTooltipModule,
    RefreshControlComponent,
    IndexDetailComponent
  ],
  templateUrl: './cluster-indices.html',
  styleUrl: './cluster-indices.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class ClusterIndicesComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private themeService = inject(ThemeService);

  // The refresh select changes the index list and the index rates intervals together
  polling = new ClusterPolling(this.backend, 'indices', 30, ['index_stats']);
  uuid = signal('');

  readonly limits = INDEX_LIMITS;
  readonly sorts = INDEX_SORTS;

  view = signal<'flat' | 'streams'>(loadSetting('indices.view', 'flat'));
  hideSystem = signal<boolean>(loadSetting('indices.hideSystem', true));
  writeOnly = signal<boolean>(loadSetting('indices.writeOnly', false));
  rates = signal<boolean>(loadSetting('indices.rates', false));
  sort = signal<IndexFilters['sort']>(loadSetting('indices.sort', 'size'));
  limit = signal<number>(loadSetting('indices.limit', 500));
  search = signal('');
  health = signal('');
  expanded = signal<Set<string>>(new Set());

  data = signal<IndicesData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);
  detail = signal<string | null>(null);

  theme = computed(() => gridTheme(this.themeService.isDark()));
  rows = computed<GridRow[]>(() => {
    const open = this.expanded();
    return (this.data()?.rows ?? []).flatMap(r =>
      r.kind === 'stream' && open.has(r.index) ? [r, ...(r.children ?? []).map(c => ({ ...c, parent: r.index }))] : [r]);
  });
  columns = computed<ColDef<GridRow>[]>(() => this.buildColumns(this.view(), !!this.data()?.rates));

  readonly bytes = formatBytes;
  readonly getRowId = (p: GetRowIdParams<GridRow>) => `${p.data.kind}/${p.data.parent ?? ''}/${p.data.index}`;
  readonly defaultColDef: ColDef<GridRow> = { sortable: true, resizable: true };

  // Backing indices stay right below their data stream, whatever the sort
  readonly postSortRows = (p: PostSortRowsParams<GridRow>) => {
    const children = new Map<string, IRowNode<GridRow>[]>();
    const top: IRowNode<GridRow>[] = [];
    for (const n of p.nodes) {
      if (n.data?.parent) {
        children.set(n.data.parent, [...(children.get(n.data.parent) ?? []), n]);
      } else {
        top.push(n);
      }
    }
    p.nodes.length = 0;
    for (const n of top) p.nodes.push(n, ...(n.data?.kind === 'stream' ? children.get(n.data.index) ?? [] : []));
  };

  constructor() {
    effect(() => saveSetting('indices.view', this.view()));
    effect(() => saveSetting('indices.hideSystem', this.hideSystem()));
    effect(() => saveSetting('indices.writeOnly', this.writeOnly()));
    effect(() => saveSetting('indices.rates', this.rates()));
    effect(() => saveSetting('indices.sort', this.sort()));
    effect(() => saveSetting('indices.limit', this.limit()));

    // Changing a filter asks the backend again (it filters its cached samples; rates on: index stats too)
    const params = computed<IndexFilters>(() => ({
      limit: this.limit(), search: this.search().trim(), health: this.health(), hideSystem: this.hideSystem(),
      writeOnly: this.writeOnly(), view: this.view(), sort: this.sort(), rates: this.rates(),
    }));
    const paramChanges$ = toObservable(params).pipe(
      skip(1), debounceTime(300), distinctUntilChanged((a, b) => JSON.stringify(a) === JSON.stringify(b)), map(() => false));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.search.set('');
        this.health.set('');
        this.expanded.set(new Set());
        this.detail.set(null);
      }),
      switchMap(uuid => merge(this.polling.ticks$, paramChanges$).pipe(
        switchMap(manual => {
          this.fetching.set(true);
          return this.backend.getIndices(uuid, manual, params()).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        this.polling.sync(res.data.poll_interval);
        this.data.set(res.data);
        this.lastUpdated.set(new Date(res.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load indices');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  hasFilters(): boolean {
    return !!this.search() || !!this.health();
  }

  clearFilters(): void {
    this.search.set('');
    this.health.set('');
  }

  healthCount(health: string): number {
    return this.data()?.health[health] ?? 0;
  }

  onRowClicked(e: RowClickedEvent<GridRow>): void {
    const r = e.data;
    if (!r) return;
    if (r.kind === 'stream') {
      this.expanded.update(set => {
        const next = new Set(set);
        next.has(r.index) ? next.delete(r.index) : next.add(r.index);
        return next;
      });
      e.api.refreshCells({ rowNodes: [e.node], force: true });
    } else {
      this.detail.set(r.index);
    }
  }

  private buildColumns(view: 'flat' | 'streams', rates: boolean): ColDef<GridRow>[] {
    const num = (v: number | null | undefined) => v === null || v === undefined ? '-' : v.toLocaleString();
    return [
      { field: 'health', headerName: '', width: 44, resizable: false, pinned: 'left', cellRenderer: (p: ICellRendererParams<GridRow>) => healthDot(p.value) },
      {
        field: 'index', headerName: view === 'streams' ? 'Data stream / index' : 'Index', flex: 1, minWidth: 280, pinned: 'left',
        cellRenderer: (p: ICellRendererParams<GridRow>) => this.nameCell(p.data),
        tooltipValueGetter: p => p.data?.kind === 'stream'
          ? `Data stream, write index ${p.data.write_index ?? '-'}, ILM policy ${p.data.ilm_policy ?? '-'}, template ${p.data.template ?? '-'}`
          : p.data?.index,
      },
      { field: 'data_stream', headerName: 'Data stream', width: 220, hide: view === 'streams', tooltipField: 'data_stream', valueFormatter: p => p.value ?? '' },
      { field: 'status', headerName: 'Status', width: 85, cellClassRules: { 'cell-warn': p => p.value === 'close' } },
      {
        colId: 'shards', headerName: 'Pri / rep', width: 90, sortable: false,
        valueGetter: p => p.data?.kind === 'stream' ? '' : `${p.data?.pri ?? '-'} / ${p.data?.rep ?? '-'}`,
        headerTooltip: 'Primary shards / replicas per primary',
      },
      { field: 'docs', headerName: 'Docs', type: 'numericColumn', width: 120, valueFormatter: p => num(p.value), headerTooltip: 'Documents (primaries, nested documents not counted)' },
      { field: 'docs_deleted', headerName: 'Deleted', type: 'numericColumn', width: 100, valueFormatter: p => num(p.value), headerTooltip: 'Deleted documents not merged away yet' },
      { field: 'store', headerName: 'Size', type: 'numericColumn', width: 100, valueFormatter: p => formatBytes(p.value), headerTooltip: 'All copies (primaries + replicas)' },
      { field: 'pri_store', headerName: 'Primaries', type: 'numericColumn', width: 100, valueFormatter: p => formatBytes(p.value), headerTooltip: 'Primaries only' },
      {
        field: 'index_rate', headerName: 'Indexing/s', type: 'numericColumn', width: 105, hide: !rates,
        valueFormatter: p => formatRate(p.value), headerTooltip: 'Documents indexed per second (primaries), since the previous refresh',
      },
      {
        field: 'search_rate', headerName: 'Search/s', type: 'numericColumn', width: 100, hide: !rates,
        valueFormatter: p => formatRate(p.value), headerTooltip: 'Search queries per second (all shard copies: one search on a 5 shard index counts 5), since the previous refresh',
      },
      {
        field: 'created', headerName: 'Created', width: 150,
        valueFormatter: p => p.value ? new Date(p.value).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : '-',
        headerTooltip: 'Creation time (data stream: its newest matching backing index)',
      },
    ];
  }

  private nameCell(r?: GridRow): string {
    if (!r) return '';
    if (r.kind === 'stream') {
      const open = this.expanded().has(r.index);
      return `<span class="expander">${open ? '▾' : '▸'}</span> <b>${escapeHtml(r.index)}</b>`
        + ` <span class="tag">stream</span> <span class="muted">${r.backing} ${r.backing === 1 ? 'index' : 'indices'}</span>`;
    }
    const write = r.is_write ? ' <span class="tag write" title="Write index of its data stream">write</span>' : '';
    return `<span class="${r.parent ? 'child' : ''}">${escapeHtml(r.index)}</span>${write}`;
  }
}
