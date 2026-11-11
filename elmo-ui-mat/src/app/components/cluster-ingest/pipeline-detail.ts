import { ChangeDetectionStrategy, Component, HostListener, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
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

  uuid = input.required<string>();
  name = input.required<string>();
  closed = output<void>();

  data = signal<PipelineDetail | null>(null);
  error = signal('');
  loading = signal(false);

  readonly rate = formatRate;
  readonly bytes = formatBytes;

  constructor() {
    // Another pipeline clicked: load it
    effect(() => {
      const name = this.name();
      this.uuid();
      this.data.set(null);
      this.load(name);
    });
  }

  // Not when the Esc closed the node drawer opened from this panel
  @HostListener('document:keydown.escape', ['$event'])
  onEscape(e: Event): void {
    if (!e.defaultPrevented && !this.drawer.node()) this.closed.emit();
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
