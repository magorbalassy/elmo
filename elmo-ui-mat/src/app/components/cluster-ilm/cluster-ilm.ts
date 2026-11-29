import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { formatAge, ilmRequest } from '../../shared/ai-sources';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { SelectSearchComponent, matchesSearch } from '../select-search/select-search';
import { IndexDetailComponent } from '../cluster-indices/index-detail';
import { ClusterPolling } from '../../shared/poller';

// GET /api/clusters/{uuid}/ilm (backend/ilm_summary.py)
interface IlmIndex {
  index: string;
  policy: string | null;
  phase: string | null;
  action: string | null;
  step: string | null;
  failed_step: string | null;
  step_since: number | null;
  in_step_ms: number | null;
  age_ms: number | null;
  error_type: string | null;
  reason: string | null;
  retry_count: number | null;
  auto_retry: boolean | null;
  problem: 'error' | 'stuck' | null;
}
interface IlmPhase { name: string; min_age: string | null; actions: Record<string, unknown>; }
interface IlmPolicy { name: string; missing: boolean; phases: IlmPhase[]; modified: string | null; indices: number; problems: number; }
interface IlmData {
  operation_mode: string | null;
  indices: IlmIndex[];
  policies: IlmPolicy[];
  managed: number;
  errors_count: number;
  stuck_count: number;
  phases: Record<string, number>;
  stuck_hours: number;
  errors: Record<string, string>;
  collected_at: number;
}

// Index rows shown at most (the filters narrow them down)
const MAX_ROWS = 500;

@Component({
  selector: 'app-cluster-ilm',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatTooltipModule,
    RefreshControlComponent,
    SelectSearchComponent,
    IndexDetailComponent
  ],
  templateUrl: './cluster-ilm.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-ilm.scss'
})
export class ClusterIlmComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);

  polling = new ClusterPolling();
  uuid = signal('');
  data = signal<IlmData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);
  detail = signal<string | null>(null);

  onlyProblems = signal(true);
  search = signal('');
  phase = signal('');
  policy = signal('');

  readonly age = formatAge;
  readonly maxRows = MAX_ROWS;

  phaseList = computed(() => Object.entries(this.data()?.phases ?? {}).map(([name, count]) => ({ name, count })));
  partErrors = computed(() => Object.entries(this.data()?.errors ?? {}));
  matching = computed(() => {
    const d = this.data();
    if (!d) return [];
    const text = this.search().trim().toLowerCase();
    return d.indices.filter(i => (!this.onlyProblems() || i.problem)
      && (!this.phase() || i.phase === this.phase())
      && (!this.policy() || i.policy === this.policy())
      && (!text || i.index.toLowerCase().includes(text)));
  });
  rows = computed(() => this.matching().slice(0, MAX_ROWS));
  usedPolicies = computed(() => (this.data()?.policies ?? []).filter(p => p.indices || p.missing));
  policySearch = signal('');
  shownPolicies = computed(() => this.usedPolicies().filter(p => matchesSearch(this.policySearch(), p.name)));
  unusedCount = computed(() => (this.data()?.policies.length ?? 0) - this.usedPolicies().length);
  showUnused = signal(false);
  policies = computed(() => this.showUnused() ? this.data()?.policies ?? [] : this.usedPolicies());

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'Why are indices stuck in ILM? (indices with a problem, policies)',
      ready: () => !!this.data(),
      build: () => of(ilmRequest(this.data())),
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
        this.detail.set(null);
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getIlm(uuid, manual).pipe(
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
        this.error.set(res.error || 'Failed to load the ILM data');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  // Indices of one policy (from the policies table)
  showPolicy(name: string): void {
    this.policy.set(name);
    this.onlyProblems.set(false);
  }

  actions(p: IlmPhase): string {
    return Object.keys(p.actions).join(', ') || '-';
  }

  actionsJson(p: IlmPhase): string {
    return JSON.stringify(p.actions, null, 1);
  }
}
