// Node summary as returned by GET /api/clusters/{uuid}/nodes/summary (prepared in backend/node_summary.py)
export interface NodeSummary {
  id: string;
  name: string;
  ip?: string;
  roles: string[];
  role_letters: string;
  group: NodeGroup;
  master: boolean;
  cpu_percent?: number;
  load?: (number | null)[] | null;
  mem_used?: number;
  mem_total?: number;
  mem_percent?: number;
  heap_used?: number;
  heap_max?: number;
  heap_percent?: number;
  disk_total?: number;
  disk_used?: number;
  disk_free?: number;
  disk_percent?: number;
  swap_total?: number;
  swap_used?: number;
  compressed_oops?: boolean | null;
}

export type NodeGroup = 'hot' | 'warm' | 'cold' | 'frozen' | 'content' | 'master' | 'ml' | 'coordinating';

// Display order, labels and (light) tile colors per tier / role group
export const NODE_GROUPS: { id: NodeGroup; label: string; color: string; border: string }[] = [
  { id: 'hot', label: 'Hot', color: '#ffcdd2', border: '#e57373' },
  { id: 'warm', label: 'Warm', color: '#ffe0b2', border: '#ffb74d' },
  { id: 'cold', label: 'Cold', color: '#bbdefb', border: '#64b5f6' },
  { id: 'frozen', label: 'Frozen', color: '#ffffff', border: '#b0bec5' },
  { id: 'content', label: 'Content', color: '#e1bee7', border: '#ba68c8' },
  { id: 'master', label: 'Master', color: '#c8e6c9', border: '#81c784' },
  { id: 'ml', label: 'ML', color: '#b2dfdb', border: '#4db6ac' },
  { id: 'coordinating', label: 'Coordinating / Ingest', color: '#c8e6c9', border: '#81c784' },
];

export function groupInfo(id: NodeGroup) {
  return NODE_GROUPS.find(g => g.id === id) ?? NODE_GROUPS[NODE_GROUPS.length - 1];
}

// Bar colors: heap orange > 75%, red > 85%; disk at the ES default watermarks (85% low, 90% high)
export const HEAP_THRESHOLDS = { warn: 75, danger: 85 };
export const DISK_THRESHOLDS = { warn: 85, danger: 90 };

export function levelColor(value: number | null | undefined, t: { warn: number; danger: number }): string {
  if (value === null || value === undefined) return '#9e9e9e';
  if (value > t.danger) return '#e53935';
  if (value > t.warn) return '#fb8c00';
  return '#43a047';
}

// Cluster-wide flag from the names of affected nodes: none -> green, some -> yellow, all -> red
export function flagColor(affected: number, total: number): 'green' | 'yellow' | 'red' {
  if (affected === 0) return 'green';
  return affected >= total ? 'red' : 'yellow';
}
