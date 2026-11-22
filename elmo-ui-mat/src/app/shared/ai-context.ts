// Ask AI: cluster data as compact text tables for the model (node stats, performance history, advisor results)
import type { AdvisorData } from '../components/advisor-card/advisor-card';
import type { SettingsData } from '../components/settings-card/settings-card';
import { ClusterTotals, NodeSummary } from './nodes';
import { MetricDef, PERF_GROUPS, aggregate, namesWithPrefix } from './perf-metrics';
import { rangeText, resolutionLabel } from './history';

type Cell = string | number | boolean | null | undefined;
type NodeMetrics = Record<string, number | null>;

export interface PerfSample {
  nodes: Record<string, { name: string; metrics: NodeMetrics }>;
  keys: string[];
  history: {
    timestamps: number[]; nodes?: Record<string, string>; series: Record<string, Record<string, (number | null)[]>>; resolution?: number;
  } | null;
}

// Nodes listed at most (the rest is counted)
const MAX_NODES = 200;
// History: points per metric over the time range
const HISTORY_POINTS = 10;

// Every metric of the performance page (not the per pool / breaker ones)
export const AI_PERF_METRICS: MetricDef[] = [...new Map(PERF_GROUPS.flatMap(g => g.metrics).map(d => [d.key, d])).values()];
export const AI_PERF_KEYS = AI_PERF_METRICS.map(d => d.key).join(',');

// Per node columns of the performance table (all metrics would be too wide)
const PERF_COLUMNS = ['index_rate', 'index_latency_ms', 'bulk_latency_ms', 'query_rate', 'query_latency_ms', 'fetch_latency_ms',
  'heap_percent', 'gc_young_ms_per_s', 'gc_old_ms_per_s', 'merge_ms_per_s', 'merge_throttled_ms_per_s', 'refresh_ms_per_s',
  'disk_read_mb_s', 'disk_write_mb_s', 'transport_rx_mb_s', 'transport_tx_mb_s', 'query_cache_hit_ratio', 'fielddata_evictions_rate'];

export function num(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '-';
  return Math.abs(v) >= 100 ? String(Math.round(v)) : String(Math.round(v * 100) / 100);
}

function gb(v: number | null | undefined): string {
  return v === null || v === undefined ? '-' : `${Math.round(v / 1024 ** 3 * 10) / 10}GB`;
}

function cell(v: Cell): string {
  if (typeof v === 'number') return num(v);
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  return v === null || v === undefined || v === '' ? '-' : String(v);
}

export function table(headers: string[], rows: Cell[][]): string {
  return [headers.join(' | '), ...rows.map(r => r.map(cell).join(' | '))].join('\n');
}

function unitLabel(d: MetricDef): string {
  return d.bytes ? `${d.label} (bytes)` : d.unit ? `${d.label} (${d.unit})` : d.label;
}

// One row per node, busiest CPU first
export function nodeTable(nodes: NodeSummary[]): string {
  const sorted = [...nodes].sort((a, b) => (b.cpu_percent ?? -1) - (a.cpu_percent ?? -1));
  const rows = sorted.slice(0, MAX_NODES).map(n => [
    n.name, n.role_letters || '-', n.group, n.master ? 'yes' : '', n.version, n.cpu_percent, n.cpu_cores, n.load?.[0],
    n.heap_percent, gb(n.heap_max), n.mem_percent, n.disk_percent, gb(n.disk_free), n.index_rate, n.search_rate,
    n.write_queue, n.search_queue, n.write_rejected_rate, n.search_rejected_rate, n.pressure_percent,
    n.gc_old_rate === null || n.gc_old_rate === undefined ? null : n.gc_old_rate * 60, n.gc_old_time_rate,
    n.swap_total ? gb(n.swap_total) : 'off',
  ]);
  const text = table(['node', 'roles', 'tier', 'master', 'version', 'cpu%', 'cores', 'load1', 'heap%', 'heap max', 'ram%', 'disk%',
    'disk free', 'index docs/s', 'search q/s', 'write queue', 'search queue', 'write rej/s', 'search rej/s', 'indexing pressure%',
    'old GC/min', 'old GC ms/s', 'swap'], rows);
  return nodes.length > MAX_NODES ? `${text}\n... ${nodes.length - MAX_NODES} more nodes` : text;
}

export function totalsLine(t: ClusterTotals | null | undefined, nodeCount: number): string {
  if (!t) return `${nodeCount} nodes`;
  return `${nodeCount} nodes; average CPU ${num(t.cpu_percent)}%, heap ${num(t.heap_percent)}%, RAM ${num(t.mem_percent)}%, ` +
    `disk ${num(t.disk_percent)}% (${gb(t.disk_used)} of ${gb(t.disk_total)}); ` +
    `indexing ${num(t.index_rate)} docs/s, search ${num(t.search_rate)} queries/s`;
}

// Current performance values per node (latest sample)
export function perfTable(perf: PerfSample): string {
  const defs = PERF_COLUMNS.map(k => AI_PERF_METRICS.find(d => d.key === k)!).filter(Boolean);
  const nodes = Object.values(perf.nodes).slice(0, MAX_NODES);
  return table(['node', ...defs.map(unitLabel)], nodes.map(n => [n.name, ...defs.map(d => n.metrics[d.key])]));
}

// Thread pools with activity (sum over the nodes, node with the longest queue) and circuit breakers
export function poolsAndBreakers(perf: PerfSample): string {
  const nodes = Object.values(perf.nodes);
  const sum = (key: string) => aggregate(nodes.map(n => n.metrics[key]), 'sum');
  const top = (key: string) => {
    let best: { v: number; name: string } | null = null;
    for (const n of nodes) {
      const v = n.metrics[key];
      if (v !== null && v !== undefined && (!best || v > best.v)) best = { v, name: n.name };
    }
    return best;
  };
  const pools = namesWithPrefix(perf.keys, 'tp')
    .map(p => ({ p, active: sum(`tp.${p}.active`), queue: sum(`tp.${p}.queue`), rejected: sum(`tp.${p}.rejected_rate`), max: top(`tp.${p}.queue`) }))
    .filter(x => (x.active ?? 0) > 0 || (x.queue ?? 0) > 0 || (x.rejected ?? 0) > 0);
  const breakers = namesWithPrefix(perf.keys, 'br')
    .map(b => ({ b, max: top(`br.${b}.percent`), trips: sum(`br.${b}.tripped_rate`) }))
    .filter(x => x.max);
  const multi = nodes.length > 1;
  const parts = [
    'Thread pools with activity' + (multi ? ' (sum over the nodes)' : '') + ':',
    pools.length ? table(['pool', 'active threads', 'queue', 'rejections/s', ...(multi ? ['longest queue on'] : [])],
      pools.map(x => [x.p, x.active, x.queue, x.rejected, ...(multi ? [x.max && x.max.v > 0 ? `${x.max.name} (${num(x.max.v)})` : '-'] : [])]))
      : 'none',
    '',
    'Circuit breakers:',
    breakers.length ? table(['breaker', multi ? 'highest % of limit' : '% of limit', ...(multi ? ['on node'] : []), 'trips/s'],
      breakers.map(x => [x.b, x.max!.v, ...(multi ? [x.max!.name] : []), x.trips])) : 'none',
  ];
  return parts.join('\n');
}

// History over the last `minutes`: per metric HISTORY_POINTS averages (oldest first), for several nodes the
// cluster line (sum / average / max as on the performance page) and the 3 busiest nodes
export function historySummary(perf: PerfSample, minutes: number, metrics: MetricDef[] = AI_PERF_METRICS,
                               from: number | null = null): string {
  const h = perf.history;
  if (!h || h.timestamps.length < 2) {
    return from !== null ? `No history for ${rangeText(minutes, from)}.` : 'No history yet (performance polling collects it while on).';
  }
  const last = h.timestamps[h.timestamps.length - 1];
  const start = Math.max(0, h.timestamps.findIndex(t => t >= (from ?? last - minutes * 60)));
  const ts = h.timestamps.slice(start);
  const span = ts[ts.length - 1] - ts[0];
  const points = Math.min(HISTORY_POINTS, ts.length);
  const bucketOf = (i: number) => Math.min(points - 1, Math.floor(((ts[i] - ts[0]) / (span || 1)) * points));
  const names = { ...(h.nodes ?? {}) };
  for (const [id, n] of Object.entries(perf.nodes)) names[id] ??= n.name;
  const lines: string[] = [];
  for (const def of metrics) {
    const perNode = Object.entries(h.series[def.key] ?? {}).map(([id, data]) => ({ id, data: data.slice(start) }));
    if (!perNode.some(n => n.data.some(v => v !== null))) continue;
    const line = ts.map((_, i) => perNode.length === 1 ? perNode[0].data[i] : aggregate(perNode.map(n => n.data[i]), def.agg));
    const buckets: (number | null)[][] = Array.from({ length: points }, () => []);
    line.forEach((v, i) => buckets[bucketOf(i)].push(v));
    const series = buckets.map(b => aggregate(b, 'avg')).map(num).join(' ');
    let text = `${unitLabel(def)}${perNode.length > 1 ? ` [cluster ${def.agg}]` : ''}: ${series}`;
    if (perNode.length > 1) {
      const busiest = perNode.map(n => ({ id: n.id, avg: aggregate(n.data, 'avg'), peak: aggregate(n.data, 'max') }))
        .filter(n => n.avg !== null).sort((a, b) => (b.avg ?? 0) - (a.avg ?? 0)).slice(0, 3);
      text += ` | highest (avg / peak): ${busiest.map(n => `${names[n.id] ?? n.id} ${num(n.avg)} / ${num(n.peak)}`).join(', ')}`;
    }
    lines.push(text);
  }
  const step = Math.round(span / points / 60 * 10) / 10;
  const when = from !== null
    ? `${Math.round(span / 60)} minutes from ${new Date(ts[0] * 1000).toISOString().slice(0, 16).replace('T', ' ')} UTC`
    : `Last ${Math.round(span / 60)} minutes`;
  const stored = h.resolution ? ` (stored as ${resolutionLabel(h.resolution)})` : '';
  return `${when}, ${points} averages per metric${stored} (oldest first, each ~${step} min):\n${lines.join('\n')}`;
}

// Settings card: API settings with their fallback, node settings set explicitly (automatic ones left out)
export function settingsContext(s: SettingsData): string {
  const parts: string[] = [];
  if (s.api === null) parts.push(`Cluster settings set through the API: not available (${s.errors['cluster'] ?? 'error'})`);
  else if (!s.api.length) parts.push('Cluster settings set through the API: none');
  else parts.push('Cluster settings set through the API:', table(['setting', 'persistent', 'transient', 'value without it'],
    s.api.map(a => [a.key, a.persistent, a.transient, a.default])));
  if (s.node_settings === null) {
    parts.push(`Node settings: not available (${s.errors['nodes'] ?? 'error'})`);
  } else {
    parts.push(`Node settings set explicitly (elasticsearch.yml / -E) on ${s.nodes_total} nodes:`, table(['setting', 'value'],
      s.node_settings.map(n => [n.key, n.same ? n.value
        : n.per_node && n.values.length > 3 ? `${n.values.length} different values (one per node or so)`
        : n.values.map(v => `${v.value ?? 'not set'} on ${v.count} node${v.count === 1 ? '' : 's'}`).join('; ')])));
  }
  return parts.join('\n');
}

// Health page triage: cluster health, failed / unknown advisor checks, settings, nodes
export function clusterHealthContext(clusterName: string, health: any, totals: ClusterTotals | null, nodes: NodeSummary[],
                                     flags: { swap_on: string[]; compressed_oops_off: string[] } | null, advisor: AdvisorData | null,
                                     settings: SettingsData | null = null): string {
  const h = health ?? {};
  const healthKeys = ['status', 'number_of_nodes', 'number_of_data_nodes', 'active_primary_shards', 'active_shards',
    'relocating_shards', 'initializing_shards', 'unassigned_shards', 'delayed_unassigned_shards', 'number_of_pending_tasks',
    'number_of_in_flight_fetch', 'task_max_waiting_in_queue_millis', 'active_shards_percent_as_number'];
  const parts = [
    `Cluster: ${clusterName}`,
    'Health: ' + healthKeys.filter(k => h[k] !== undefined).map(k => `${k}=${cell(h[k])}`).join(', '),
    'Totals: ' + totalsLine(totals, nodes.length),
  ];
  if (flags?.swap_on.length) parts.push(`Swap on: ${flags.swap_on.join(', ')}`);
  if (flags?.compressed_oops_off.length) parts.push(`Compressed oops off: ${flags.compressed_oops_off.join(', ')}`);
  parts.push('');
  if (advisor) {
    const bad = advisor.checks.filter(c => c.status !== 'pass');
    parts.push(`Elmo health advisor: ${advisor.checks.length} checks, ${advisor.failed} failed, ${advisor.unknown} unknown (data missing)`);
    for (const c of bad) {
      let line = `- [${c.status === 'unknown' ? 'unknown' : c.severity}] ${c.title}: ${c.summary}`;
      if (c.nodes.length) line += ` | nodes (${c.nodes_total}): ${c.nodes.slice(0, 10).join(', ')}${c.nodes_total > 10 ? ', ...' : ''}`;
      if (c.items.length) line += ` | ${c.items.slice(0, 5).join('; ')}${c.items_total > 5 ? `; ... (${c.items_total})` : ''}`;
      parts.push(line);
    }
    const passed = advisor.checks.filter(c => c.status === 'pass').map(c => c.title);
    if (passed.length) parts.push(`Passed: ${passed.join(', ')}`);
  } else {
    parts.push('Elmo health advisor: not loaded');
  }
  parts.push('', settings ? settingsContext(settings) : 'Settings: not loaded');
  parts.push('', 'Nodes (busiest CPU first; rates per second since the previous sample):', nodeTable(nodes));
  return parts.join('\n');
}
