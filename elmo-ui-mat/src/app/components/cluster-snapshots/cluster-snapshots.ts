import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { snapshotsRequest } from '../../shared/ai-sources';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling, formatBytes } from '../../shared/poller';
import { formatDuration } from '../cluster-tasks/cluster-tasks';

// GET /api/clusters/{uuid}/snapshots (backend/snapshot_summary.py)
interface SlmPolicy {
  name: string;
  snapshot_name: string;
  schedule: string;
  repository: string;
  retention: Record<string, unknown> | null;
  last_success_at: number | null;
  last_success_snapshot: string | null;
  last_failure_at: number | null;
  last_failure_snapshot: string | null;
  last_failure_details: string | null;
  failing: boolean;
  next_run_at: number | null;
  in_progress: string | null;
  taken: number | null;
  failed: number | null;
  deleted: number | null;
}
interface Repository { name: string; type: string; settings: Record<string, string>; }
interface RunningSnapshot {
  snapshot: string; repository: string; state: string; started_at: number | null;
  shards_done: number; shards_failed: number; shards_total: number;
  bytes_total: number | null; bytes_done: number | null; percent: number | null;
}
interface Snapshot {
  snapshot: string; repository: string; state: string; started_at: number | null; ended_at: number | null;
  duration_ms: number | null; shards_total: number; shards_failed: number; policy: string | null; reason: string | null;
}
interface SnapshotsData {
  slm_mode: string | null;
  policies: SlmPolicy[] | null;
  repositories: Repository[] | null;
  running: RunningSnapshot[] | null;
  recent: Snapshot[] | null;
  recent_total: number | null;
  errors: Record<string, string>;
  now: number;
  collected_at: number;
}

const PART_LABELS: Record<string, string> = {
  slm_status: 'SLM status', policies: 'SLM policies', repositories: 'Repositories', running: 'Running snapshots',
  recent: 'Snapshots',
};

@Component({
  selector: 'app-cluster-snapshots',
  standalone: true,
  imports: [
    CommonModule,
    MatButtonModule,
    MatIconModule,
    MatProgressBarModule,
    MatProgressSpinnerModule,
    MatTooltipModule,
    RefreshControlComponent
  ],
  templateUrl: './cluster-snapshots.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-snapshots.scss'
})
export class ClusterSnapshotsComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);

  polling = new ClusterPolling();
  uuid = signal('');
  data = signal<SnapshotsData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  readonly bytes = formatBytes;
  readonly duration = formatDuration;

  partErrors = computed(() => Object.entries(this.data()?.errors ?? {}).map(([k, v]) => ({ label: PART_LABELS[k] ?? k, error: v })));

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'Are the backups healthy? (SLM policies, repositories, running and newest snapshots)',
      ready: () => !!this.data(),
      build: () => of(snapshotsRequest(this.data())),
    }, inject(DestroyRef));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getSnapshots(uuid, manual).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        this.polling.sync(res.data);
        this.data.set(res.data);
        this.lastUpdated.set(new Date(res.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load snapshots');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  // "3h ago" / "in 5h" relative to the collection time
  ago(ms: number | null): string {
    const now = this.data()?.now;
    if (ms === null || !now) return '-';
    const diff = now - ms;
    const text = formatDuration(Math.abs(diff)).replace(/ \d+s$/, '');
    return diff >= 0 ? `${text} ago` : `in ${text}`;
  }

  stateClass(state: string): string {
    return { SUCCESS: 'ok', PARTIAL: 'warn', FAILED: 'bad', IN_PROGRESS: 'busy', INCOMPATIBLE: 'bad' }[state] ?? '';
  }

  settingsText(r: Repository): string {
    return Object.entries(r.settings).map(([k, v]) => `${k}: ${v}`).join(', ') || '-';
  }
}
