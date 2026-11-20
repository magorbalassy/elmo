import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterLink } from '@angular/router';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
import { AiChatService, contextBlock } from '../../services/ai-chat';
import { NodeSummary } from '../../shared/nodes';
import { loadSetting, saveSetting } from '../../shared/poller';

type Severity = 'critical' | 'warning' | 'info';

// GET /api/clusters/{uuid}/advisor (backend/advisor.py evaluate)
export interface AdvisorCheck {
  id: string;
  category: string;
  title: string;
  severity: Severity;
  status: 'fail' | 'pass' | 'unknown';
  summary: string;
  threshold: string;
  nodes: string[];
  nodes_total: number;
  items: string[];
  items_total: number;
  link: string | null;
}
// TLS certificates of the answering node and the license (from the advisor sample)
export interface CertificateInfo {
  subject: string;
  issuer: string;
  serial: string;
  expiry: number | null;
  days_left: number | null;
  has_private_key: boolean;
  sources: string[];
}
export interface LicenseInfo {
  type: string;
  status: string;
  issued_to: string;
  expiry: number | null;
  days_left: number | null;
}
export interface AdvisorData {
  checks: AdvisorCheck[];
  certificates: CertificateInfo[] | null;
  license: LicenseInfo | null;
  counts: Record<Severity, number>;
  failed: number;
  unknown: number;
  total: number;
  categories: Record<string, string>;
  health_report_status: string | null;
  errors: Record<string, string>;
  polled: boolean;
  collected_at: number;
}
// GET /api/clusters/{uuid}/advisor/health_details
interface HealthDetail {
  error?: string;
  status?: string;
  symptom?: string;
  impacts?: { severity: number; description: string; areas: string[] }[];
  diagnosis?: { cause: string; action: string; help_url: string; resources: { type: string; items: string[] }[] }[];
}

// Health advisor card on the cluster page: failed checks (most severe first), passed ones on request
@Component({
  selector: 'app-advisor-card',
  standalone: true,
  imports: [CommonModule, RouterLink, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatSlideToggleModule, MatTooltipModule],
  templateUrl: './advisor-card.html',
  styleUrl: './advisor-card.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class AdvisorCardComponent {
  private backend = inject(BackendService);
  private drawer = inject(NodeDrawerService);
  aiChat = inject(AiChatService);

  uuid = input.required<string>();
  // Read again whenever the page's node data is updated (the checks use it too)
  tick = input<Date | null>(null);
  // Node names -> ids (to open the node drawer)
  nodes = input<NodeSummary[]>([]);
  // Each advisor answer (the page shows the certificates / license from it)
  loaded = output<AdvisorData>();

  data = signal<AdvisorData | null>(null);
  error = signal('');
  loading = signal(false);
  expanded = signal<Set<string>>(new Set());
  showPassed = signal<boolean>(loadSetting('advisor.showPassed', false));
  showDetails = signal<boolean>(loadSetting('advisor.details', false));
  details = signal<Record<string, HealthDetail> | null>(null);
  detailsError = signal('');
  detailsLoading = signal(false);

  private nodeIds = computed(() => new Map(this.nodes().map(n => [n.name, n.id])));
  visible = computed(() => (this.data()?.checks ?? []).filter(c => c.status !== 'pass' || this.showPassed()));
  passed = computed(() => (this.data()?.checks ?? []).filter(c => c.status === 'pass').length);
  // Changes only with a new advisor sample (not with every read)
  private advisorAt = computed(() => this.data()?.collected_at ?? null);
  hasEsFindings = computed(() => (this.data()?.checks ?? []).some(c => c.category === 'es' && c.status === 'fail'));

  constructor() {
    effect(() => saveSetting('advisor.showPassed', this.showPassed()));
    effect(() => saveSetting('advisor.details', this.showDetails()));
    // Another cluster: start over
    effect(() => {
      this.uuid();
      untracked(() => {
        this.data.set(null);
        this.details.set(null);
        this.expanded.set(new Set());
      });
    });
    effect(() => {
      this.tick();
      const uuid = this.uuid();
      untracked(() => this.load(uuid, false));
    });
    // Details of the indicators that are not green: when switched on and when the advisor data is new
    effect(() => {
      const at = this.advisorAt();
      if (this.showDetails() && at && this.hasEsFindings()) untracked(() => this.loadDetails());
    });
  }

  refresh(): void {
    this.load(this.uuid(), true);
  }

  toggle(id: string): void {
    this.expanded.update(set => {
      const next = new Set(set);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  }

  openNode(name: string): void {
    const id = this.nodeIds().get(name);
    if (id) this.drawer.open(this.uuid(), id, name);
  }

  canOpen(name: string): boolean {
    return this.nodeIds().has(name);
  }

  icon(c: AdvisorCheck): string {
    if (c.status === 'pass') return 'check_circle';
    if (c.status === 'unknown') return 'help';
    return c.severity === 'critical' ? 'error' : c.severity === 'warning' ? 'warning' : 'info';
  }

  askAi(c: AdvisorCheck): void {
    const lines = [
      `Check: ${c.title} (${this.data()?.categories[c.category] ?? c.category})`,
      `Result: ${c.status === 'unknown' ? 'unknown (data not available)' : `failed, severity ${c.severity}`}`,
      `Summary: ${c.summary}`,
    ];
    if (c.threshold) lines.push(`Threshold: ${c.threshold}`);
    if (c.nodes.length) lines.push(`Nodes (${c.nodes_total}): ${c.nodes.join(', ')}`);
    if (c.items.length) lines.push(`Items (${c.items_total}):`, ...c.items.map(i => `- ${i}`));
    const det = this.detailOf(c);
    for (const d of det?.diagnosis ?? []) lines.push(`Elasticsearch diagnosis - cause: ${d.cause}; action: ${d.action}`);
    this.aiChat.open({
      title: `Advisor: ${c.title}`,
      question: 'Explain this finding: what does it mean for the cluster, what is the likely cause, and what should I do?',
      context: contextBlock('Elmo health advisor check', lines.join('\n')),
    });
  }

  detailOf(c: AdvisorCheck): HealthDetail | null {
    return c.category === 'es' ? this.details()?.[c.id.replace(/^es_/, '')] ?? null : null;
  }

  private load(uuid: string, refresh: boolean): void {
    this.loading.set(true);
    this.backend.getAdvisor(uuid, refresh).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      if (uuid !== this.uuid()) return;
      this.loading.set(false);
      if (res.success && res.data) {
        const prev = this.data()?.collected_at;
        this.data.set(res.data);
        this.loaded.emit(res.data);
        this.error.set('');
        if (refresh && prev === res.data.collected_at && this.showDetails()) this.loadDetails();
      } else {
        this.error.set(res.error || 'Failed to load the health advisor');
      }
    });
  }

  private loadDetails(): void {
    const uuid = this.uuid();
    this.detailsLoading.set(true);
    this.backend.getHealthDetails(uuid).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      if (uuid !== this.uuid()) return;
      this.detailsLoading.set(false);
      if (res.success && res.data) {
        this.details.set(res.data.indicators);
        this.detailsError.set('');
      } else {
        this.detailsError.set(res.error || 'Failed to load the health report details');
      }
    });
  }
}
