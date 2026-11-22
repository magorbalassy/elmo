import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { Observable, catchError, of } from 'rxjs';
import { BackendService, LlmAvailable } from './backend';
import { ClusterService } from './cluster';

// What an "Ask AI" button hands to the chat panel
export interface AiChatRequest {
  title: string;      // panel title, e.g. "Hot threads: node-1"
  question: string;   // preset question (editable before sending)
  context: string;    // the data sent with the first message (shown collapsed)
}

// What the toolbar Ask AI button sends: the open page, or a panel open over it (node drawer, shard explain).
// build() errors with the message to show when the data can't be loaded.
export interface AiSource {
  hint: string;              // toolbar tooltip, e.g. "Why is it slow?"
  ready: () => boolean;      // false: the button is disabled (data not loaded yet)
  build: () => Observable<AiChatRequest>;
}

// "Ask AI" chat side panel: the request it was opened with, and the endpoints the user can ask
@Injectable({ providedIn: 'root' })
export class AiChatService {
  private backend = inject(BackendService);
  private clusters = inject(ClusterService);

  readonly request = signal<AiChatRequest | null>(null);
  readonly endpoints = signal<LlmAvailable[]>([]);
  private loadedFor: string | null = null;

  // Ask AI buttons show only when at least one endpoint is available
  readonly available = computed(() => this.backend.isLoggedIn() && this.endpoints().length > 0);

  constructor() {
    this.ensureLoaded();
  }

  // Endpoints of the current user (again after login as someone else)
  ensureLoaded(): void {
    const user = this.backend.currentUser()?.username ?? null;
    if (!user || this.loadedFor === user) return;
    this.loadedFor = user;
    this.reloadEndpoints();
  }

  reloadEndpoints(): void {
    if (!this.backend.isLoggedIn()) return;
    this.backend.getLlmAvailable().subscribe({
      next: res => this.endpoints.set(res.success ? res.data.endpoints : []),
      error: () => this.endpoints.set([])
    });
  }

  // Cluster the chat was opened on ("Add data" loads from it)
  readonly clusterUuid = signal<string | null>(null);

  open(request: AiChatRequest): void {
    this.clusterUuid.set(this.clusters.activeClusterUuid());
    this.request.set(request);
  }

  // Toolbar button: the latest open panel, else the page (none: disabled)
  private pages = signal<AiSource[]>([]);
  private panels = signal<AiSource[]>([]);
  readonly source = computed(() => this.panels().at(-1) ?? this.pages().at(-1) ?? null);
  readonly sourceLoading = signal(false);
  readonly sourceError = signal('');

  // A page / panel offers its data until the component is destroyed (destroyRef), or until the returned
  // function is called (panel closed)
  register(kind: 'page' | 'panel', source: AiSource, destroyRef?: DestroyRef): () => void {
    const list = kind === 'page' ? this.pages : this.panels;
    list.update(l => [...l, source]);
    this.sourceError.set('');
    const remove = () => {
      list.update(l => l.filter(s => s !== source));
      this.sourceError.set('');
    };
    destroyRef?.onDestroy(remove);
    return remove;
  }

  askSource(): void {
    const source = this.source();
    if (!source || !source.ready() || this.sourceLoading()) return;
    this.sourceLoading.set(true);
    this.sourceError.set('');
    source.build().pipe(
      catchError(err => {
        this.sourceError.set(err?.message || 'Failed to load the data');
        return of(null);
      })
    ).subscribe(req => {
      this.sourceLoading.set(false);
      // the page / panel changed while loading: don't open
      if (req && this.source() === source) this.open(req);
    });
  }

  close(): void {
    this.request.set(null);
  }
}

// Ask AI context: a titled block of data, cut when very long (models have limited context windows)
export const MAX_CONTEXT_CHARS = 60000;

export function contextBlock(title: string, body: string): string {
  const text = body.length > MAX_CONTEXT_CHARS ? body.slice(0, MAX_CONTEXT_CHARS) + '\n... (cut)' : body;
  return `${title}:\n\`\`\`\n${text}\n\`\`\``;
}
