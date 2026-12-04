import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, map, merge, of, skip, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { NodeDrawerService } from '../../services/node-drawer';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ChartSeries, LineChartComponent } from '../line-chart/line-chart';
import { ClusterPolling, loadSetting, saveSetting } from '../../shared/poller';
import { gridTheme } from '../../shared/grid';
import { AiChatService } from '../../services/ai-chat';
import { performanceSource } from '../../shared/ai-sources';
import { HistoryBuffer, HistoryData } from '../../shared/history';
import { HistoryRangeComponent } from '../history-range/history-range';
import {
  MetricDef, PERF_GROUPS, PerfGroupId, aggregate, breakerMetrics, formatMetric, namesWithPrefix, threadPoolMetrics
} from '../../shared/perf-metrics';

type NodeMetrics = Record<string, number | null>;

interface PerfData {
  nodes: Record<string, { name: string; metrics: NodeMetrics }>;
  cluster: NodeMetrics | null;  // cluster-level metrics (primaries indexing rate)
  keys: string[];
  history: HistoryData | null;
  poll_interval: number;
  collected_at: number;
}

// Row of the current-values table
interface NodeRow {
  id: string;
  name: string;
  metrics: NodeMetrics;
}

@Component({
  selector: 'app-cluster-performance',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    CommonModule,
    AgGridAngular,
    MatButtonModule,
    MatButtonToggleModule,
    MatFormFieldModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatTooltipModule,
    RefreshControlComponent,
    LineChartComponent,
    HistoryRangeComponent
  ],
  templateUrl: './cluster-performance.html',
  styleUrl: './cluster-performance.scss'
})
export class ClusterPerformanceComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private themeService = inject(ThemeService);
  private drawer = inject(NodeDrawerService);

  polling = new ClusterPolling();
  uuid = signal('');

  readonly groups = PERF_GROUPS;
  readonly topOptions = [{ label: 'Top 5', value: 5 }, { label: 'Top 10', value: 10 }, { label: 'Top 20', value: 20 }, { label: 'All nodes', value: 0 }];

  // Per-browser settings
  group = signal<PerfGroupId>(loadSetting('perf.group', 'indexing'));
  pool = signal<string>(loadSetting('perf.pool', 'write'));
  breaker = signal<string>(loadSetting('perf.breaker', 'parent'));
  range = signal<number>(loadSetting('perf.range', 30));
  top = signal<number>(loadSetting('perf.top', 10));
  mode = signal<'nodes' | 'cluster'>(loadSetting('perf.mode', 'nodes'));

  latest = signal<PerfData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  // Start of a window (epoch seconds; null = live up to now), maximum per point instead of the average
  start = signal<number | null>(null);
  peak = signal(false);

  // History of the shown metrics, collected in the backend (while performance polling is on)
  readonly history = new HistoryBuffer();

  theme = computed(() => gridTheme(this.themeService.isDark()));
  pools = computed(() => namesWithPrefix(this.latest()?.keys ?? [], 'tp'));
  breakers = computed(() => namesWithPrefix(this.latest()?.keys ?? [], 'br'));

  metrics = computed<MetricDef[]>(() => {
    const g = this.group();
    if (g === 'threadpools') return threadPoolMetrics(this.pool());
    if (g === 'breakers') return breakerMetrics(this.breaker());
    return PERF_GROUPS.find(x => x.id === g)!.metrics;
  });

  charts = computed(() => {
    const { ts, values } = this.history.window(this.range(), this.start(), this.peak());
    const names = this.history.names();
    return this.metrics().map(def => {
      const perNode = Object.entries(values[def.key] ?? {}).map(([id, data]) => ({ id, data }));
      // cluster line (sum, average or max of the nodes): the chart in cluster mode and the card's range values
      const total = ts.map((_, i) => aggregate(perNode.map(n => n.data[i]), def.agg));
      let series: ChartSeries[];
      if (this.mode() === 'cluster') {
        series = [{ name: 'Cluster', data: total }];
      } else {
        // Nodes with the highest values in the shown time range
        const ranked = perNode
          .map(n => ({ ...n, peak: Math.max(-1, ...n.data.filter((v): v is number => v !== null)) }))
          .sort((a, b) => b.peak - a.peak);
        const shown = this.top() ? ranked.slice(0, this.top()) : ranked;
        series = shown.map(n => ({ name: names[n.id] ?? n.id, data: n.data }));
      }
      return { def, ts, series, total, format: (v: number) => formatMetric(def, v) };
    });
  });

  // One card per metric: the cluster value now (latest sample), and average / low / high of the cluster line
  // over the shown time range
  cards = computed(() => {
    const data = this.latest();
    const nodes = Object.values(data?.nodes ?? {});
    return this.charts().map(({ def, total }) => {
      const now = def.cluster ? data?.cluster?.[def.key] ?? null : aggregate(nodes.map(n => n.metrics[def.key]), def.agg);
      const v = total.filter((x): x is number => x !== null);
      const fmt = (x: number | null) => formatMetric(def, x);
      return {
        key: def.key, label: def.label, help: def.help ?? '', unit: def.bytes ? '' : def.unit, now: fmt(now),
        avg: fmt(v.length ? v.reduce((a, b) => a + b, 0) / v.length : null),
        low: fmt(v.length ? Math.min(...v) : null), high: fmt(v.length ? Math.max(...v) : null),
      };
    });
  });

  // Current values per node (latest sample)
  rows = computed<NodeRow[]>(() => Object.entries(this.latest()?.nodes ?? {})
    .map(([id, n]) => ({ id, name: n.name, metrics: n.metrics })));

  columns = computed<ColDef<NodeRow>[]>(() => [
    { field: 'name', headerName: 'Node', pinned: 'left', width: 200 },
    ...this.metrics().filter(def => !def.cluster).map((def, i): ColDef<NodeRow> => ({
      colId: def.key,
      headerName: def.unit && def.unit !== '%' ? `${def.label} (${def.unit})` : def.unit === '%' ? `${def.label} %` : def.label,
      headerTooltip: def.help,
      valueGetter: p => p.data?.metrics[def.key] ?? null,
      valueFormatter: p => formatMetric(def, p.value),
      type: 'numericColumn',
      width: 150,
      sort: i === 0 ? 'desc' : undefined,
    })),
  ]);

  // Thread pools / breakers overview: one row per pool / breaker, click to show its charts
  overviewRows = computed(() => {
    const nodes = Object.values(this.latest()?.nodes ?? {});
    const max = (key: string) => {
      let best: { v: number; node: string } | null = null;
      for (const n of nodes) {
        const v = n.metrics[key];
        if (v !== null && v !== undefined && (!best || v > best.v)) best = { v, node: n.name };
      }
      return best;
    };
    const sum = (key: string) => aggregate(nodes.map(n => n.metrics[key]), 'sum');
    if (this.group() === 'threadpools') {
      return this.pools().map(p => ({
        name: p, active: sum(`tp.${p}.active`), queue: sum(`tp.${p}.queue`), rejected: sum(`tp.${p}.rejected_rate`),
        maxQueue: max(`tp.${p}.queue`)?.v ?? null, maxNode: max(`tp.${p}.queue`)?.node ?? '',
      }));
    }
    if (this.group() === 'breakers') {
      return this.breakers().map(b => ({
        name: b, maxPercent: max(`br.${b}.percent`)?.v ?? null, maxNode: max(`br.${b}.percent`)?.node ?? '',
        tripped: sum(`br.${b}.tripped_rate`),
      }));
    }
    return [];
  });

  overviewColumns = computed<ColDef[]>(() => {
    const num = (field: string, headerName: string, sort?: 'desc'): ColDef => ({
      field, headerName, type: 'numericColumn', width: 130, sort,
      valueFormatter: p => p.value === null || p.value === undefined ? '-' : String(Math.round(p.value * 100) / 100),
      cellClassRules: field === 'rejected' || field === 'tripped' ? { 'cell-warn': p => (p.value ?? 0) > 0 } : undefined,
    });
    if (this.group() === 'threadpools') {
      return [
        { field: 'name', headerName: 'Pool', width: 180, cellClass: 'mono' },
        num('active', 'Active (all nodes)'), num('queue', 'Queue (all nodes)', 'desc'), num('rejected', 'Rejections/s'),
        num('maxQueue', 'Max queue'), { field: 'maxNode', headerName: 'Node with max queue', width: 180 },
      ];
    }
    return [
      { field: 'name', headerName: 'Breaker', width: 180, cellClass: 'mono' },
      num('maxPercent', 'Max % of limit', 'desc'), { field: 'maxNode', headerName: 'Node', width: 180 }, num('tripped', 'Trips/s'),
    ];
  });

  readonly getRowId = (p: GetRowIdParams<NodeRow>) => p.data.id;
  readonly getOverviewRowId = (p: GetRowIdParams<{ name: string }>) => p.data.name;

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'Why is it slow? (all performance metrics of the selected time range, node stats)',
      ready: () => !!this.latest(),
      build: () => performanceSource(this.backend, this.uuid(), this.range(), this.start()),
    }, inject(DestroyRef));

    effect(() => saveSetting('perf.group', this.group()));
    effect(() => saveSetting('perf.pool', this.pool()));
    effect(() => saveSetting('perf.breaker', this.breaker()));
    effect(() => saveSetting('perf.range', this.range()));
    effect(() => saveSetting('perf.top', this.top()));
    effect(() => saveSetting('perf.mode', this.mode()));

    // Other metrics shown: reload their whole history from the backend
    const metricKeys = computed(() => this.metrics().map(d => d.key).join(','));
    const metricChanges$ = toObservable(metricKeys).pipe(skip(1), distinctUntilChanged(), tap(() => this.history.reset()), map(() => false));
    // Window moved / live range beyond the memory: load the history again
    const rangeKey = computed(() => HistoryBuffer.key(this.range(), this.start()));
    const rangeChanges$ = toObservable(rangeKey).pipe(skip(1), distinctUntilChanged(), map(() => false));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.latest.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.history.reset();
      }),
      switchMap(uuid => merge(this.polling.ticks$, metricChanges$, rangeChanges$).pipe(
        switchMap(manual => {
          this.fetching.set(true);
          const range = { minutes: this.range(), start: this.start() };
          return this.backend.getPerformance(uuid, manual, metricKeys(), this.history.query(range.minutes, range.start)).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse)),
            map(res => ({ res, range }))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(({ res, range }) => {
      this.fetching.set(false);
      if (res.success && res.data) {
        const data = res.data as PerfData;
        this.polling.sync(data);
        this.latest.set(data);
        if (data.history) this.history.append(data.history, range.minutes, range.start);
        this.lastUpdated.set(new Date(data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load performance stats');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }


  onNodeClicked(e: RowClickedEvent<NodeRow>): void {
    if (e.data) this.drawer.open(this.uuid(), e.data.id, e.data.name);
  }

  onOverviewClicked(e: RowClickedEvent<{ name: string }>): void {
    if (!e.data) return;
    if (this.group() === 'threadpools') this.pool.set(e.data.name);
    if (this.group() === 'breakers') this.breaker.set(e.data.name);
  }
}
