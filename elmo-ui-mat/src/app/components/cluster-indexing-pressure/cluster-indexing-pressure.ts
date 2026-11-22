import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, map, merge, of, skip, switchMap, tap } from 'rxjs';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, ICellRendererParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatSelectModule } from '@angular/material/select';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { NodeDrawerService } from '../../services/node-drawer';
import { AiChatService } from '../../services/ai-chat';
import { pressureSource } from '../../shared/ai-sources';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ChartSeries, LineChartComponent } from '../line-chart/line-chart';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';
import { HEAP_THRESHOLDS, NodeGroup, formatRate, groupInfo, levelColor } from '../../shared/nodes';
import { Aggregate, aggregate } from '../../shared/perf-metrics';
import { HistoryBuffer } from '../../shared/history';
import { HistoryRangeComponent } from '../history-range/history-range';

type Stage = 'coordinating' | 'primary' | 'replica';

// Node as returned by GET /api/clusters/{uuid}/nodes/pressure (prepared in backend/pressure_summary.py)
interface PressureNode {
  id: string;
  name: string;
  ip?: string;
  roles: string[];
  role_letters: string;
  group: NodeGroup;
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
  shares: Record<Stage, number> | null;   // % of the memory in use per stage (null when idle)
  bottleneck: Stage | null;               // stage holding the most memory
}

// Totals of one tier (backend pressure_summary.summarize_tiers)
interface PressureTier {
  group: NodeGroup;
  nodes: number;
  max_percent: number | null;
  max_node: string | null;
  avg_percent: number | null;
  coordinating: number;
  primary: number;
  replica: number;
  all: number;
  shares: Record<Stage, number> | null;
  bottleneck: Stage | null;
  rejections_rate: number | null;
  rejecting: number;
  max_heap_percent: number | null;
}

// History charts; tier lines: highest use of the limit of the tier's nodes, sums for the others
const CHARTS: { key: string; label: string; unit: string; agg: Aggregate; bytes?: boolean; help: string }[] = [
  { key: 'percent', label: 'Use of the limit', unit: '%', agg: 'max', help: 'All indexing memory in use / limit' },
  { key: 'rejections_rate', label: 'Rejections', unit: '/s', agg: 'sum', help: 'Indexing pressure rejections per second' },
  { key: 'coordinating', label: 'Coordinating memory', unit: '', agg: 'sum', bytes: true, help: 'Memory held receiving / routing bulks' },
  { key: 'primary', label: 'Primary memory', unit: '', agg: 'sum', bytes: true, help: 'Memory held writing primaries' },
  { key: 'replica', label: 'Replica memory', unit: '', agg: 'sum', bytes: true, help: 'Memory held writing replicas' },
];
const METRIC_KEYS = CHARTS.map(c => c.key).join(',');
const STAGE_LABELS: Record<Stage, string> = { coordinating: 'Coordinating', primary: 'Primary', replica: 'Replica' };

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
    MatButtonToggleModule,
    MatExpansionModule,
    MatFormFieldModule,
    MatIconModule,
    MatSelectModule,
    LineChartComponent,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    MatTooltipModule,
    RefreshControlComponent,
    HistoryRangeComponent
  ],
  templateUrl: './cluster-indexing-pressure.html',
  styleUrl: './cluster-indexing-pressure.scss'
})
export class ClusterIndexingPressureComponent {
  private route = inject(ActivatedRoute);
  private backend = inject(BackendService);
  private themeService = inject(ThemeService);
  private drawer = inject(NodeDrawerService);

  polling = new ClusterPolling();
  uuid = signal('');
  indexingOnly = signal<boolean>(loadSetting('pressure.indexingOnly', true));

  loading = signal(true);
  fetching = signal(false);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  nodes = signal<PressureNode[]>([]);
  private tiersIndexing = signal<PressureTier[]>([]);
  private tiersAll = signal<PressureTier[]>([]);
  // Tier clicked in the tier table: only its nodes in the node table and charts
  tier = signal<NodeGroup | null>(null);

  readonly topOptions = [{ label: 'Top 5', value: 5 }, { label: 'Top 10', value: 10 }, { label: 'Top 20', value: 20 }, { label: 'All nodes', value: 0 }];
  range = signal<number>(loadSetting('pressure.range', 30));
  // Start of a window (epoch seconds; null = live up to now), maximum per point instead of the average
  start = signal<number | null>(null);
  peak = signal(false);
  top = signal<number>(loadSetting('pressure.top', 10));
  mode = signal<'nodes' | 'tiers'>(loadSetting('pressure.mode', 'nodes'));
  readonly history = new HistoryBuffer();

  theme = computed(() => gridTheme(this.themeService.isDark()));
  // Nodes of the toggle (before the tier filter)
  indexing = computed(() => this.indexingOnly() ? this.nodes().filter(n => n.can_index || n.recently_active) : this.nodes());
  tiers = computed(() => this.indexingOnly() ? this.tiersIndexing() : this.tiersAll());
  shown = computed(() => this.tier() ? this.indexing().filter(n => n.group === this.tier()) : this.indexing());
  hiddenCount = computed(() => this.nodes().length - this.indexing().length);

  charts = computed(() => {
    const { ts, values } = this.history.window(this.range(), this.start(), this.peak());
    const shown = new Map(this.shown().map(n => [n.id, n]));
    return CHARTS.map(def => {
      const perNode = Object.entries(values[def.key] ?? {})
        .filter(([id]) => shown.has(id))
        .map(([id, data]) => ({ id, data }));
      let series: ChartSeries[];
      if (this.mode() === 'tiers') {
        const groups = [...new Set(perNode.map(n => shown.get(n.id)!.group))];
        series = groups.map(g => {
          const members = perNode.filter(n => shown.get(n.id)!.group === g);
          return { name: groupInfo(g).label, data: ts.map((_, i) => aggregate(members.map(n => n.data[i]), def.agg)) };
        });
      } else {
        const ranked = perNode
          .map(n => ({ ...n, peak: Math.max(-1, ...n.data.filter((v): v is number => v !== null)) }))
          .sort((a, b) => b.peak - a.peak);
        series = (this.top() ? ranked.slice(0, this.top()) : ranked).map(n => ({ name: shown.get(n.id)!.name, data: n.data }));
      }
      const format = (v: number) => def.bytes ? formatBytes(v) : def.unit === '%' && v >= 10 ? String(Math.round(v)) : formatRate(v);
      return { def, ts, series, format };
    });
  });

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
  readonly bytes = formatBytes;
  readonly groupInfo = groupInfo;
  readonly stageLabels = STAGE_LABELS;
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
      field: 'bottleneck', headerName: 'Bottleneck', width: 125,
      headerTooltip: 'Stage holding the most indexing memory on the node (empty when idle)',
      cellRenderer: (p: ICellRendererParams<PressureNode>) => p.value
        ? `<span class="legend ${p.value}"></span> ${STAGE_LABELS[p.value as Stage]}` : '',
      tooltipValueGetter: p => p.data?.shares
        ? `Coordinating ${p.data.shares.coordinating}%, primary ${p.data.shares.primary}%, replica ${p.data.shares.replica}%` : '',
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
    inject(AiChatService).register('page', {
      hint: 'Why are writes rejected? (indexing pressure per tier and node, write thread pool, history of the selected range)',
      ready: () => this.nodes().length > 0,
      build: () => pressureSource(this.backend, this.uuid(), this.range(), this.start()),
    }, inject(DestroyRef));
    // Window moved / live range beyond the memory: load the history again
    const rangeKey = computed(() => HistoryBuffer.key(this.range(), this.start()));
    const rangeChanges$ = toObservable(rangeKey).pipe(skip(1), distinctUntilChanged(), map(() => false));

    effect(() => saveSetting('pressure.indexingOnly', this.indexingOnly()));
    effect(() => saveSetting('pressure.range', this.range()));
    effect(() => saveSetting('pressure.top', this.top()));
    effect(() => saveSetting('pressure.mode', this.mode()));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.loading.set(true);
        this.nodes.set([]);
        this.tier.set(null);
        this.history.reset();
        this.error.set('');
        this.lastUpdated.set(null);
      }),
      switchMap(uuid => merge(this.polling.ticks$, rangeChanges$).pipe(
        switchMap(manual => {
          this.fetching.set(true);
          const range = { minutes: this.range(), start: this.start() };
          return this.backend.getNodesPressure(uuid, manual, METRIC_KEYS, this.history.query(range.minutes, range.start)).pipe(
            catchError(() => of({ success: false, error: 'Failed to load indexing pressure stats' } as StandardResponse)),
            map(response => ({ response, range }))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(({ response, range }) => {
      this.loading.set(false);
      this.fetching.set(false);
      if (response.success && response.data?.nodes) {
        this.polling.sync(response.data);
        this.nodes.set(response.data.nodes);
        this.tiersIndexing.set(response.data.tiers ?? []);
        this.tiersAll.set(response.data.tiers_all ?? []);
        if (response.data.history) this.history.append(response.data.history, range.minutes, range.start);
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

  selectTier(group: NodeGroup): void {
    this.tier.set(this.tier() === group ? null : group);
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
