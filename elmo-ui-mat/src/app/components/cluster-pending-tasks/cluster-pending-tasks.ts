import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling } from '../../shared/poller';
import { table } from '../../shared/ai-context';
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

// Tasks sent to Ask AI (longest waiting first)
const AI_TASKS = 50;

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
      build: () => this.aiRequest(),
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

  // Toolbar Ask AI: the counts, the kinds and the longest waiting tasks of the last sample
  private aiRequest(): Observable<AiChatRequest> {
    const d = this.data()!;
    const parts = [
      `Pending cluster tasks: ${d.total} (executing ${d.executing}), oldest waiting ${formatDuration(d.oldest_ms)}`,
      'Per priority: ' + (this.priorities().map(([p, n]) => `${p} ${n}`).join(', ') || 'none'),
    ];
    if (d.total) {
      parts.push('', 'Per kind of change:', table(['kind', 'count', 'oldest wait'], d.kinds.map(k => [k.kind, k.count, formatDuration(k.oldest_ms)])));
      parts.push('', `Longest waiting (${Math.min(AI_TASKS, d.tasks.length)} of ${d.total}):`,
        table(['wait', 'priority', 'executing', 'source'], d.tasks.slice(0, AI_TASKS).map(t =>
          [formatDuration(t.time_in_queue_ms), t.priority, t.executing, t.source.slice(0, 300)])));
    }
    return of({
      title: `Pending tasks: ${d.total}`,
      question: 'Why are these cluster state changes waiting for the master? Is it a problem, what causes it and what should I do?',
      context: contextBlock('Elasticsearch pending cluster tasks (collected by Elmo)', parts.join('\n')),
    });
  }
}
