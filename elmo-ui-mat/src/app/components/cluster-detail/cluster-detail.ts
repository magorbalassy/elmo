import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonModule } from '@angular/material/button';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { BackendService, StandardResponse } from '../../services/backend';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { PollingPanelComponent } from '../polling-panel/polling-panel';
import { AdvisorCardComponent, AdvisorData, CertificateInfo, LicenseInfo } from '../advisor-card/advisor-card';
import { SettingsCardComponent, SettingsData } from '../settings-card/settings-card';

// Certificates / license: highlighted when they expire within this many days (as the advisor check)
const EXPIRY_WARN_DAYS = 30;
import { ClusterPolling, formatBytes } from '../../shared/poller';
import { ClusterTotals, NodeSummary, formatRate } from '../../shared/nodes';
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { clusterHealthContext } from '../../shared/ai-context';

interface NodesSummary {
  cluster_name: string;
  health: any;
  nodes: NodeSummary[];
  totals: ClusterTotals;
  poll_interval: number;
  collected_at: number;
  flags: { swap_on: string[]; compressed_oops_off: string[]; compressed_oops_unknown: string[] };
}

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule,
    RouterLink,
    MatCardModule,
    MatChipsModule,
    MatIconModule,
    MatButtonModule,
    MatExpansionModule,
    MatTooltipModule,
    MatProgressBarModule,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    RefreshControlComponent,
    PollingPanelComponent,
    AdvisorCardComponent,
    SettingsCardComponent
  ],
  templateUrl: './cluster-detail.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-detail.scss'
})
export class ClusterDetailComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  // Reading of the node stats collected in the background
  polling = new ClusterPolling();
  uuid = signal('');
  readonly isAdmin = this.backend.isAdmin;
  // Background polling of the whole cluster (null = not loaded yet), the per data type panel
  pollingAll = signal<boolean | null>(null);
  pollingOpen = signal(false);

  data = signal<NodesSummary | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  health = computed(() => this.data()?.health ?? null);
  nodes = computed(() => this.data()?.nodes ?? []);
  totals = computed(() => this.data()?.totals ?? null);

  readonly bytes = formatBytes;
  readonly rate = formatRate;

  // From the advisor card's answers
  private advisor = signal<AdvisorData | null>(null);
  // From the settings card
  settings = signal<SettingsData | null>(null);
  certificates = signal<CertificateInfo[] | null>(null);
  license = signal<LicenseInfo | null>(null);
  advisorErrors = signal<Record<string, string>>({});

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'What to look at first? (cluster health, advisor findings, settings, node stats)',
      ready: () => !!this.data(),
      build: () => this.aiRequest(),
    }, inject(DestroyRef));

    // Per cluster: poll; a request still running skips the next tick (slow cluster), a new cluster cancels it
    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.advisor.set(null);
        this.settings.set(null);
        this.certificates.set(null);
        this.license.set(null);
        this.advisorErrors.set({});
        this.pollingAll.set(null);
        this.backend.getPolling(uuid).subscribe({
          next: res => { if (res.success && uuid === this.uuid()) this.pollingAll.set(res.data.all); },
          error: () => {}
        });
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getNodesSummary(uuid, manual).pipe(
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
        this.error.set(res.error || 'Failed to load nodes');
      }
    });
  }

  setPollingAll(on: boolean): void {
    const uuid = this.uuid();
    this.backend.setPolling(uuid, { all: on }).subscribe({
      next: res => {
        if (uuid !== this.uuid()) return;
        if (res.success) {
          this.pollingAll.set(res.data.all);
        } else {
          this.pollingAll.set(!on);
        }
      },
      error: () => { if (uuid === this.uuid()) this.pollingAll.set(!on); }
    });
  }

  // Toolbar Ask AI: the cluster health, the advisor findings and the node stats
  private aiRequest(): Observable<AiChatRequest> {
    const d = this.data()!;
    return of({
      title: `Cluster: ${d.cluster_name}`,
      question: 'What should I look at first in this cluster? Rank the problems by urgency, explain the likely causes and what to do.',
      context: contextBlock('Elasticsearch cluster overview (collected by Elmo)',
        clusterHealthContext(d.cluster_name, d.health, d.totals, d.nodes, d.flags, this.advisor(), this.settings())),
    });
  }

  advisorLoaded(d: AdvisorData): void {
    this.advisor.set(d);
    this.certificates.set(d.certificates);
    this.license.set(d.license);
    this.advisorErrors.set(d.errors ?? {});
  }

  expiring(days: number | null): boolean {
    return days !== null && days < EXPIRY_WARN_DAYS;
  }

  daysText(days: number): string {
    return days < 0 ? `expired ${-days} day(s) ago` : `${days} day(s) left`;
  }

  certTooltip(c: CertificateInfo): string {
    const expiry = c.expiry ? new Date(c.expiry).toLocaleDateString() : '-';
    return [`Subject: ${c.subject}`, `Issuer: ${c.issuer}`, `Serial: ${c.serial}`, `Expires: ${expiry}`,
      `Private key: ${c.has_private_key ? 'yes' : 'no'}`, ...c.sources.map(s => `In: ${s}`)].join('\n');
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }

  getHealthColor(status: string): string {
    switch (status) {
      case 'green': return '#4caf50';
      case 'yellow': return '#ff9800';
      case 'red': return '#f44336';
      default: return '#9e9e9e';
    }
  }

  getActivePercent(): number {
    const h = this.health();
    if (!h) return 0;
    const total = h.active_shards + h.unassigned_shards + h.relocating_shards + h.initializing_shards;
    return total ? (h.active_shards / total) * 100 : 0;
  }
}
