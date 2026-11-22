import { signal } from '@angular/core';

// Chart history kept in the backend (memory: last 2 hours of samples; disk: as set per cluster in Settings > History)

export type SeriesMap = Record<string, Record<string, (number | null)[]>>;

export interface HistoryData {
  timestamps: number[];
  nodes: Record<string, string>;
  series: SeriesMap;
  // 1-minute / 5-minute points: the maximum of each point (null for full detail)
  maximums?: SeriesMap | null;
  // seconds per point: 0 = each sample, 60, 300
  resolution?: number;
}

// Query of the history part of a request (see the backend's history_series)
export interface HistoryQuery {
  since: number;
  start: number;
  end: number;
  resolution: number;
}

// Presets of the range pickers (minutes); longer than 2 hours come from the disk history
export const HISTORY_RANGES = [
  { label: '15 min', value: 15 }, { label: '30 min', value: 30 }, { label: '1 hour', value: 60 },
  { label: '2 hours', value: 120 }, { label: '6 hours', value: 360 }, { label: '12 hours', value: 720 },
  { label: '24 hours', value: 1440 }, { label: '3 days', value: 4320 }, { label: '7 days', value: 10080 },
];
// Lengths of a window with a start time (minutes)
export const WINDOW_LENGTHS = [
  { label: '1 hour', value: 60 }, { label: '3 hours', value: 180 }, { label: '6 hours', value: 360 },
  { label: '12 hours', value: 720 }, { label: '24 hours', value: 1440 },
];
// Live ranges up to this many minutes are read from the backend's memory, sample by sample
const MEMORY_MINUTES = 120;

function minutesText(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440} day${minutes === 1440 ? '' : 's'}`;
  if (minutes % 60 === 0) return `${minutes / 60} hour${minutes === 60 ? '' : 's'}`;
  return `${minutes} min`;
}

// "last 6 hours" / "3 hours from 20 Nov, 14:00"
export function rangeText(minutes: number, start: number | null): string {
  if (start === null) return `last ${minutesText(minutes)}`;
  const d = new Date(start * 1000);
  return `${minutesText(minutes)} from ${d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })}, ` +
    d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

// History part of a one-off request (Ask AI): the range up to now, or the window
export function windowQuery(minutes: number, start: number | null): HistoryQuery {
  const from = start ?? Math.floor(Date.now() / 1000 - minutes * 60 - 60);
  return { since: 0, start: from, end: start !== null ? start + minutes * 60 : 0, resolution: -1 };
}

export function resolutionLabel(seconds: number): string {
  return seconds >= 300 ? '5-minute points' : seconds >= 60 ? '1-minute points' : 'each sample';
}

// Collected history of a page: appended while live, loaded once for a window with a start time.
// `minutes` of the range, `start` (epoch seconds) of a window or null (live, up to now).
export class HistoryBuffer {
  readonly timestamps = signal<number[]>([]);
  readonly values = signal<SeriesMap>({});
  readonly maximums = signal<SeriesMap>({});
  readonly names = signal<Record<string, string>>({});
  readonly resolution = signal(0);
  private loadedKey = '';

  // Changes when the history has to be loaded again (window moved, or live range beyond the memory)
  static key(minutes: number, start: number | null): string {
    if (start !== null) return `window:${start}:${minutes}`;
    return minutes > MEMORY_MINUTES ? `long:${minutes}` : 'live';
  }

  reset(): void {
    this.timestamps.set([]);
    this.values.set({});
    this.maximums.set({});
    this.resolution.set(0);
    this.loadedKey = '';
  }

  query(minutes: number, start: number | null): HistoryQuery {
    const key = HistoryBuffer.key(minutes, start);
    if (key !== this.loadedKey) this.reset();
    const ts = this.timestamps();
    const last = ts.length ? ts[ts.length - 1] : 0;
    if (start !== null) {
      const end = start + minutes * 60;
      // loaded once: ask for nothing more
      return this.loadedKey ? { since: end, start: 0, end, resolution: this.resolution() } : { since: 0, start, end, resolution: -1 };
    }
    if (minutes <= MEMORY_MINUTES) return { since: last, start: 0, end: 0, resolution: 0 };
    return this.loadedKey
      ? { since: last, start: 0, end: 0, resolution: this.resolution() }
      : { since: 0, start: Math.floor(Date.now() / 1000 - minutes * 60), end: 0, resolution: -1 };
  }

  // Add what the backend returned for query(minutes, start); nodes appearing later get nulls for the earlier points
  append(h: HistoryData, minutes: number, start: number | null): void {
    this.loadedKey = HistoryBuffer.key(minutes, start);
    this.resolution.set(h.resolution ?? 0);
    this.names.set({ ...this.names(), ...h.nodes });
    if (!h.timestamps.length) return;
    const oldLength = this.timestamps().length;
    let ts = [...this.timestamps(), ...h.timestamps];
    const merge = (oldMap: SeriesMap, added: SeriesMap): SeriesMap => {
      const out: SeriesMap = {};
      for (const key of new Set([...Object.keys(oldMap), ...Object.keys(added)])) {
        const old = oldMap[key] ?? {};
        const add = added[key] ?? {};
        const perNode: Record<string, (number | null)[]> = {};
        for (const id of new Set([...Object.keys(old), ...Object.keys(add)])) {
          perNode[id] = [
            ...(old[id] ?? new Array(oldLength).fill(null)),
            ...(add[id] ?? new Array(h.timestamps.length).fill(null)),
          ];
        }
        out[key] = perNode;
      }
      return out;
    };
    const values = merge(this.values(), h.series);
    const maximums = merge(this.maximums(), h.maximums ?? {});
    // Live: keep the range (at least the 2 hours of memory, so a shorter range can grow back without a reload)
    if (start === null) {
      const keep = Math.max(minutes, MEMORY_MINUTES) * 60;
      const drop = ts.findIndex(t => t >= ts[ts.length - 1] - keep);
      if (drop > 0) {
        ts = ts.slice(drop);
        for (const map of [values, maximums]) {
          for (const perNode of Object.values(map)) {
            for (const id of Object.keys(perNode)) perNode[id] = perNode[id].slice(drop);
          }
        }
      }
    }
    this.timestamps.set(ts);
    this.values.set(values);
    this.maximums.set(maximums);
  }

  // Points of the range: timestamps and, per metric and node, the values (or the maximums of coarser points)
  window(minutes: number, start: number | null, peak = false): { ts: number[]; values: SeriesMap; first: number } {
    const all = this.timestamps();
    const from = start ?? (all.length ? all[all.length - 1] - minutes * 60 : 0);
    const to = start !== null ? start + minutes * 60 : Infinity;
    let first = all.findIndex(t => t >= from);
    if (first < 0) first = all.length;
    let last = all.length;
    while (last > first && all[last - 1] > to) last--;
    const source = peak && this.resolution() ? this.maximums() : this.values();
    const values: SeriesMap = {};
    for (const [key, perNode] of Object.entries(source)) {
      values[key] = {};
      for (const [id, data] of Object.entries(perNode)) values[key][id] = data.slice(first, last);
    }
    return { ts: all.slice(first, last), values, first };
  }
}
