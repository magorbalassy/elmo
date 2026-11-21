import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { Observable, catchError, distinctUntilChanged, forkJoin, map, merge, of, skip, switchMap, tap } from 'rxjs';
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
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { AI_PERF_KEYS, PerfSample, historySummary, nodeTable, perfTable, poolsAndBreakers, totalsLine } from '../../shared/ai-context';
import {
  MetricDef, PERF_GROUPS, PerfGroupId, aggregate, breakerMetrics, formatMetric, namesWithPrefix, threadPoolMetrics
} from '../../shared/perf-metrics';

type NodeMetrics = Record<string, number | null>;

interface PerfData {
  nodes: Record<string, { name: string; metrics: NodeMetrics }>;
  keys: string[];
  history: { timestamps: number[]; nodes: Record<string, string>; series: Record<string, Record<string, (number | null)[]>> } | null;
  poll_interval: number;
  collected_at: number;
}

// Row of the current-values table
interface NodeRow {
  id: string;
  name: string;
  metrics: NodeMetrics;
}

const HISTORY_SECONDS = 2 * 3600;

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
    LineChartComponent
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
  readonly ranges = [{ label: '15 min', value: 15 }, { label: '30 min', value: 30 }, { label: '1 hour', value: 60 }, { label: '2 hours', value: 120 }];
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

  // History of the shown metrics, collected in the backend (while performance polling is on)
  private timestamps = signal<number[]>([]);
  private values = signal<Record<string, Record<string, (number | null)[]>>>({});
  private names = signal<Record<string, string>>({});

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
    const all = this.timestamps();
    const from = all.length ? all[all.length - 1] - this.range() * 60 : 0;
    const start = all.findIndex(t => t >= from);
    const ts = start < 0 ? [] : all.slice(start);
    const values = this.values();
    const names = this.names();
    return this.metrics().map(def => {
      const perNode = Object.entries(values[def.key] ?? {}).map(([id, data]) => ({ id, data: data.slice(start < 0 ? all.length : start) }));
      let series: ChartSeries[];
      if (this.mode() === 'cluster') {
        series = [{ name: 'Cluster', data: ts.map((_, i) => aggregate(perNode.map(n => n.data[i]), def.agg)) }];
      } else {
        // Nodes with the highest values in the shown time range
        const ranked = perNode
          .map(n => ({ ...n, peak: Math.max(-1, ...n.data.filter((v): v is number => v !== null)) }))
          .sort((a, b) => b.peak - a.peak);
        const shown = this.top() ? ranked.slice(0, this.top()) : ranked;
        series = shown.map(n => ({ name: names[n.id] ?? n.id, data: n.data }));
      }
      return { def, ts, series, format: (v: number) => formatMetric(def, v) };
    });
  });

  // Current values per node (latest sample)
  rows = computed<NodeRow[]>(() => Object.entries(this.latest()?.nodes ?? {})
    .map(([id, n]) => ({ id, name: n.name, metrics: n.metrics })));

  columns = computed<ColDef<NodeRow>[]>(() => [
    { field: 'name', headerName: 'Node', pinned: 'left', width: 200 },
    ...this.metrics().map((def, i): ColDef<NodeRow> => ({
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
      build: () => this.aiRequest(),
    }, inject(DestroyRef));

    effect(() => saveSetting('perf.group', this.group()));
    effect(() => saveSetting('perf.pool', this.pool()));
    effect(() => saveSetting('perf.breaker', this.breaker()));
    effect(() => saveSetting('perf.range', this.range()));
    effect(() => saveSetting('perf.top', this.top()));
    effect(() => saveSetting('perf.mode', this.mode()));

    // Other metrics shown: reload their whole history from the backend
    const metricKeys = computed(() => this.metrics().map(d => d.key).join(','));
    const metricChanges$ = toObservable(metricKeys).pipe(skip(1), distinctUntilChanged(), tap(() => this.resetHistory()), map(() => false));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.latest.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.resetHistory();
      }),
      switchMap(uuid => merge(this.polling.ticks$, metricChanges$).pipe(
        switchMap(manual => {
          this.fetching.set(true);
          const ts = this.timestamps();
          const since = ts.length ? ts[ts.length - 1] : 0;
          return this.backend.getPerformance(uuid, manual, metricKeys(), since).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        const data = res.data as PerfData;
        this.polling.sync(data);
        this.latest.set(data);
        if (data.history) this.appendHistory(data.history);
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

  // Toolbar Ask AI: all metrics with their history over the selected range, and the node stats, fetched for the question
  private aiRequest(): Observable<AiChatRequest> {
    const uuid = this.uuid(), minutes = this.range();
    return forkJoin([
      this.backend.getPerformance(uuid, false, AI_PERF_KEYS, Date.now() / 1000 - minutes * 60 - 60),
      this.backend.getNodesSummary(uuid, false),
    ]).pipe(
      catchError(() => of([{ success: false, error: 'Failed to connect to backend' }, null] as [StandardResponse, StandardResponse | null])),
      map(([perf, nodes]) => {
        if (!perf.success || !perf.data) throw new Error(perf.error || 'Failed to load the performance data');
        const p = perf.data as PerfSample;
        const summary = nodes?.success ? nodes.data : null;
        const parts = [
          summary ? `Cluster: ${summary.cluster_name}, health ${summary.health?.status ?? '-'}` : '',
          summary ? 'Totals: ' + totalsLine(summary.totals, summary.nodes.length) : '',
          '', 'Current values per node (rates / latencies since the previous sample):', perfTable(p),
          '', poolsAndBreakers(p),
          '', historySummary(p, minutes),
        ];
        if (summary) parts.push('', 'Node stats (busiest CPU first):', nodeTable(summary.nodes));
        return {
          title: `Performance: last ${minutes} min`,
          question: 'Why is the cluster slow (or what limits indexing / search)? Find the bottleneck and the nodes causing it, and say what to check or change.',
          context: contextBlock('Elasticsearch performance metrics (collected by Elmo)', parts.join('\n').trim()),
        };
      })
    );
  }

  onNodeClicked(e: RowClickedEvent<NodeRow>): void {
    if (e.data) this.drawer.open(this.uuid(), e.data.id, e.data.name);
  }

  onOverviewClicked(e: RowClickedEvent<{ name: string }>): void {
    if (!e.data) return;
    if (this.group() === 'threadpools') this.pool.set(e.data.name);
    if (this.group() === 'breakers') this.breaker.set(e.data.name);
  }

  private resetHistory(): void {
    this.timestamps.set([]);
    this.values.set({});
  }

  // Add the new samples; nodes appearing later get nulls for the earlier samples
  private appendHistory(h: NonNullable<PerfData['history']>): void {
    if (!h.timestamps.length) return;
    const oldLength = this.timestamps().length;
    let ts = [...this.timestamps(), ...h.timestamps];
    const values: Record<string, Record<string, (number | null)[]>> = {};
    const keys = new Set([...Object.keys(this.values()), ...Object.keys(h.series)]);
    for (const key of keys) {
      const old = this.values()[key] ?? {};
      const added = h.series[key] ?? {};
      const perNode: Record<string, (number | null)[]> = {};
      for (const id of new Set([...Object.keys(old), ...Object.keys(added)])) {
        perNode[id] = [
          ...(old[id] ?? new Array(oldLength).fill(null)),
          ...(added[id] ?? new Array(h.timestamps.length).fill(null)),
        ];
      }
      values[key] = perNode;
    }
    // Keep at most 2 hours, like the backend
    const cutoff = ts[ts.length - 1] - HISTORY_SECONDS;
    const drop = ts.findIndex(t => t >= cutoff);
    if (drop > 0) {
      ts = ts.slice(drop);
      for (const perNode of Object.values(values)) {
        for (const id of Object.keys(perNode)) perNode[id] = perNode[id].slice(drop);
      }
    }
    this.names.set({ ...this.names(), ...h.nodes });
    this.timestamps.set(ts);
    this.values.set(values);
  }
}
