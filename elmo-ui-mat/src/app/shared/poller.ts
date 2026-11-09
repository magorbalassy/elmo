import { Signal } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { EMPTY, Observable, combineLatest, fromEvent, map, merge, startWith, switchMap, timer, of } from 'rxjs';

export const REFRESH_OPTIONS = [
  { label: '5s', value: 5 },
  { label: '10s', value: 10 },
  { label: '30s', value: 30 },
  { label: '60s', value: 60 },
  { label: 'Paused', value: 0 },
];

/**
 * Ticks for polling: immediately, then every `refreshSeconds` (0 = paused: one load only).
 * No ticks while the browser tab is hidden; a tick as soon as it is visible again.
 * `manual$` adds ticks for the refresh button.
 * Must be called in an injection context (field initializer / constructor).
 */
export function pollTicks(refreshSeconds: Signal<number>, manual$: Observable<void>): Observable<void> {
  const visible$ = fromEvent(document, 'visibilitychange').pipe(
    startWith(null),
    map(() => !document.hidden)
  );
  const scheduled$ = combineLatest([toObservable(refreshSeconds), visible$]).pipe(
    switchMap(([seconds, visible]) => !visible ? EMPTY : seconds > 0 ? timer(0, seconds * 1000) : of(0))
  );
  return merge(scheduled$, manual$).pipe(map(() => undefined));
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
