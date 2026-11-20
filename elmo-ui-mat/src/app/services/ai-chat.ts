import { Injectable, computed, inject, signal } from '@angular/core';
import { BackendService, LlmAvailable } from './backend';

// What an "Ask AI" button hands to the chat panel
export interface AiChatRequest {
  title: string;      // panel title, e.g. "Hot threads: node-1"
  question: string;   // preset question (editable before sending)
  context: string;    // the data sent with the first message (shown collapsed)
}

// "Ask AI" chat side panel: the request it was opened with, and the endpoints the user can ask
@Injectable({ providedIn: 'root' })
export class AiChatService {
  private backend = inject(BackendService);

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

  open(request: AiChatRequest): void {
    this.request.set(request);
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
