import { ChangeDetectionStrategy, Component, DestroyRef, HostListener, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { num, table } from '../../shared/ai-context';
import { formatRate } from '../../shared/nodes';
import { formatBytes } from '../../shared/poller';
import type { Pipeline } from './cluster-ingest';

// GET /api/clusters/{uuid}/ingest/pipelines/{name} (backend/ingest_stats.py summarize_processors, pipeline_nodes)
interface PipelineDetail {
  name: string;
  pipeline: Pipeline | null;
  processors: { position: number; name: string; type: string; count: number; failed: number; current: number; time_ms: number; avg_ms: number | null; time_percent: number | null }[];
  nodes: { id: string; name: string; count: number; failed: number; current: number; docs_rate: number | null; latency_ms: number | null; failed_rate: number | null }[];
  nodes_total: number;
  nodes_error: string | null;
  collected_at: number;
}

// Panel on the right: one pipeline's numbers, its processors (asked when opened) and its busiest nodes
@Component({
  selector: 'app-pipeline-detail',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule],
  templateUrl: './pipeline-detail.html',
  styleUrl: './pipeline-detail.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class PipelineDetailComponent {
  private backend = inject(BackendService);
  private drawer = inject(NodeDrawerService);
  aiChat = inject(AiChatService);

  uuid = input.required<string>();
  name = input.required<string>();
  closed = output<void>();

  data = signal<PipelineDetail | null>(null);
  error = signal('');
  loading = signal(false);

  readonly rate = formatRate;
  readonly bytes = formatBytes;

  constructor() {
    // Open: the toolbar Ask AI button asks about this pipeline
    this.aiChat.register('panel', {
      hint: 'Why is this pipeline slow or failing? (its rates, processors and busiest nodes)',
      ready: () => !!this.data(),
      build: () => of(this.aiRequest(this.data()!)),
    }, inject(DestroyRef));

    // Another pipeline clicked: load it
    effect(() => {
      const name = this.name();
      this.uuid();
      this.data.set(null);
      this.load(name);
    });
  }

  // Not when the Esc closed the node drawer opened from this panel, or the AI chat on top
  @HostListener('document:keydown.escape', ['$event'])
  onEscape(e: Event): void {
    if (!e.defaultPrevented && !this.drawer.node() && !this.aiChat.request()) this.closed.emit();
  }

  askAi(): void {
    if (this.data()) this.aiChat.open(this.aiRequest(this.data()!));
  }

  // The pipeline's numbers, its processors and its busiest nodes
  private aiRequest(d: PipelineDetail): AiChatRequest {
    const p = d.pipeline;
    const parts = [
      `Ingest pipeline: ${d.name}`,
      p ? `Docs/s ${num(p.docs_rate)}, time per doc ${num(p.latency_ms)} ms (${num(p.lifetime_latency_ms)} ms since the nodes started), ` +
        `failures/s ${num(p.failed_rate)} (${p.failed} since the nodes started, of ${p.count} docs), in flight ${p.current}`
        : `Not in the ingest data: ${d.nodes_error || 'removed?'}`,
      '', 'Processors (counted since each node started; "failed" includes failures handled by ignore_failure / on_failure):',
      d.processors.length ? table(['#', 'processor', 'type', 'docs', 'failed', 'ms per doc', '% of the time'],
        d.processors.map(r => [r.position, r.name, r.type, r.count, r.failed, r.avg_ms, r.time_percent])) : 'no processor stats',
      '', `Busiest nodes (${d.nodes.length} of ${d.nodes_total}):`,
      d.nodes.length ? table(['node', 'docs/s', 'ms per doc', 'failures/s', 'in flight', 'docs'],
        d.nodes.map(n => [n.name, n.docs_rate, n.latency_ms, n.failed_rate, n.current, n.count])) : 'none',
    ];
    return {
      title: `Pipeline: ${d.name}`,
      question: 'Is this ingest pipeline slow or failing? Which processors cost the most time or fail, and what should I change?',
      context: contextBlock('Elasticsearch ingest pipeline stats (collected by Elmo)', parts.join('\n')),
    };
  }

  refresh(): void {
    this.load(this.name());
  }

  openNode(id: string, name: string): void {
    this.drawer.open(this.uuid(), id, name);
  }

  private load(name: string): void {
    this.loading.set(true);
    this.error.set('');
    this.backend.getPipelineDetail(this.uuid(), name).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      if (name !== this.name()) return;  // answer for a pipeline not shown anymore
      this.loading.set(false);
      if (res.success && res.data) {
        this.data.set(res.data);
      } else {
        this.error.set(res.error || 'Failed to load the pipeline');
      }
    });
  }
}
