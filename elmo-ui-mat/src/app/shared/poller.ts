import { signal } from '@angular/core';
import { EMPTY, Observable, Subject, distinctUntilChanged, fromEvent, map, merge, startWith, switchMap, timer } from 'rxjs';

// Background polling intervals offered in the polling panel (seconds)
export const POLL_OPTIONS = [
  { label: '5s', value: 5 },
  { label: '10s', value: 10 },
  { label: '30s', value: 30 },
  { label: '1m', value: 60 },
  { label: '2m', value: 120 },
  { label: '5m', value: 300 },
  { label: '10m', value: 600 },
  { label: '30m', value: 1800 },
  { label: '1h', value: 3600 },
];

/**
 * Ticks for reading collected data: immediately, then `next$` seconds after each response (repeating every
 * `fallbackSeconds()` until the next response, e.g. after errors). No ticks while the browser tab is hidden;
 * a tick as soon as it is visible again. `manual$` adds ticks for the refresh button. Emits true for manual ticks.
 */
export function pollTicks(next$: Observable<number>, fallbackSeconds: () => number, manual$: Observable<void>): Observable<boolean> {
  const visible$ = fromEvent(document, 'visibilitychange').pipe(
    startWith(null),
    map(() => !document.hidden),
    distinctUntilChanged()
  );
  const scheduled$ = visible$.pipe(
    switchMap(visible => !visible ? EMPTY : next$.pipe(
      startWith(0),
      switchMap(seconds => timer(seconds * 1000, Math.max(fallbackSeconds(), 2) * 1000))
    )),
    map(() => false)
  );
  return merge(scheduled$, manual$.pipe(map(() => true)));
}

// Background polling fields returned with collected data (backend sample_response)
export interface PollingState {
  poll_interval?: number;
  polled?: boolean;
  next_in?: number;
}

/**
 * Reading of collected data. The backend polls the cluster in the background (per cluster and data type,
 * set in the cluster page's polling panel); pages only read its cache, just after each new sample (`next_in`
 * returned with the data). Refresh fetches from the cluster at once.
 */
export class ClusterPolling {
  readonly interval = signal(0);
  readonly polled = signal(true);
  private next$ = new Subject<number>();
  private manual$ = new Subject<void>();
  readonly ticks$: Observable<boolean>;

  constructor() {
    this.ticks$ = pollTicks(this.next$, () => this.interval() || 30, this.manual$);
  }

  refreshNow(): void {
    this.manual$.next();
  }

  // Polling state returned with collected data: schedules the next read
  sync(data: PollingState): void {
    if (typeof data.poll_interval === 'number') this.interval.set(data.poll_interval);
    if (typeof data.polled === 'boolean') this.polled.set(data.polled);
    if (typeof data.next_in === 'number') this.next$.next(data.next_in);
  }

  reset(): void {
    this.polled.set(true);
  }
}

// Per-browser UI settings; storage can be unavailable (private mode, blocked site data)
export function loadSetting<T>(key: string, fallback: T): T {
  try {
    const value = localStorage.getItem(`elmo.${key}`);
    return value !== null ? JSON.parse(value) as T : fallback;
  } catch {
    return fallback;
  }
}

export function saveSetting<T>(key: string, value: T): void {
  try {
    localStorage.setItem(`elmo.${key}`, JSON.stringify(value));
  } catch {
    // ignore
  }
}

export function formatBytes(bytes?: number | null): string {
  if (bytes === null || bytes === undefined || isNaN(bytes)) return '-';
  if (bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  const i = Math.max(0, Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
}
