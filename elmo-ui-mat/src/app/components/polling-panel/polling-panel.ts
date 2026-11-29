import { ChangeDetectionStrategy, Component, DestroyRef, HostListener, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subject, catchError, of, switchMap, timer } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, PollDataType, PollingInfo, PollingUpdate, StandardResponse } from '../../services/backend';
import { POLL_OPTIONS } from '../../shared/poller';
import { formatDuration } from '../cluster-tasks/cluster-tasks';

// While open, the state of each data type (last fetch, duration, error) is read again this often
const STATUS_SECONDS = 5;

export const POLL_TYPES: { id: PollDataType; label: string; api: string }[] = [
  { id: 'health', label: 'Cluster health', api: '_cluster/health: health bar, auto intervals' },
  { id: 'nodes', label: 'Node stats', api: '_nodes/stats: node tiles / table, node drawer' },
  { id: 'performance', label: 'Performance', api: '_nodes/stats: performance page and its history' },
  { id: 'pressure', label: 'Indexing pressure', api: '_nodes/stats: indexing pressure page' },
  { id: 'shards', label: 'Shards', api: '_cat/shards + _cat/recovery: shards page, node drawer' },
  { id: 'indices', label: 'Indices', api: '_cat/indices + data streams: indices page' },
  { id: 'index_stats', label: 'Index rates', api: '_stats per index: indexing / search rates on the indices page' },
  { id: 'ingest', label: 'Ingest pipelines', api: '_nodes/stats/ingest: ingest page and its history' },
  { id: 'tasks', label: 'Tasks', api: '_tasks: tasks page, node drawer' },
  { id: 'pending_tasks', label: 'Pending tasks', api: '_cluster/pending_tasks: pending tasks page' },
  { id: 'snapshots', label: 'Snapshots', api: '_slm/policy + status, _snapshot repositories / status / newest 100: snapshots page, advisor' },
  { id: 'jobs', label: 'Jobs', api: '_transform/_stats, _ml anomaly detector + datafeed stats, _ccr/stats + info: jobs page, advisor' },
  { id: 'settings', label: 'Settings', api: '_cluster/settings (with defaults) + _nodes/settings: settings card of the health page' },
  { id: 'advisor', label: 'Health advisor', api: '_health_report (light), settings, ILM errors, certificates, license; voting exclusions every 10 min' },
];

// Background polling of one cluster: on / off for the cluster and per data type, intervals (admin),
// and what each data type's last fetch did
@Component({
  selector: 'app-polling-panel',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatSelectModule, MatSlideToggleModule, MatTooltipModule],
  templateUrl: './polling-panel.html',
  styleUrl: './polling-panel.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class PollingPanelComponent {
  private backend = inject(BackendService);
  private destroyRef = inject(DestroyRef);

  uuid = input.required<string>();
  closed = output<void>();
  // Polling info after each load / change (the cluster page's toggle follows it)
  changed = output<PollingInfo>();

  readonly types = POLL_TYPES;
  readonly options = POLL_OPTIONS;
  readonly isAdmin = this.backend.isAdmin;

  data = signal<PollingInfo | null>(null);
  error = signal('');
  saving = signal(false);
  now = signal(Date.now());
  private reload$ = new Subject<void>();

  constructor() {
    // Load at once and every STATUS_SECONDS; reload$ restarts the timer (after a change)
    effect(() => {
      this.uuid();
      this.data.set(null);
      this.reload$.next();
    });
    this.reload$.pipe(
      switchMap(() => timer(0, STATUS_SECONDS * 1000).pipe(
        switchMap(() => this.backend.getPolling(this.uuid()).pipe(
          catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
        ))
      )),
      takeUntilDestroyed(this.destroyRef)
    ).subscribe(res => this.apply(res));
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    this.closed.emit();
  }

  setAll(on: boolean): void {
    this.save({ all: on });
  }

  setEnabled(type: PollDataType, on: boolean): void {
    this.save({ enabled: { [type]: on } });
  }

  setInterval(type: PollDataType, value: number | 'auto'): void {
    this.save({ intervals: { [type]: value === 'auto' ? null : value } });
  }

  // Value of the interval select ('auto': mat-select shows no option for null)
  selected(type: PollDataType): number | 'auto' {
    const d = this.data();
    return !d || d.auto.includes(type) ? 'auto' : d.intervals[type];
  }

  // A stored interval not in POLL_OPTIONS (set through the API) gets its own option
  hasOption(seconds: number): boolean {
    return this.options.some(o => o.value === seconds);
  }

  isAuto(type: PollDataType): boolean {
    return this.data()?.auto_types.includes(type) ?? false;
  }

  ago(epochSeconds: number | null | undefined): string {
    if (!epochSeconds) return '-';
    return `${formatDuration(Math.max(1000, Math.round(this.now() - epochSeconds * 1000)))} ago`;
  }

  private save(update: PollingUpdate): void {
    this.saving.set(true);
    this.backend.setPolling(this.uuid(), update).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      this.saving.set(false);
      this.apply(res);
    });
  }

  private apply(res: StandardResponse): void {
    this.now.set(Date.now());
    if (res.success && res.data) {
      this.data.set(res.data);
      this.error.set('');
      this.changed.emit(res.data);
    } else {
      this.error.set(res.error || 'Failed to load polling');
    }
  }
}
