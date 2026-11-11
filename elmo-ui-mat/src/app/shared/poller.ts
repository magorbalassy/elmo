import { Signal, WritableSignal, computed, signal } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { EMPTY, Observable, Subject, combineLatest, fromEvent, map, merge, startWith, switchMap, timer, of } from 'rxjs';
import { BackendService, PollDataType } from '../services/backend';

// Polling intervals (seconds). 0 = manual: in the refresh select this pauses only the current tab,
// in the cluster dialog it means "fetched once, then only on manual refresh" for everyone.
export const REFRESH_OPTIONS = [
  { label: '5s', value: 5 },
  { label: '10s', value: 10 },
  { label: '30s', value: 30 },
  { label: '1m', value: 60 },
  { label: '2m', value: 120 },
  { label: '5m', value: 300 },
  { label: 'Manual', value: 0 },
];

/**
 * Ticks for polling: immediately, then every `refreshSeconds` (0 = one load only).
 * No ticks while the browser tab is hidden; a tick as soon as it is visible again.
 * `manual$` adds ticks for the refresh button. Emits true for manual ticks.
 * Must be called in an injection context (field initializer / constructor).
 */
export function pollTicks(refreshSeconds: Signal<number>, manual$: Observable<void>): Observable<boolean> {
  const visible$ = fromEvent(document, 'visibilitychange').pipe(
    startWith(null),
    map(() => !document.hidden)
  );
  const scheduled$ = combineLatest([toObservable(refreshSeconds), visible$]).pipe(
    switchMap(([seconds, visible]) => !visible ? EMPTY : seconds > 0 ? timer(0, seconds * 1000) : of(0)),
    map(() => false)
  );
  return merge(scheduled$, manual$.pipe(map(() => true)));
}

/**
 * Polling of collected data. The interval belongs to the cluster and data type (stored in the backend,
 * shared by all users): the backend fetches from Elasticsearch at most once per interval, and the page
 * follows the interval returned with each response. "Manual" only pauses this tab.
 * Must be created in an injection context.
 */
export class ClusterPolling {
  readonly interval: WritableSignal<number>;
  readonly paused = signal(false);
  // Value of the refresh select and the tick rate (0 = manual)
  readonly refresh = computed(() => this.paused() ? 0 : this.interval());
  private manual$ = new Subject<void>();
  readonly ticks$: Observable<boolean>;

  // alsoSets: data types changed together with this one in the refresh select (e.g. indices + index rates)
  constructor(private backend: BackendService, private dataType: PollDataType, defaultSeconds: number,
              private alsoSets: PollDataType[] = []) {
    this.interval = signal(defaultSeconds);
    this.ticks$ = pollTicks(this.refresh, this.manual$);
  }

  refreshNow(): void {
    this.manual$.next();
  }

  // Changed in the refresh select
  select(uuid: string, seconds: number): void {
    if (seconds === 0) {
      this.paused.set(true);
      return;
    }
    this.paused.set(false);
    this.interval.set(seconds);
    const values = Object.fromEntries([this.dataType, ...this.alsoSets].map(t => [t, seconds]));
    this.backend.setPolling(uuid, values).subscribe({ error: () => {} });
  }

  // Interval returned with collected data (someone else may have changed it)
  sync(seconds: unknown): void {
    if (typeof seconds === 'number' && seconds !== this.interval()) {
      this.interval.set(seconds);
    }
  }

  reset(): void {
    this.paused.set(false);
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
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), sizes.length - 1);
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
}
