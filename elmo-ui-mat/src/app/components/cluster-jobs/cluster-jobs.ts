import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { jobsRequest } from '../../shared/ai-sources';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling } from '../../shared/poller';
import { formatDuration } from '../cluster-tasks/cluster-tasks';

// GET /api/clusters/{uuid}/jobs (backend/jobs_summary.py); each list failed first
interface Transform {
  id: string; state: string; failed: boolean; reason: string | null; health: string | null; node: string | null;
  checkpoint: number | null; checkpoint_at: number | null; operations_behind: number | null;
}
interface MlJob {
  id: string; state: string; failed: boolean; reason: string | null; node: string | null;
  latest_record_at: number | null; lag_ms: number | null; processed_records: number | null; memory_status: string | null;
  datafeed: string | null; datafeed_state: string | null; datafeed_reason: string | null;
}
interface Follower {
  id: string; state: string; failed: boolean; reason: string | null; remote_cluster: string | null;
  leader_index: string | null; operations_behind: number | null; read_errors: number;
}
interface JobsData {
  transforms: Transform[] | null;
  ml: MlJob[] | null;
  ccr: Follower[] | null;
  failed: Record<'transforms' | 'ml' | 'ccr', number | null>;
  errors: Record<string, string>;
  unlicensed: string[];
  now: number;
  collected_at: number;
}

const PART_LABELS: Record<string, string> = {
  transforms: 'Transforms', ml_jobs: 'ML jobs', ml_datafeeds: 'ML datafeeds', ccr_stats: 'CCR followers',
  ccr_info: 'CCR follower status',
};

@Component({
  selector: 'app-cluster-jobs',
  standalone: true,
  imports: [
    CommonModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatTooltipModule,
    RefreshControlComponent
  ],
  templateUrl: './cluster-jobs.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: '../cluster-snapshots/cluster-snapshots.scss'
})
export class ClusterJobsComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);

  polling = new ClusterPolling();
  uuid = signal('');
  data = signal<JobsData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  readonly duration = formatDuration;

  partErrors = computed(() => Object.entries(this.data()?.errors ?? {}).map(([k, v]) => ({ label: PART_LABELS[k] ?? k, error: v })));
  // Sections without jobs are hidden
  empty = computed(() => {
    const d = this.data();
    return !!d && !d.transforms?.length && !d.ml?.length && !d.ccr?.length;
  });

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'Are the transforms, ML jobs and CCR followers healthy?',
      ready: () => !!this.data() && !this.empty(),
      build: () => of(jobsRequest(this.data())),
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
          return this.backend.getJobs(uuid, manual).pipe(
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
        this.error.set(res.error || 'Failed to load jobs');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  // "3h ago" relative to the collection time
  ago(ms: number | null): string {
    const now = this.data()?.now;
    if (ms === null || !now) return '-';
    return `${formatDuration(Math.max(0, now - ms)).replace(/ \d+s$/, '')} ago`;
  }

  num(value: number | null): string {
    return value === null ? '-' : value.toLocaleString();
  }

  stateClass(state: string | null, failed: boolean): string {
    if (failed) return 'bad';
    return ({ started: 'ok', indexing: 'busy', opened: 'ok', active: 'ok', stopped: '', closed: '', paused: 'warn',
      stopping: 'warn', closing: 'warn', opening: 'busy', aborting: 'warn' } as Record<string, string>)[state ?? ''] ?? '';
  }
}
