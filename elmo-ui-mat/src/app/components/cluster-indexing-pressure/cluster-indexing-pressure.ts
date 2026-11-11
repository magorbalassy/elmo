import { Component, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, ICellRendererParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { NodeDrawerService } from '../../services/node-drawer';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';
import { HEAP_THRESHOLDS, formatRate, groupInfo, levelColor } from '../../shared/nodes';

// Node as returned by GET /api/clusters/{uuid}/nodes/pressure (prepared in backend/pressure_summary.py)
interface PressureNode {
  id: string;
  name: string;
  ip?: string;
  roles: string[];
  role_letters: string;
  group: string;
  can_index: boolean;          // hot / content / generic data role
  recently_active: boolean;    // did indexing work in the last 5 minutes
  last_active?: number | null; // epoch ms
  limit?: number;
  coordinating?: number;
  primary?: number;
  replica?: number;
  all?: number;
  percent?: number | null;
  coordinating_primary_percent?: number | null;
  replica_percent?: number | null;
  rejections_rate?: number | null;
  coordinating_rejections_rate?: number | null;
  primary_rejections_rate?: number | null;
  replica_rejections_rate?: number | null;
  rejections_total: number;
  heap_percent?: number | null;
}

// Use of the limit: orange from 50%, red from 80% (rejections start at 100%)
export const PRESSURE_THRESHOLDS = { warn: 50, danger: 80 };

function bar(value: number | null | undefined, thresholds: { warn: number; danger: number }): string {
  if (value === null || value === undefined) return '-';
  return `<div class="cell-bar"><div class="bar"><div class="fill" style="width:${Math.min(value, 100)}%;background:${levelColor(value, thresholds)}"></div></div>`
    + `<span class="cell-value">${Math.round(value)}%</span></div>`;
}

@Component({
  selector: 'app-cluster-indexing-pressure',
  standalone: true,
  imports: [
    CommonModule,
    AgGridAngular,
    MatButtonModule,
    MatExpansionModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    MatTooltipModule,
    RefreshControlComponent
  ],
  templateUrl: './cluster-indexing-pressure.html',
  styleUrl: './cluster-indexing-pressure.scss'
})
export class ClusterIndexingPressureComponent {
  private route = inject(ActivatedRoute);
  private backend = inject(BackendService);
  private themeService = inject(ThemeService);
  private drawer = inject(NodeDrawerService);

  polling = new ClusterPolling(this.backend, 'pressure', 10);
  uuid = signal('');
  indexingOnly = signal<boolean>(loadSetting('pressure.indexingOnly', true));

  loading = signal(true);
  fetching = signal(false);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  nodes = signal<PressureNode[]>([]);

  theme = computed(() => gridTheme(this.themeService.isDark()));
  shown = computed(() => this.indexingOnly() ? this.nodes().filter(n => n.can_index || n.recently_active) : this.nodes());
  hiddenCount = computed(() => this.nodes().length - this.shown().length);

  summary = computed(() => {
    const nodes = this.shown();
    const top = [...nodes].sort((a, b) => (b.percent ?? -1) - (a.percent ?? -1))[0];
    const rates = nodes.map(n => n.rejections_rate).filter((r): r is number => r !== null && r !== undefined);
    return {
      top,
      over: nodes.filter(n => (n.percent ?? 0) >= PRESSURE_THRESHOLDS.warn).length,
      rejectionsRate: rates.length ? rates.reduce((a, b) => a + b, 0) : null,
      rejecting: nodes.filter(n => (n.rejections_rate ?? 0) > 0).length,
    };
  });

  readonly rate = formatRate;
  readonly thresholds = PRESSURE_THRESHOLDS;
  readonly getRowId = (p: GetRowIdParams<PressureNode>) => p.data.id;
  readonly defaultColDef: ColDef<PressureNode> = { sortable: true, resizable: true };

  readonly columns: ColDef<PressureNode>[] = [
    { field: 'name', headerName: 'Node', pinned: 'left', width: 190, tooltipValueGetter: p => p.data?.ip ?? '' },
    {
      field: 'group', headerName: 'Tier', width: 100,
      cellRenderer: (p: ICellRendererParams<PressureNode>) => {
        const g = groupInfo(p.value);
        return `<span class="tier" style="background:${g.color};border-color:${g.border}">${escapeHtml(g.label)}</span>`;
      },
    },
    { field: 'role_letters', headerName: 'Roles', width: 80, cellClass: 'mono', tooltipValueGetter: p => p.data?.roles.join(', ') },
    {
      field: 'percent', headerName: 'Used of limit', width: 150, sort: 'desc',
      headerTooltip: 'All indexing memory in use / limit (indexing_pressure.memory.limit, default 10% of the heap)',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => bar(p.value, PRESSURE_THRESHOLDS),
      tooltipValueGetter: p => `${formatBytes(p.data?.all)} of ${formatBytes(p.data?.limit)}`,
    },
    {
      headerName: 'Where the memory is', colId: 'split', width: 200, sortable: false,
      headerTooltip: 'Coordinating (receiving / routing bulks) | primary (writing primaries) | replica (writing replicas)',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => this.splitBar(p.data),
      tooltipValueGetter: p => p.data
        ? `Coordinating ${formatBytes(p.data.coordinating)}, primary ${formatBytes(p.data.primary)}, replica ${formatBytes(p.data.replica)}` : '',
    },
    {
      field: 'coordinating_primary_percent', headerName: 'Coord + primary', width: 130,
      headerTooltip: 'Coordinating + primary memory / limit: new bulks are rejected at 100%',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => bar(p.value, PRESSURE_THRESHOLDS),
    },
    {
      field: 'replica_percent', headerName: 'Replica', width: 130,
      headerTooltip: 'Replica memory / 1.5 x limit: replica writes are rejected at 100%',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => bar(p.value, PRESSURE_THRESHOLDS),
    },
    {
      field: 'rejections_rate', headerName: 'Rejections/s', type: 'numericColumn', width: 115,
      headerTooltip: 'Indexing pressure rejections per second (since the previous refresh)',
      valueFormatter: p => formatRate(p.value),
      cellClassRules: { 'cell-warn': p => (p.value ?? 0) > 0 },
      tooltipValueGetter: p => p.data
        ? `Coordinating ${formatRate(p.data.coordinating_rejections_rate)}/s, primary ${formatRate(p.data.primary_rejections_rate)}/s, replica ${formatRate(p.data.replica_rejections_rate)}/s` : '',
    },
    {
      field: 'rejections_total', headerName: 'Since start', type: 'numericColumn', width: 105, cellClass: 'muted',
      headerTooltip: 'Rejections since the node started',
    },
    {
      field: 'heap_percent', headerName: 'Heap', width: 130,
      headerTooltip: 'JVM heap: the limit is a share of the heap, a full heap makes things worse',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => bar(p.value, HEAP_THRESHOLDS),
    },
  ];

  constructor() {
    effect(() => saveSetting('pressure.indexingOnly', this.indexingOnly()));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.loading.set(true);
        this.nodes.set([]);
        this.error.set('');
        this.lastUpdated.set(null);
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getNodesPressure(uuid, manual).pipe(
            catchError(() => of({ success: false, error: 'Failed to load indexing pressure stats' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(response => {
      this.loading.set(false);
      this.fetching.set(false);
      if (response.success && response.data?.nodes) {
        this.polling.sync(response.data.poll_interval);
        this.nodes.set(response.data.nodes);
        this.lastUpdated.set(new Date(response.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(response.error || 'No data available');
      }
    });
  }

  onNodeClicked(e: RowClickedEvent<PressureNode>): void {
    if (e.data) this.drawer.open(this.uuid(), e.data.id, e.data.name);
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }

  private splitBar(n?: PressureNode): string {
    if (!n) return '';
    const total = (n.coordinating ?? 0) + (n.primary ?? 0) + (n.replica ?? 0);
    if (!total) return '<span class="muted">idle</span>';
    const seg = (v: number | undefined, cls: string) => `<div class="seg ${cls}" style="width:${((v ?? 0) / total) * 100}%"></div>`;
    return `<div class="split">${seg(n.coordinating, 'coordinating')}${seg(n.primary, 'primary')}${seg(n.replica, 'replica')}</div>`;
  }
}
