import { ChangeDetectionStrategy, Component, HostListener, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { UNASSIGNED_REASONS } from '../../shared/shards';

// Shard copy to explain; node = the node holding an assigned copy
export interface ExplainTarget {
  index: string;
  shard: number;
  primary: boolean;
  node: string | null;
}

interface Reason {
  decider: string;
  decision: string;
  explanations: { text: string; nodes: string[] }[];
}

interface NodeGroup {
  decision: string;
  reasons: Reason[];
  nodes: string[];
}

// GET /api/clusters/{uuid}/shards/explain (prepared in backend/collector.py summarize_explain)
interface Explain {
  index: string;
  shard: number;
  primary: boolean;
  current_state: string;
  current_node?: string | null;
  unassigned_info?: Record<string, unknown> | null;
  can_allocate?: string | null;
  allocate_explanation?: string | null;
  can_remain_on_current_node?: string | null;
  can_remain_reasons: { decider: string; decision: string; explanation: string }[];
  can_rebalance_cluster?: string | null;
  can_rebalance_to_other_node?: string | null;
  rebalance_explanation?: string | null;
  node_groups: NodeGroup[];
  raw: unknown;
  collected_at: number;
}

// Node names listed per group before "show all"
const NODES_SHOWN = 12;

@Component({
  selector: 'app-shard-explain',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule],
  templateUrl: './shard-explain.html',
  styleUrl: './shard-explain.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class ShardExplainComponent {
  private backend = inject(BackendService);

  uuid = input.required<string>();
  target = input.required<ExplainTarget>();
  closed = output<void>();

  data = signal<Explain | null>(null);
  error = signal('');
  loading = signal(false);
  showRaw = signal(false);
  expanded = signal<Set<number>>(new Set());

  readonly nodesShown = NODES_SHOWN;
  readonly reasonHelp = UNASSIGNED_REASONS;

  constructor() {
    // A new target (another row clicked): explain it
    effect(() => {
      const t = this.target();
      this.uuid();
      this.data.set(null);
      this.expanded.set(new Set());
      this.load(t);
    });
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    this.closed.emit();
  }

  refresh(): void {
    this.load(this.target());
  }

  private load(t: ExplainTarget): void {
    this.loading.set(true);
    this.error.set('');
    this.backend.getAllocationExplain(this.uuid(), t.index, t.shard, t.primary, t.node).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      // ignore answers for a target that is not shown anymore
      if (t !== this.target()) return;
      this.loading.set(false);
      if (res.success && res.data) {
        this.data.set(res.data);
      } else {
        this.error.set(res.error || 'Allocation explain failed');
      }
    });
  }

  toggleNodes(i: number): void {
    this.expanded.update(set => {
      const next = new Set(set);
      next.has(i) ? next.delete(i) : next.add(i);
      return next;
    });
  }

  infoEntries(info: Record<string, unknown>): { key: string; value: string }[] {
    return Object.entries(info).map(([key, value]) => ({ key: key.replace(/_/g, ' '), value: typeof value === 'object' ? JSON.stringify(value) : String(value) }));
  }

  // yes / no / throttled / worse_balance... as a color class
  level(decision?: string | null): string {
    const d = (decision ?? '').toLowerCase();
    if (d === 'yes') return 'ok';
    if (d === 'no' || d === 'no_valid_shard_copy' || d === 'no_attempt') return 'bad';
    return 'wait';
  }

  rawJson(): string {
    return JSON.stringify(this.data()?.raw, null, 2);
  }
}
