// Ask AI data of a cluster's pages as text, and fetchers that load it on demand: used by the toolbar Ask AI of
// the pages and by the "Add data" menu of the chat panel
import { Observable, catchError, forkJoin, map, of } from 'rxjs';
import { BackendService, StandardResponse } from '../services/backend';
import { AiChatRequest, contextBlock } from '../services/ai-chat';
import type { SettingsData } from '../components/settings-card/settings-card';
import { formatDuration } from '../components/cluster-tasks/cluster-tasks';
import {
  AI_PERF_KEYS, PerfSample, clusterHealthContext, historySummary, nodeTable, num, perfTable, poolsAndBreakers, settingsContext,
  table, totalsLine
} from './ai-context';
import { MetricDef } from './perf-metrics';
import { rangeText, windowQuery } from './history';

// One "Add data" entry: what it loads, as a chat request (title, preset question, context)
export interface AiDataSource {
  id: string;
  label: string;
  build: (backend: BackendService, uuid: string) => Observable<AiChatRequest>;
}

// Nodes / tasks / snapshots listed at most
const MAX_ROWS = 200;
const AI_TASKS = 50;
const RECENT_SNAPSHOTS = 20;
// Characters of a description / source / error kept
const MAX_TEXT = 300;

const cut = (s: string | null | undefined, n = MAX_TEXT) => !s ? '' : s.length > n ? s.slice(0, n) + '...' : s;

function safe(o: Observable<StandardResponse>): Observable<StandardResponse> {
  return o.pipe(catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse)));
}

function need(res: StandardResponse, what: string): any {
  if (!res.success || !res.data) throw new Error(res.error || `Failed to load ${what}`);
  return res.data;
}

// "3h 5m ago" / "in 2h" relative to `now` (epoch ms)
function ago(ms: number | null | undefined, now: number): string {
  if (ms === null || ms === undefined) return '-';
  const diff = now - ms;
  const text = formatDuration(Math.abs(diff)).replace(/ \d+s$/, '');
  return diff >= 0 ? `${text} ago` : `in ${text}`;
}

// --- Health ---

export function healthSource(backend: BackendService, uuid: string): Observable<AiChatRequest> {
  return forkJoin([safe(backend.getNodesSummary(uuid, false)), safe(backend.getAdvisor(uuid)), safe(backend.getSettings(uuid))]).pipe(
    map(([nodes, advisor, settings]) => {
      const d = need(nodes, 'the node stats');
      return {
        title: `Cluster: ${d.cluster_name}`,
        question: 'What should I look at first in this cluster? Rank the problems by urgency, explain the likely causes and what to do.',
        context: contextBlock('Elasticsearch cluster overview (collected by Elmo)', clusterHealthContext(d.cluster_name, d.health, d.totals,
          d.nodes, d.flags, advisor.success ? advisor.data : null, settings.success ? settings.data as SettingsData : null)),
      };
    })
  );
}

// --- Performance ---

export function performanceSource(backend: BackendService, uuid: string, minutes = 30, start: number | null = null): Observable<AiChatRequest> {
  return forkJoin([
    safe(backend.getPerformance(uuid, false, AI_PERF_KEYS, windowQuery(minutes, start))),
    safe(backend.getNodesSummary(uuid, false)),
  ]).pipe(
    map(([perf, nodes]) => {
      const p = need(perf, 'the performance data') as PerfSample;
      const summary = nodes.success ? nodes.data : null;
      const parts = [
        summary ? `Cluster: ${summary.cluster_name}, health ${summary.health?.status ?? '-'}` : '',
        summary ? 'Totals: ' + totalsLine(summary.totals, summary.nodes.length) : '',
        '', 'Current values per node (rates / latencies since the previous sample):', perfTable(p),
        '', poolsAndBreakers(p),
        '', historySummary(p, minutes, undefined, start),
      ];
      if (summary) parts.push('', 'Node stats (busiest CPU first):', nodeTable(summary.nodes));
      return {
        title: `Performance: ${rangeText(minutes, start)}`,
        question: 'Why is the cluster slow (or what limits indexing / search)? Find the bottleneck and the nodes causing it, and say what to check or change.',
        context: contextBlock('Elasticsearch performance metrics (collected by Elmo)', parts.join('\n').trim()),
      };
    })
  );
}

// --- Indexing pressure ---

const PRESSURE_METRICS: MetricDef[] = [
  { key: 'percent', label: 'Indexing memory use of the limit', unit: '%', agg: 'max' },
  { key: 'rejections_rate', label: 'Indexing pressure rejections', unit: '/s', agg: 'sum' },
  { key: 'coordinating', label: 'Coordinating memory', unit: '', agg: 'sum', bytes: true },
  { key: 'primary', label: 'Primary memory', unit: '', agg: 'sum', bytes: true },
  { key: 'replica', label: 'Replica memory', unit: '', agg: 'sum', bytes: true },
];

const mb = (v: number | null | undefined) => v === null || v === undefined ? '-' : `${Math.round(v / 1024 ** 2)}MB`;

// Tiers, the indexing nodes (highest use first) with their write thread pool, and the history over `minutes`
export function pressureSource(backend: BackendService, uuid: string, minutes = 30, start: number | null = null): Observable<AiChatRequest> {
  return forkJoin([
    safe(backend.getNodesPressure(uuid, false, PRESSURE_METRICS.map(m => m.key).join(','), windowQuery(minutes, start))),
    safe(backend.getPerformance(uuid, false)),
  ]).pipe(
    map(([pressure, perf]) => {
      const d = need(pressure, 'the indexing pressure stats');
      const pools: Record<string, Record<string, number | null>> = {};
      for (const [id, n] of Object.entries((perf.success ? perf.data.nodes : {}) as Record<string, { metrics: Record<string, number | null> }>)) {
        pools[id] = n.metrics;
      }
      const nodes = (d.nodes as any[]).filter(n => n.can_index || n.recently_active)
        .sort((a, b) => (b.percent ?? -1) - (a.percent ?? -1));
      const parts = [
        'Indexing pressure: memory held by in-flight indexing per node, limit indexing_pressure.memory.limit (default 10% of the heap).',
        'Coordinating + primary at 100% of the limit rejects new bulks; replica at 150% rejects replica writes.',
        '', 'Tiers (indexing nodes):',
        table(['tier', 'nodes', 'highest % of limit', 'on node', 'average %', 'bottleneck stage', 'rejections/s', 'rejecting nodes', 'highest heap%'],
          (d.tiers as any[]).map(t => [t.group, t.nodes, t.max_percent, t.max_node, t.avg_percent, t.bottleneck, t.rejections_rate, t.rejecting, t.max_heap_percent])),
        '', `Indexing nodes (${nodes.length}, highest use first; rates since the previous sample):`,
        table(['node', 'tier', 'limit', '% of limit', 'coord+primary %', 'replica %', 'bottleneck', 'coord/primary/replica memory', 'rejections/s',
          'rejections coord/primary/replica /s', 'rejections since start', 'heap%', 'write threads active', 'write queue', 'write pool rejections/s'],
          nodes.slice(0, MAX_ROWS).map(n => {
            const tp = pools[n.id] ?? {};
            return [n.name, n.group, mb(n.limit), n.percent, n.coordinating_primary_percent, n.replica_percent, n.bottleneck,
              `${mb(n.coordinating)} / ${mb(n.primary)} / ${mb(n.replica)}`, n.rejections_rate,
              `${num(n.coordinating_rejections_rate)} / ${num(n.primary_rejections_rate)} / ${num(n.replica_rejections_rate)}`,
              n.rejections_total, n.heap_percent, tp['tp.write.active'], tp['tp.write.queue'], tp['tp.write.rejected_rate']];
          })),
      ];
      if (nodes.length > MAX_ROWS) parts.push(`... ${nodes.length - MAX_ROWS} more nodes`);
      const other = d.nodes.length - nodes.length;
      if (other) parts.push(`(${other} nodes without indexing work left out)`);
      const sample: PerfSample = {
        nodes: Object.fromEntries((d.nodes as any[]).map(n => [n.id, { name: n.name, metrics: {} }])),
        keys: [], history: d.history ?? null,
      };
      parts.push('', historySummary(sample, minutes, PRESSURE_METRICS, start));
      return {
        title: `Indexing pressure: ${rangeText(minutes, start)}`,
        question: 'Why are writes rejected (or close to it)? Find the stage and the nodes causing it, and say what to check or change.',
        context: contextBlock('Elasticsearch indexing pressure (collected by Elmo)', parts.join('\n')),
      };
    })
  );
}

// --- Pending tasks ---

export function pendingText(d: any): string {
  const priorities = Object.entries(d.priorities ?? {}).filter(([, n]) => (n as number) > 0);
  const parts = [
    `Pending cluster tasks: ${d.total} (executing ${d.executing}), oldest waiting ${formatDuration(d.oldest_ms)}`,
    'Per priority: ' + (priorities.map(([p, n]) => `${p} ${n}`).join(', ') || 'none'),
  ];
  if (d.total) {
    parts.push('', 'Per kind of change:', table(['kind', 'count', 'oldest wait'], (d.kinds as any[]).map(k => [k.kind, k.count, formatDuration(k.oldest_ms)])));
    parts.push('', `Longest waiting (${Math.min(AI_TASKS, d.tasks.length)} of ${d.total}):`,
      table(['wait', 'priority', 'executing', 'source'], (d.tasks as any[]).slice(0, AI_TASKS).map(t =>
        [formatDuration(t.time_in_queue_ms), t.priority, t.executing, cut(t.source)])));
  }
  return parts.join('\n');
}

export function pendingRequest(d: any): AiChatRequest {
  return {
    title: `Pending tasks: ${d.total}`,
    question: 'Why are these cluster state changes waiting for the master? Is it a problem, what causes it and what should I do?',
    context: contextBlock('Elasticsearch pending cluster tasks (collected by Elmo)', pendingText(d)),
  };
}

// --- Tasks ---

export function tasksText(d: any, filters = ''): string {
  const top = (counts: Record<string, number>) => Object.entries(counts ?? {}).sort((a, b) => b[1] - a[1]).slice(0, 30);
  const tasks = (d.tasks as any[]).slice(0, AI_TASKS);
  return [
    `Running tasks: ${d.top_level} top-level (${d.total} with their child tasks), ${d.persistent} persistent (ML, transforms, CCR...)` +
    (filters ? `; shown with the filters ${filters}: ${d.matching}` : ''),
    '', 'Top-level tasks per action:', table(['action', 'count'], top(d.actions)),
    '', 'Top-level tasks per node:', table(['node', 'count'], top(d.per_node)),
    '', `Longest running (${tasks.length} of ${d.matching}):`,
    table(['action', 'node', 'running', 'cancellable', 'child tasks', 'description'], tasks.map(t =>
      [t.action, t.node_name, formatDuration(t.running_time_ms), t.cancelled ? 'cancelling' : t.cancellable, t.child_count ?? 0, cut(t.description)])),
  ].join('\n');
}

export function tasksRequest(d: any, filters = ''): AiChatRequest {
  return {
    title: `Tasks: ${d.top_level}`,
    question: 'What is the cluster busy with? Are any of these tasks a problem (too long, too many, stuck), and what should I do?',
    context: contextBlock('Elasticsearch running tasks (collected by Elmo)', tasksText(d, filters)),
  };
}

// --- Snapshots ---

export function snapshotsText(d: any): string {
  const now = d.now ?? Date.now();
  const parts = [`SLM: ${d.slm_mode ?? 'unknown'}`];
  for (const [part, error] of Object.entries(d.errors ?? {})) parts.push(`${part}: not available (${error})`);
  if (d.policies) {
    parts.push('', 'SLM policies:', d.policies.length ? table(
      ['policy', 'repository', 'schedule', 'retention', 'last success', 'last failure', 'last run failed', 'failure', 'next run', 'taken', 'failed', 'deleted'],
      (d.policies as any[]).map(p => [p.name, p.repository, p.schedule, p.retention ? JSON.stringify(p.retention) : '-',
        ago(p.last_success_at, now), ago(p.last_failure_at, now), p.failing, cut(p.last_failure_details), ago(p.next_run_at, now),
        p.taken, p.failed, p.deleted])) : 'none');
  }
  if (d.repositories) {
    parts.push('', 'Repositories:', d.repositories.length ? table(['name', 'type', 'settings'], (d.repositories as any[]).map(r =>
      [r.name, r.type, Object.entries(r.settings ?? {}).map(([k, v]) => `${k}: ${v}`).join(', ')])) : 'none');
  }
  if (d.running?.length) {
    parts.push('', 'Running snapshots:', table(['snapshot', 'repository', 'state', 'started', 'shards done / total', 'failed shards', 'percent'],
      (d.running as any[]).map(r => [r.snapshot, r.repository, r.state, ago(r.started_at, now), `${r.shards_done} / ${r.shards_total}`, r.shards_failed, r.percent])));
  }
  if (d.recent) {
    const recent = d.recent as any[];
    const shown = [...recent.slice(0, RECENT_SNAPSHOTS), ...recent.slice(RECENT_SNAPSHOTS).filter(s => s.state !== 'SUCCESS')];
    parts.push('', `Snapshots (newest ${RECENT_SNAPSHOTS} and every unsuccessful one of the newest ${recent.length}; ${d.recent_total} in total):`,
      shown.length ? table(['snapshot', 'repository', 'state', 'policy', 'started', 'duration', 'shards', 'failed shards', 'reason'],
        shown.map(s => [s.snapshot, s.repository, s.state, s.policy, ago(s.started_at, now), formatDuration(s.duration_ms), s.shards_total,
          s.shards_failed, cut(s.reason, 100)])) : 'none');
  }
  return parts.join('\n');
}

export function snapshotsRequest(d: any): AiChatRequest {
  return {
    title: 'Snapshots',
    question: 'Are the backups healthy? Check the SLM policies, failures, gaps and retention, and say what to fix.',
    context: contextBlock('Elasticsearch snapshots and SLM (collected by Elmo)', snapshotsText(d)),
  };
}

// --- Jobs ---

export function jobsText(d: any): string {
  const now = d.now ?? Date.now();
  const parts: string[] = [];
  for (const [part, error] of Object.entries(d.errors ?? {})) parts.push(`${part}: not available (${error})`);
  if (d.unlicensed?.length) parts.push(`Not included in the license: ${d.unlicensed.join(', ')}`);
  if (d.transforms) {
    parts.push('', 'Transforms:', d.transforms.length ? table(
      ['transform', 'state', 'health', 'reason', 'node', 'last checkpoint', 'checkpoint time', 'operations behind'],
      (d.transforms as any[]).map(t => [t.id, t.state, t.health, cut(t.reason), t.node, t.checkpoint, ago(t.checkpoint_at, now),
        t.operations_behind])) : 'none');
  }
  if (d.ml) {
    parts.push('', 'ML anomaly detection jobs:', d.ml.length ? table(
      ['job', 'state', 'reason', 'node', 'latest record', 'memory', 'datafeed', 'datafeed state', 'datafeed reason'],
      (d.ml as any[]).map(j => [j.id, j.state, cut(j.reason), j.node, ago(j.latest_record_at, now), j.memory_status, j.datafeed,
        j.datafeed_state, cut(j.datafeed_reason)])) : 'none');
  }
  if (d.ccr) {
    parts.push('', 'CCR follower indices:', d.ccr.length ? table(
      ['follower', 'state', 'remote cluster', 'leader index', 'operations behind', 'read errors', 'fatal error'],
      (d.ccr as any[]).map(f => [f.id, f.state, f.remote_cluster, f.leader_index, f.operations_behind, f.read_errors, cut(f.reason)])) : 'none');
  }
  return parts.join('\n');
}

export function jobsRequest(d: any): AiChatRequest {
  return {
    title: 'Jobs',
    question: 'Are the transforms, ML jobs and CCR followers healthy? Explain the failures and lag, and say what to fix.',
    context: contextBlock('Elasticsearch transforms, ML jobs and CCR followers (collected by Elmo)', jobsText(d)),
  };
}

// --- ILM ---

const ILM_ROWS = 100;

// "3d 4h" / "5h 10m" / "12m" (ILM steps and ages last days)
export function formatAge(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '-';
  const m = Math.floor(ms / 60000), h = Math.floor(m / 60), d = Math.floor(h / 24);
  return d ? `${d}d ${h % 24}h` : h ? `${h}h ${m % 60}m` : `${m}m`;
}

export function ilmText(d: any): string {
  const indices = d.indices as any[];
  const problems = indices.filter(i => i.problem);
  const phases = Object.entries(d.phases ?? {}).map(([p, n]) => `${p} ${n}`).join(', ') || 'none';
  const parts = [
    `ILM: ${d.operation_mode ?? 'unknown'}; ${d.managed} managed indices (per phase: ${phases}); ` +
    `${d.errors_count} in the ERROR step, ${d.stuck_count} in the same step for more than ${d.stuck_hours}h ` +
    '(not counting check-rollover-ready and complete, which wait by design)',
  ];
  for (const [part, error] of Object.entries(d.errors ?? {})) parts.push(`${part}: not available (${error})`);
  const rows = (problems.length ? problems : indices).slice(0, ILM_ROWS);
  parts.push('', problems.length ? `Indices with a problem (${rows.length} of ${problems.length}):` : `Indices (${rows.length} of ${indices.length}, no problems):`,
    rows.length ? table(['index', 'policy', 'phase', 'action', 'step', 'in step', 'lifecycle age', 'failed step', 'error type', 'retries', 'reason'],
      rows.map(i => [i.index, i.policy, i.phase, i.action, i.step, formatAge(i.in_step_ms), formatAge(i.age_ms), i.failed_step,
        i.error_type, i.retry_count, cut(i.reason)])) : 'none');
  const policies = (d.policies as any[]).filter(p => p.indices || p.missing);
  parts.push('', `Policies in use (${policies.length} of ${d.policies.length}):`, policies.length ? table(['policy', 'indices', 'with a problem', 'phases'],
    policies.map(p => [p.name + (p.missing ? ' (missing)' : ''), p.indices, p.problems,
      p.phases.map((ph: any) => `${ph.name} (min_age ${ph.min_age ?? '-'}): ${JSON.stringify(ph.actions)}`).join('; ')])) : 'none');
  return parts.join('\n');
}

export function ilmRequest(d: any): AiChatRequest {
  return {
    title: `ILM: ${d.errors_count + d.stuck_count} problems`,
    question: 'Why are these indices stuck in ILM? Explain the cause of each kind of problem and what to do to fix it.',
    context: contextBlock('Elasticsearch index lifecycle management (collected by Elmo)', ilmText(d)),
  };
}

// --- Settings ---

export function settingsRequest(d: SettingsData): AiChatRequest {
  return {
    title: 'Settings',
    question: 'Is anything in these settings risky or unusual? Explain what each changed setting does and whether it should be changed back.',
    context: contextBlock('Elasticsearch settings (collected by Elmo)', settingsContext(d)),
  };
}

// --- "Add data" menu of the chat panel ---

export const AI_DATA_SOURCES: AiDataSource[] = [
  { id: 'health', label: 'Health: cluster health, advisor findings, settings, node stats', build: healthSource },
  { id: 'performance', label: 'Performance: all metrics of the last 30 minutes', build: (b, u) => performanceSource(b, u, 30) },
  { id: 'pressure', label: 'Indexing pressure: tiers, nodes, last 30 minutes', build: (b, u) => pressureSource(b, u, 30) },
  { id: 'pending', label: 'Pending tasks', build: (b, u) => safe(b.getPendingTasks(u)).pipe(map(r => pendingRequest(need(r, 'the pending tasks')))) },
  { id: 'settings', label: 'Settings: API and node settings', build: (b, u) => safe(b.getSettings(u)).pipe(map(r => settingsRequest(need(r, 'the settings')))) },
  {
    id: 'tasks', label: 'Tasks: running tasks (without persistent ones)',
    build: (b, u) => safe(b.getTasks(u, false, { limit: AI_TASKS, include: [], exclude: [], node: '', hidePersistent: true }))
      .pipe(map(r => tasksRequest(need(r, 'the tasks')))),
  },
  { id: 'snapshots', label: 'Snapshots: SLM policies, repositories, newest snapshots', build: (b, u) => safe(b.getSnapshots(u)).pipe(map(r => snapshotsRequest(need(r, 'the snapshots')))) },
  { id: 'jobs', label: 'Jobs: transforms, ML jobs, CCR followers', build: (b, u) => safe(b.getJobs(u)).pipe(map(r => jobsRequest(need(r, 'the jobs')))) },
  { id: 'ilm', label: 'ILM: indices with a problem, policies', build: (b, u) => safe(b.getIlm(u)).pipe(map(r => ilmRequest(need(r, 'the ILM data')))) },
];
