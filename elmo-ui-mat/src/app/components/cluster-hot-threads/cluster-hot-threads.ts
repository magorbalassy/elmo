import { Component, computed, effect, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, map, of } from 'rxjs';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService, StandardResponse } from '../../services/backend';
import { AiChatService, contextBlock } from '../../services/ai-chat';
import { loadSetting, saveSetting } from '../../shared/poller';
import { NodeSummary } from '../../shared/nodes';
import { SelectSearchComponent, matchesSearch } from '../select-search/select-search';

interface NodeHotThreads { id: string; name: string; text: string; busy: boolean; }

const THREADS_OPTIONS = [3, 5, 10];
const ALL = '_all';
const MATCHING = '_matching';

@Component({
  selector: 'app-cluster-hot-threads',
  standalone: true,
  imports: [
    CommonModule,
    MatIconModule,
    MatButtonModule,
    MatFormFieldModule,
    MatSelectModule,
    MatExpansionModule,
    MatProgressSpinnerModule,
    SelectSearchComponent
  ],
  templateUrl: './cluster-hot-threads.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-hot-threads.scss'
})
export class ClusterHotThreadsComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  aiChat = inject(AiChatService);
  readonly threadsOptions = THREADS_OPTIONS;
  readonly all = ALL;
  readonly matching = MATCHING;

  uuid = signal('');
  threads = signal<number>(loadSetting('drawer.hotThreads', 3));

  // Nodes to pick from, highest CPU first
  nodes = signal<NodeSummary[]>([]);
  nodesError = signal('');
  // Selected node ids, or [ALL]
  selected = signal<string[]>([]);
  // Search box of the node list (name or IP)
  nodeSearch = signal('');
  shownNodes = computed(() => this.nodes().filter(n => matchesSearch(this.nodeSearch(), n.name, n.ip)));

  result = signal<{ nodes: NodeHotThreads[]; at: Date } | null>(null);
  loading = signal(false);
  error = signal('');

  busyCount = computed(() => this.result()?.nodes.filter(n => n.busy).length ?? 0);

  constructor() {
    effect(() => saveSetting('drawer.hotThreads', this.threads()));

    // Per cluster: node list once, default selection = the node with the highest CPU, captured right away
    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      takeUntilDestroyed()
    ).subscribe(uuid => {
      this.uuid.set(uuid);
      this.nodes.set([]);
      this.selected.set([]);
      this.result.set(null);
      this.error.set('');
      this.nodesError.set('');
      this.backend.getNodesSummary(uuid).pipe(
        catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
      ).subscribe(res => {
        if (uuid !== this.uuid()) return;
        if (!res.success || !res.data) {
          this.nodesError.set(res.error || 'Failed to load nodes');
          return;
        }
        const nodes = [...(res.data.nodes as NodeSummary[])]
          .sort((a, b) => (b.cpu_percent ?? -1) - (a.cpu_percent ?? -1) || a.name.localeCompare(b.name));
        this.nodes.set(nodes);
        if (nodes.length) {
          this.selected.set([nodes[0].id]);
          this.capture();
        }
      });
    });
  }

  // "All nodes" and single nodes exclude each other. The select only knows the nodes shown (search), so selected
  // nodes hidden by the search are kept; "Select all matching" adds the shown nodes.
  select(ids: string[]): void {
    const prev = this.selected();
    const shown = new Set(this.shownNodes().map(n => n.id));
    const hidden = prev.filter(id => id !== ALL && !shown.has(id));
    if (ids.includes(MATCHING)) {
      const kept = prev.includes(ALL) ? [] : prev;
      this.selected.set([...new Set([...kept, ...shown])]);
    } else if (ids.includes(ALL) && !prev.includes(ALL)) {
      this.selected.set([ALL]);
    } else {
      this.selected.set([...hidden, ...ids.filter(id => id !== ALL)]);
    }
  }

  selectBusiest(): void {
    if (this.nodes().length) this.selected.set([this.nodes()[0].id]);
  }

  selectionLabel(): string {
    const sel = this.selected();
    if (sel.includes(ALL)) return `All nodes (${this.nodes().length})`;
    const names = this.nodes().filter(n => sel.includes(n.id)).map(n => n.name);
    return names.length > 2 ? `${names.slice(0, 2).join(', ')} +${names.length - 2}` : names.join(', ');
  }

  capture(): void {
    const sel = this.selected();
    const uuid = this.uuid();
    if (!sel.length || this.loading()) return;
    this.loading.set(true);
    this.error.set('');
    this.backend.getHotThreadsNodes(uuid, sel.includes(ALL) ? [] : sel, this.threads()).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      this.loading.set(false);
      if (uuid !== this.uuid()) return;
      if (res.success && res.data) this.result.set({ nodes: res.data.nodes, at: new Date(res.data.collected_at * 1000) });
      else this.error.set(res.error || 'Failed to capture hot threads');
    });
  }

  askAi(n: NodeHotThreads): void {
    const node = this.nodes().find(x => x.id === n.id);
    const info = node ? `Node ${n.name}: roles ${node.roles?.join(', ') || '-'}, CPU ${this.pct(node.cpu_percent)}` : `Node ${n.name}`;
    this.aiChat.open({
      title: `Hot threads: ${n.name}`,
      question: 'What are these threads doing? Is anything here a problem, and what should I check?',
      context: `${info}\n\n` + contextBlock('Elasticsearch hot threads (busiest threads, sampled over 500 ms)', n.text),
    });
  }

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }
}
