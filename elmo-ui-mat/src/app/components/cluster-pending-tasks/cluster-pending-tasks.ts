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
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling } from '../../shared/poller';
import { pendingRequest } from '../../shared/ai-sources';
import { formatDuration } from '../cluster-tasks/cluster-tasks';

// GET /api/clusters/{uuid}/pending_tasks (backend/pending_summary.py)
interface PendingTask {
  insert_order: number | null;
  priority: string | null;
  kind: string;
  source: string;
  executing: boolean;
  time_in_queue_ms: number | null;
}
interface PendingData {
  total: number;
  executing: number;
  oldest_ms: number | null;
  priorities: Record<string, number>;
  kinds: { kind: string; count: number; oldest_ms: number }[];
  limit: number;
  tasks: PendingTask[];
  collected_at: number;
}

@Component({
  selector: 'app-cluster-pending-tasks',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule, RefreshControlComponent],
  templateUrl: './cluster-pending-tasks.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-pending-tasks.scss'
})
export class ClusterPendingTasksComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);

  polling = new ClusterPolling();
  uuid = signal('');
  data = signal<PendingData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  readonly duration = formatDuration;

  // Priorities with tasks, in the master's order
  priorities = computed(() => Object.entries(this.data()?.priorities ?? {}).filter(([, n]) => n > 0));

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'Why are cluster changes waiting for the master? (pending tasks by kind and priority, the longest waiting)',
      ready: () => !!this.data(),
      build: () => of(pendingRequest(this.data())),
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
          return this.backend.getPendingTasks(uuid, manual).pipe(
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
        this.error.set(res.error || 'Failed to load pending tasks');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  priorityClass(p: string): string {
    return p === 'IMMEDIATE' || p === 'URGENT' ? 'bad' : p === 'HIGH' ? 'warn' : '';
  }

}
