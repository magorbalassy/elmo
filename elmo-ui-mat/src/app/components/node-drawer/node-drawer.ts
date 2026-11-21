import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { CommonModule } from '@angular/common';
import { NavigationEnd, Router } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { EMPTY, Observable, catchError, distinctUntilChanged, filter, forkJoin, map, of, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTabsModule } from '@angular/material/tabs';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { ThemeService } from '../../services/theme';
import { LineChartComponent } from '../line-chart/line-chart';
import { formatDuration } from '../cluster-tasks/cluster-tasks';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';
import { NodeSummary, formatRate, formatUptime, groupInfo } from '../../shared/nodes';
import { AI_PERF_KEYS, PerfSample, historySummary, nodeTable, perfTable, poolsAndBreakers, totalsLine } from '../../shared/ai-context';
import {
  MetricDef, PERF_GROUPS, PerfGroupId, breakerMetrics, formatMetric, namesWithPrefix, threadPoolMetrics
} from '../../shared/perf-metrics';

type Tab = 'overview' | 'performance' | 'pools' | 'tasks' | 'shards' | 'hot';
const TABS: Tab[] = ['overview', 'performance', 'pools', 'tasks', 'shards', 'hot'];

type NodeMetrics = Record<string, number | null>;

interface PerfData {
  nodes: Record<string, { name: string; metrics: NodeMetrics }>;
  keys: string[];
  history: { timestamps: number[]; series: Record<string, Record<string, (number | null)[]>> } | null;
}

interface DrawerTask {
  id: string;
  action: string;
  description: string;
  running_time_ms: number;
  start_time?: number;
  child_count?: number;
}

interface Shard {
  index: string;
  shard: string;
  prirep: string;
  state: string;
  docs: number | null;
  store: number | null;
}

interface NodeShards {
  total: number;
  primaries: number;
  docs: number;
  store: number;
  states: Record<string, number>;
  shards: Shard[];
}

const RANGES = [{ label: '15 min', value: 15 }, { label: '30 min', value: 30 }, { label: '1 hour', value: 60 }, { label: '2 hours', value: 120 }];
const HOT_THREADS_OPTIONS = [3, 5, 10];
// Groups shown on the Performance tab; thread pools and breakers have their own tab
const CHART_GROUPS = PERF_GROUPS.filter(g => g.metrics.length);

// Side panel with the details of one node; polls only the data of the open tab
@Component({
  selector: 'app-node-drawer',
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
    MatSlideToggleModule,
    MatTabsModule,
    MatTooltipModule,
    LineChartComponent
  ],
  templateUrl: './node-drawer.html',
  styleUrl: './node-drawer.scss',
  host: { '(document:keydown.escape)': 'onEscape($event)' }
})
export class NodeDrawerComponent {
  private backend = inject(BackendService);
  private router = inject(Router);
  private themeService = inject(ThemeService);
  readonly drawer = inject(NodeDrawerService);
  readonly aiChat = inject(AiChatService);

  readonly tabs = TABS;
  readonly chartGroups = CHART_GROUPS;
  readonly ranges = RANGES;
  readonly hotThreadsOptions = HOT_THREADS_OPTIONS;
  readonly bytes = formatBytes;
  readonly rate = formatRate;
  readonly uptime = formatUptime;

  node = this.drawer.node;
  theme = computed(() => gridTheme(this.themeService.isDark()));

  // Per-browser settings
  tab = signal<Tab>(loadSetting('drawer.tab', 'overview'));
  tabIndex = computed(() => Math.max(0, TABS.indexOf(this.tab())));
  group = signal<PerfGroupId>(loadSetting('drawer.group', 'indexing'));
  range = signal<number>(loadSetting('drawer.range', 30));
  hidePersistent = signal<boolean>(loadSetting('drawer.hidePersistent', true));
  hotThreadsCount = signal<number>(loadSetting('drawer.hotThreads', 3));
  // Thread pool / breaker whose charts are shown on the pools tab
  poolChart = signal<{ kind: 'tp' | 'br'; name: string }>({ kind: 'tp', name: 'write' });

  // Polling per data type (intervals of the cluster, stored in the backend)
  private pollers: Record<Exclude<Tab, 'hot' | 'pools'>, ClusterPolling> = {
    overview: new ClusterPolling(),
    performance: new ClusterPolling(),
    tasks: new ClusterPolling(),
    shards: new ClusterPolling(),
  };

  error = signal('');
  fetching = signal(false);
  lastUpdated = signal<Date | null>(null);

  summary = signal<NodeSummary | null>(null);
  notFound = signal(false);
  perf = signal<PerfData | null>(null);
  tasks = signal<DrawerTask[] | null>(null);
  tasksPersistent = signal(0);
  shards = signal<NodeShards | null>(null);
  hotThreads = signal<{ text: string; at: Date } | null>(null);
  hotThreadsLoading = signal(false);
  hotThreadsError = signal('');

  // Chart history of this node
  private timestamps = signal<number[]>([]);
  private values = signal<Record<string, (number | null)[]>>({});

  group$ = computed(() => groupInfo(this.summary()?.group ?? 'coordinating'));

  chartMetrics = computed<MetricDef[]>(() => {
    if (this.tab() === 'performance') return CHART_GROUPS.find(g => g.id === this.group())?.metrics ?? CHART_GROUPS[0].metrics;
    if (this.tab() === 'pools') {
      const c = this.poolChart();
      return c.kind === 'tp' ? threadPoolMetrics(c.name) : breakerMetrics(c.name);
    }
    return [];
  });

  charts = computed(() => {
    const all = this.timestamps();
    const from = all.length ? all[all.length - 1] - this.range() * 60 : 0;
    const start = Math.max(0, all.findIndex(t => t >= from));
    const ts = all.slice(start);
    const name = this.node()?.name ?? '';
    return this.chartMetrics().map(def => ({
      def, ts,
      series: [{ name, data: (this.values()[def.key] ?? []).slice(start) }],
      format: (v: number) => formatMetric(def, v),
    }));
  });

  private metrics = computed(() => {
    const id = this.node()?.id;
    return id ? this.perf()?.nodes[id]?.metrics ?? null : null;
  });

  poolRows = computed(() => {
    const m = this.metrics();
    if (!m) return [];
    return namesWithPrefix(this.perf()?.keys ?? [], 'tp')
      .filter(p => m[`tp.${p}.queue`] !== undefined)
      .map(p => ({ name: p, active: m[`tp.${p}.active`], queue: m[`tp.${p}.queue`], rejected: m[`tp.${p}.rejected_rate`] }));
  });

  breakerRows = computed(() => {
    const m = this.metrics();
    if (!m) return [];
    return namesWithPrefix(this.perf()?.keys ?? [], 'br')
      .filter(b => m[`br.${b}.percent`] !== undefined)
      .map(b => ({ name: b, percent: m[`br.${b}.percent`], tripped: m[`br.${b}.tripped_rate`] }));
  });

  private readonly num = (field: string, headerName: string, warn = false, sort?: 'desc'): ColDef => ({
    field, headerName, type: 'numericColumn', flex: 1, sort,
    valueFormatter: p => formatRate(p.value),
    cellClassRules: warn ? { 'cell-warn': p => (p.value ?? 0) > 0 } : undefined,
  });

  readonly poolColumns: ColDef[] = [
    { field: 'name', headerName: 'Thread pool', flex: 2, cellClass: 'mono' },
    this.num('active', 'Active'), this.num('queue', 'Queue', true, 'desc'), this.num('rejected', 'Rejections/s', true),
  ];

  readonly breakerColumns: ColDef[] = [
    { field: 'name', headerName: 'Breaker', flex: 2, cellClass: 'mono' },
    { ...this.num('percent', '% of limit', false, 'desc'), cellClassRules: { 'cell-warn': p => (p.value ?? 0) >= 90 } },
    this.num('tripped', 'Trips/s', true),
  ];

  readonly taskColumns: ColDef<DrawerTask>[] = [
    { field: 'action', headerName: 'Action', width: 230, tooltipField: 'action' },
    { field: 'running_time_ms', headerName: 'Running', type: 'numericColumn', width: 95, sort: 'desc', valueFormatter: p => formatDuration(p.value) },
    { field: 'child_count', headerName: 'Children', type: 'numericColumn', width: 85 },
    {
      field: 'description', headerName: 'Description', flex: 1, minWidth: 200, tooltipField: 'description',
      cellRenderer: (p: { value: string }) => `<span class="mono">${escapeHtml(p.value)}</span>`,
    },
  ];

  readonly shardColumns: ColDef<Shard>[] = [
    { field: 'index', headerName: 'Index', flex: 1, minWidth: 200, tooltipField: 'index' },
    { field: 'shard', headerName: 'Shard', type: 'numericColumn', width: 75, comparator: (a, b) => Number(a) - Number(b) },
    { field: 'prirep', headerName: 'P/R', width: 65, valueFormatter: p => p.value === 'p' ? 'primary' : 'replica' },
    { field: 'state', headerName: 'State', width: 110, cellClassRules: { 'cell-warn': p => p.value !== 'STARTED' } },
    { field: 'docs', headerName: 'Docs', type: 'numericColumn', width: 110, valueFormatter: p => p.value === null ? '-' : Number(p.value).toLocaleString() },
    { field: 'store', headerName: 'Size', type: 'numericColumn', width: 95, sort: 'desc', valueFormatter: p => formatBytes(p.value) },
  ];

  readonly getNameId = (p: GetRowIdParams<{ name: string }>) => p.data.name;
  readonly getTaskId = (p: GetRowIdParams<DrawerTask>) => p.data.id;
  readonly getShardId = (p: GetRowIdParams<Shard>) => `${p.data.index}/${p.data.shard}/${p.data.prirep}`;

  constructor() {
    effect(() => saveSetting('drawer.tab', this.tab()));
    effect(() => saveSetting('drawer.group', this.group()));
    effect(() => saveSetting('drawer.range', this.range()));
    effect(() => saveSetting('drawer.hidePersistent', this.hidePersistent()));
    effect(() => saveSetting('drawer.hotThreads', this.hotThreadsCount()));

    // Open node: the toolbar Ask AI button asks about it
    effect(onCleanup => {
      const n = this.node();
      if (!n) return;
      onCleanup(untracked(() => this.aiChat.register('panel', {
        hint: `How is ${n.name} doing? (node stats, all performance metrics with history, compared with the cluster)`,
        ready: () => true,
        build: () => this.aiRequest(n),
      })));
    });

    // Another cluster opened: close
    this.router.events.pipe(filter(e => e instanceof NavigationEnd), takeUntilDestroyed()).subscribe(e => {
      const uuid = this.node()?.uuid;
      if (uuid && !(e as NavigationEnd).urlAfterRedirects.includes(`/clusters/${uuid}/`)) this.drawer.close();
    });

    // What to poll: node, tab, and for the charts the metric keys; any change restarts polling
    const source = computed(() => {
      const n = this.node();
      return n ? { ...n, tab: this.tab(), keys: this.chartMetrics().map(d => d.key).join(','), hidePersistent: this.hidePersistent() } : null;
    });
    let lastNode = '';
    toObservable(source).pipe(
      distinctUntilChanged((a, b) => JSON.stringify(a) === JSON.stringify(b)),
      tap(s => {
        this.error.set('');
        this.lastUpdated.set(null);
        this.resetHistory();
        const nodeKey = s ? `${s.uuid}/${s.id}` : '';
        if (nodeKey !== lastNode) {
          lastNode = nodeKey;
          this.clearData();
        }
      }),
      switchMap(s => {
        if (!s || s.tab === 'hot') return EMPTY;
        const poller = this.pollers[s.tab === 'pools' ? 'performance' : s.tab];
        return poller.ticks$.pipe(switchMap(manual => {
          this.fetching.set(true);
          return this.request(s, manual).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse)),
            map(res => ({ s, res, poller }))
          );
        }));
      }),
      takeUntilDestroyed()
    ).subscribe(({ s, res, poller }) => {
      this.fetching.set(false);
      if (!res.success || !res.data) {
        this.error.set(res.error || 'Failed to load');
        return;
      }
      poller.sync(res.data);
      this.lastUpdated.set(new Date(res.data.collected_at * 1000));
      this.error.set('');
      this.handle(s.tab, s.id, res.data);
    });
  }

  private request(s: { uuid: string; id: string; name: string; tab: Tab; keys: string; hidePersistent: boolean }, manual: boolean): Observable<StandardResponse> {
    switch (s.tab) {
      case 'overview':
        return this.backend.getNodesSummary(s.uuid, manual);
      case 'tasks':
        return this.backend.getTasks(s.uuid, manual, { limit: 100, include: [], exclude: [], node: s.name, hidePersistent: s.hidePersistent });
      case 'shards':
        return this.backend.getNodeShards(s.uuid, s.name, manual);
      default: {
        const ts = this.timestamps();
        return this.backend.getPerformance(s.uuid, manual, s.keys, ts.length ? ts[ts.length - 1] : 0, s.id);
      }
    }
  }

  private handle(tab: Tab, id: string, data: any): void {
    switch (tab) {
      case 'overview': {
        const n = (data.nodes as NodeSummary[]).find(x => x.id === id) ?? null;
        this.summary.set(n);
        this.notFound.set(!n);
        break;
      }
      case 'tasks':
        this.tasks.set(data.tasks);
        this.tasksPersistent.set(data.persistent);
        break;
      case 'shards':
        this.shards.set(data);
        break;
      default:
        this.perf.set(data);
        if (data.history) this.appendHistory(id, data.history);
    }
  }

  selectTab(index: number): void {
    this.tab.set(TABS[index]);
  }

  // Esc closes the drawer first; a panel under it (e.g. pipeline detail) skips the handled event
  onEscape(e: Event): void {
    // the AI chat on top closes first
    if (!this.drawer.node() || this.aiChat.request()) return;
    e.preventDefault();
    this.drawer.close();
  }

  refreshNow(): void {
    const t = this.tab();
    if (t === 'hot') this.captureHotThreads();
    else this.pollers[t === 'pools' ? 'performance' : t].refreshNow();
  }

  onPoolClicked(kind: 'tp' | 'br', e: RowClickedEvent<{ name: string }>): void {
    if (e.data) this.poolChart.set({ kind, name: e.data.name });
  }

  captureHotThreads(): void {
    const n = this.node();
    if (!n || this.hotThreadsLoading()) return;
    this.hotThreadsLoading.set(true);
    this.hotThreadsError.set('');
    this.backend.getHotThreads(n.uuid, n.id, this.hotThreadsCount()).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      this.hotThreadsLoading.set(false);
      if (this.node()?.id !== n.id) return;
      if (res.success && res.data) this.hotThreads.set({ text: res.data.text, at: new Date(res.data.collected_at * 1000) });
      else this.hotThreadsError.set(res.error || 'Failed to capture hot threads');
    });
  }

  askAiHotThreads(): void {
    const n = this.node(), h = this.hotThreads();
    if (!n || !h) return;
    const s = this.summary();
    const info = s ? `Node ${n.name}: roles ${s.roles.join(', ') || '-'}, CPU ${this.pct(s.cpu_percent)}` : `Node ${n.name}`;
    this.aiChat.open({
      title: `Hot threads: ${n.name}`,
      question: 'What are these threads doing? Is anything here a problem, and what should I check?',
      context: `${info}\n\n` + contextBlock('Elasticsearch hot threads (busiest threads, sampled over 500 ms)', h.text),
    });
  }

  // Toolbar Ask AI: this node's stats, all performance metrics with their history (drawer time range) and the cluster totals
  private aiRequest(n: { uuid: string; id: string; name: string }): Observable<AiChatRequest> {
    const minutes = this.range();
    return forkJoin([
      this.backend.getPerformance(n.uuid, false, AI_PERF_KEYS, Date.now() / 1000 - minutes * 60 - 60, n.id),
      this.backend.getNodesSummary(n.uuid, false),
    ]).pipe(
      catchError(() => of([{ success: false, error: 'Failed to connect to backend' }, null] as [StandardResponse, StandardResponse | null])),
      map(([perf, nodes]) => {
        if (!nodes?.success || !nodes.data) throw new Error(nodes?.error || perf.error || 'Failed to load the node stats');
        const all = nodes.data.nodes as NodeSummary[];
        const s = all.find(x => x.id === n.id);
        const parts = [
          `Cluster: ${nodes.data.cluster_name}, health ${nodes.data.health?.status ?? '-'}`,
          'Cluster totals: ' + totalsLine(nodes.data.totals, all.length),
          '', `Node ${n.name}${s ? ` (roles: ${s.roles.join(', ') || 'coordinating only'})` : ' (not in the node stats)'}:`,
          s ? nodeTable([s]) : '-',
        ];
        if (perf.success && perf.data) {
          const p = perf.data as PerfSample;
          parts.push('', 'Current performance values (since the previous sample):', perfTable(p), '', poolsAndBreakers(p), '', historySummary(p, minutes));
        } else {
          parts.push('', `Performance metrics not available: ${perf.error || 'unknown error'}`);
        }
        if (all.length > 1) parts.push('', 'All nodes for comparison (busiest CPU first):', nodeTable(all));
        return {
          title: `Node: ${n.name}`,
          question: 'How is this node doing compared with the rest of the cluster? Is anything wrong or limiting it, and what should I check?',
          context: contextBlock('Elasticsearch node stats (collected by Elmo)', parts.join('\n')),
        };
      })
    );
  }

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }

  stateList(states: Record<string, number>): string {
    return Object.entries(states).map(([s, c]) => `${c} ${s.toLowerCase()}`).join(', ') || '-';
  }

  private clearData(): void {
    this.summary.set(null);
    this.notFound.set(false);
    this.perf.set(null);
    this.tasks.set(null);
    this.shards.set(null);
    this.hotThreads.set(null);
    this.hotThreadsError.set('');
  }

  private resetHistory(): void {
    this.timestamps.set([]);
    this.values.set({});
  }

  private appendHistory(id: string, h: NonNullable<PerfData['history']>): void {
    if (!h.timestamps.length) return;
    const oldLength = this.timestamps().length;
    const values: Record<string, (number | null)[]> = {};
    for (const key of new Set([...Object.keys(this.values()), ...Object.keys(h.series)])) {
      values[key] = [
        ...(this.values()[key] ?? new Array(oldLength).fill(null)),
        ...(h.series[key]?.[id] ?? new Array(h.timestamps.length).fill(null)),
      ];
    }
    let ts = [...this.timestamps(), ...h.timestamps];
    // Keep at most 2 hours, like the backend
    const drop = ts.findIndex(t => t >= ts[ts.length - 1] - 2 * 3600);
    if (drop > 0) {
      ts = ts.slice(drop);
      for (const key of Object.keys(values)) values[key] = values[key].slice(drop);
    }
    this.timestamps.set(ts);
    this.values.set(values);
  }
}
