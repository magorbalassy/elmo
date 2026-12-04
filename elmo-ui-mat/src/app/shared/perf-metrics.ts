// Catalog of the performance metrics (keys as computed in backend/perf_stats.py): labels, units, how the
// cluster line is aggregated, and the groups shown on the performance page.
import { formatBytes } from './poller';
import { formatRate } from './nodes';

export type Aggregate = 'sum' | 'avg' | 'max';

export interface MetricDef {
  key: string;
  label: string;
  unit: string;
  agg: Aggregate;
  bytes?: boolean;
  help?: string;
  cluster?: boolean;  // cluster-level value (not per node): in the history as one entity, not in the node tables
}

export type PerfGroupId = 'indexing' | 'search' | 'threadpools' | 'jvm' | 'merges' | 'caches' | 'breakers' | 'io';

export interface PerfGroup {
  id: PerfGroupId;
  label: string;
  metrics: MetricDef[];  // empty for thread pools / breakers: built from the selected pool / breaker
}

const m = (key: string, label: string, unit: string, agg: Aggregate, help?: string): MetricDef => ({ key, label, unit, agg, help });

export const PERF_GROUPS: PerfGroup[] = [
  {
    id: 'indexing', label: 'Indexing', metrics: [
      m('index_rate', 'Indexing rate', 'docs/s', 'sum', 'Documents indexed per second (primaries + replicas)'),
      { ...m('primary_index_rate', 'Indexing rate (primaries)', 'docs/s', 'sum',
        'Documents indexed per second into the primaries only, without the replicas: about what the clients send'), cluster: true },
      m('index_latency_ms', 'Indexing latency', 'ms', 'avg', 'Average time per indexed document'),
      m('bulk_rate', 'Bulk requests', '/s', 'sum', 'Shard-level bulk operations per second'),
      m('bulk_latency_ms', 'Bulk latency', 'ms', 'avg', 'Average time per shard-level bulk operation'),
      m('tp.write.queue', 'Write queue', '', 'sum', 'Write thread pool queue'),
      m('tp.write.rejected_rate', 'Write rejections', '/s', 'sum', 'Write thread pool rejections per second'),
      m('refresh_ms_per_s', 'Refresh time', 'ms/s', 'sum', 'Time spent refreshing per second'),
      m('flush_rate', 'Flushes', '/s', 'sum'),
    ]
  },
  {
    id: 'search', label: 'Search', metrics: [
      m('query_rate', 'Query rate', '/s', 'sum', 'Shard-level queries per second'),
      m('query_latency_ms', 'Query latency', 'ms', 'avg', 'Average time per shard-level query'),
      m('fetch_rate', 'Fetch rate', '/s', 'sum'),
      m('fetch_latency_ms', 'Fetch latency', 'ms', 'avg'),
      m('tp.search.queue', 'Search queue', '', 'sum', 'Search thread pool queue'),
      m('tp.search.rejected_rate', 'Search rejections', '/s', 'sum'),
      m('open_contexts', 'Open search contexts', '', 'sum'),
      m('scroll_current', 'Open scrolls', '', 'sum'),
    ]
  },
  { id: 'threadpools', label: 'Thread pools', metrics: [] },
  {
    id: 'jvm', label: 'JVM & GC', metrics: [
      m('heap_percent', 'Heap used', '%', 'avg'),
      m('gc_young_rate', 'Young GC', '/s', 'sum'),
      m('gc_young_ms_per_s', 'Young GC time', 'ms/s', 'avg'),
      m('gc_old_rate', 'Old GC', '/s', 'sum'),
      m('gc_old_ms_per_s', 'Old GC time', 'ms/s', 'avg'),
    ]
  },
  {
    id: 'merges', label: 'Merges & refresh', metrics: [
      m('merges_current', 'Running merges', '', 'sum'),
      m('merge_ms_per_s', 'Merge time', 'ms/s', 'sum'),
      m('merge_throttled_ms_per_s', 'Merge throttling', 'ms/s', 'sum', 'Time merges were throttled per second'),
      m('refresh_ms_per_s', 'Refresh time', 'ms/s', 'sum'),
      m('flush_ms_per_s', 'Flush time', 'ms/s', 'sum'),
    ]
  },
  {
    id: 'caches', label: 'Caches', metrics: [
      m('query_cache_hit_ratio', 'Query cache hit ratio', '%', 'avg', 'Hits / lookups in the interval ("-" without lookups)'),
      m('request_cache_hit_ratio', 'Request cache hit ratio', '%', 'avg'),
      m('query_cache_evictions_rate', 'Query cache evictions', '/s', 'sum'),
      m('request_cache_evictions_rate', 'Request cache evictions', '/s', 'sum'),
      { ...m('fielddata_bytes', 'Fielddata size', '', 'sum'), bytes: true },
      m('fielddata_evictions_rate', 'Fielddata evictions', '/s', 'sum'),
    ]
  },
  { id: 'breakers', label: 'Circuit breakers', metrics: [] },
  {
    id: 'io', label: 'Disk & network', metrics: [
      m('disk_read_mb_s', 'Disk read', 'MB/s', 'sum', 'Linux only (fs.io_stats)'),
      m('disk_write_mb_s', 'Disk write', 'MB/s', 'sum', 'Linux only (fs.io_stats)'),
      m('disk_read_ops_rate', 'Disk read ops', '/s', 'sum'),
      m('disk_write_ops_rate', 'Disk write ops', '/s', 'sum'),
      m('transport_rx_mb_s', 'Transport received', 'MB/s', 'sum', 'Node to node traffic'),
      m('transport_tx_mb_s', 'Transport sent', 'MB/s', 'sum'),
      m('http_open', 'Open HTTP connections', '', 'sum'),
    ]
  },
];

export function threadPoolMetrics(pool: string): MetricDef[] {
  return [
    m(`tp.${pool}.active`, `${pool}: active threads`, '', 'sum'),
    m(`tp.${pool}.queue`, `${pool}: queue`, '', 'sum'),
    m(`tp.${pool}.rejected_rate`, `${pool}: rejections`, '/s', 'sum'),
  ];
}

export function breakerMetrics(breaker: string): MetricDef[] {
  return [
    m(`br.${breaker}.percent`, `${breaker}: used of limit`, '%', 'max'),
    m(`br.${breaker}.tripped_rate`, `${breaker}: trips`, '/s', 'sum'),
  ];
}

// Names found in the metric keys, e.g. "tp.write.queue" -> "write"
export function namesWithPrefix(keys: string[], prefix: 'tp' | 'br'): string[] {
  const suffix = prefix === 'tp' ? '.queue' : '.percent';
  return keys.filter(k => k.startsWith(prefix + '.') && k.endsWith(suffix))
    .map(k => k.slice(prefix.length + 1, -suffix.length)).sort();
}

export function formatMetric(def: MetricDef, v: number | null | undefined): string {
  if (v === null || v === undefined) return '-';
  if (def.bytes) return formatBytes(v);
  if (def.unit === '%') return `${Math.round(v * 10) / 10}`;
  return formatRate(v);
}

export function aggregate(values: (number | null | undefined)[], agg: Aggregate): number | null {
  const v = values.filter((x): x is number => x !== null && x !== undefined);
  if (!v.length) return null;
  if (agg === 'sum') return v.reduce((a, b) => a + b, 0);
  if (agg === 'max') return Math.max(...v);
  return v.reduce((a, b) => a + b, 0) / v.length;
}
