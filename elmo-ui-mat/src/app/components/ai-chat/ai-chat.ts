import { ChangeDetectionStrategy, Component, ElementRef, HostListener, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, ChatMessage } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { AI_DATA_SOURCES, AiDataSource } from '../../shared/ai-sources';
import { loadSetting, saveSetting } from '../../shared/poller';
import { renderMarkdown } from '../../shared/markdown';

// Data added with "Add data", sent with the next question
interface Attachment {
  id: string;
  label: string;
  context: string;
}

interface Turn {
  role: 'user' | 'assistant';
  text: string;        // shown (the user's question / the answer so far)
  context?: string;    // user turn: the data sent with the question (first turn: the page's, plus added data)
  attached?: Attachment[];  // user turn: the added data (back into the box when the question fails)
  thinking?: string;   // the model's reasoning (shown collapsed, not sent back)
  error?: string;
  tokenLimit?: boolean;  // the error: the model accepts neither max tokens field (offer to remove Max tokens)
  html?: string;       // rendered answer
}

interface StreamParts {
  text: string;
  thinking: string;
  error?: string;
  tokenLimit?: boolean;
}

// The answer stream so far (JSON lines from POST /api/llm/chat: {text} / {thinking} / {error, token_limit?}); an
// unfinished last line is left for the next update
function parseStream(raw: string): StreamParts {
  const out: StreamParts = { text: '', thinking: '' };
  const lines = raw.split('\n');
  if (!raw.endsWith('\n')) lines.pop();
  for (const line of lines) {
    if (!line) continue;
    try {
      const part = JSON.parse(line);
      if (typeof part.text === 'string') out.text += part.text;
      else if (typeof part.thinking === 'string') out.thinking += part.thinking;
      else if (typeof part.error === 'string') {
        out.error = part.error;
        out.tokenLimit = part.token_limit === true;
      }
    } catch { /* not a complete line */ }
  }
  return out;
}

// "Ask AI" chat in a side panel: preset question (editable) + the data, then follow-up questions.
// The whole conversation is sent with each question; nothing is stored, closing the panel ends the chat.
@Component({
  selector: 'app-ai-chat',
  standalone: true,
  imports: [CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule, MatMenuModule,
    MatProgressSpinnerModule, MatSelectModule, MatTooltipModule],
  templateUrl: './ai-chat.html',
  styleUrl: './ai-chat.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class AiChatComponent {
  private backend = inject(BackendService);
  chat = inject(AiChatService);
  private scroller = viewChild<ElementRef<HTMLElement>>('scroller');

  endpointId = signal<string>(loadSetting('ai.endpoint', ''));
  draft = signal('');
  turns = signal<Turn[]>([]);
  streaming = signal(false);
  showContext = signal(false);
  // turns whose thinking is expanded
  openThinking = signal<Set<number>>(new Set());
  removingLimit = signal(false);
  private sub: Subscription | null = null;

  // "Add data": other pages' data of the same cluster, sent with the next question
  readonly dataSources = AI_DATA_SOURCES;
  attachments = signal<Attachment[]>([]);
  attaching = signal<string | null>(null);
  attachError = signal('');
  private attachSub: Subscription | null = null;

  constructor() {
    effect(() => { if (this.endpointId()) saveSetting('ai.endpoint', this.endpointId()); });
    // A new request: new chat with the preset question
    effect(() => {
      const req = this.chat.request();
      untracked(() => {
        this.stop();
        this.turns.set([]);
        this.showContext.set(false);
        this.openThinking.set(new Set());
        this.draft.set(req?.question ?? '');
        this.attachSub?.unsubscribe();
        this.attachments.set([]);
        this.attaching.set(null);
        this.attachError.set('');
      });
    });
    // Remembered endpoint gone (or none chosen yet): the first available one
    effect(() => {
      const list = this.chat.endpoints();
      untracked(() => {
        if (list.length && !list.some(e => e.id === this.endpointId())) this.endpointId.set(list[0].id);
      });
    });
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.chat.request()) this.close();
  }

  close(): void {
    this.stop();
    this.attachSub?.unsubscribe();
    this.chat.close();
  }

  // Ctrl/Cmd + Enter sends
  onKey(e: KeyboardEvent): void {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      this.send();
    }
  }

  send(): void {
    const req = this.chat.request();
    const question = this.draft().trim();
    if (!req || !question || this.streaming() || !this.endpointId()) return;
    // a question that got no answer (error) is replaced by this one
    const kept = this.lastFailed() ? this.turns().slice(0, -2) : this.turns();
    const first = kept.length === 0;
    const attached = this.attachments();
    const context = [first ? req.context : '', ...attached.map(a => a.context)].filter(Boolean).join('\n\n');
    const turns: Turn[] = [...kept, { role: 'user', text: question, context: context || undefined, attached }];
    this.attachments.set([]);
    this.attachError.set('');
    const messages: ChatMessage[] = turns
      .filter(t => !t.error)
      .map(t => ({ role: t.role, content: t.context ? `${t.text}\n\n${t.context}` : t.text }));
    const answer: Turn = { role: 'assistant', text: '', html: '' };
    this.turns.set([...turns, answer]);
    this.draft.set('');
    this.streaming.set(true);
    this.scrollDown();

    this.sub = this.backend.chatStream(this.endpointId(), messages).subscribe({
      next: text => this.updateAnswer(text),
      error: err => {
        this.streaming.set(false);
        this.patchLast({ error: err?.status === 404 ? 'This endpoint is not available (any more)' : 'Failed to connect to backend' });
        this.restoreFailed();
      },
      complete: () => {
        this.streaming.set(false);
        this.sub = null;
        this.restoreFailed();
      }
    });
  }

  // The last answer failed without any text
  private lastFailed(): boolean {
    const last = this.turns().at(-1);
    return !!last && last.role === 'assistant' && !!last.error && !last.text;
  }

  // No answer: the question (and its added data) goes back into the box, so Send asks it again (or an edited version)
  private restoreFailed(): void {
    if (!this.lastFailed()) return;
    const asked = this.turns().at(-2);
    if (!this.draft().trim()) this.draft.set(asked?.text ?? '');
    if (!this.attachments().length) this.attachments.set(asked?.attached ?? []);
  }

  isAdmin(): boolean {
    return this.backend.isAdmin();
  }

  // The model accepts neither max tokens field: remove the endpoint's Max tokens (admins) and ask the question again
  removeMaxTokens(): void {
    this.removingLimit.set(true);
    this.backend.clearLlmMaxTokens(this.endpointId()).subscribe({
      next: res => {
        this.removingLimit.set(false);
        if (res.success) this.send();
        else this.patchLast({ error: res.error || 'Failed to remove Max tokens', tokenLimit: false });
      },
      error: () => {
        this.removingLimit.set(false);
        this.patchLast({ error: 'Failed to connect to backend', tokenLimit: false });
      }
    });
  }

  isAttached(id: string): boolean {
    return this.attachments().some(a => a.id === id);
  }

  // Load a page's data of the chat's cluster and add it to the next question
  attach(source: AiDataSource): void {
    const uuid = this.chat.clusterUuid();
    if (!uuid || this.attaching() || this.isAttached(source.id)) return;
    this.attaching.set(source.id);
    this.attachError.set('');
    this.attachSub = source.build(this.backend, uuid).subscribe({
      next: r => {
        this.attaching.set(null);
        this.attachments.update(list => [...list, { id: source.id, label: source.label.split(':')[0], context: r.context }]);
      },
      error: err => {
        this.attaching.set(null);
        this.attachError.set(`${source.label.split(':')[0]}: ${err?.message || 'failed to load'}`);
      }
    });
  }

  detach(id: string): void {
    this.attachments.update(list => list.filter(a => a.id !== id));
  }

  stop(): void {
    this.sub?.unsubscribe();
    this.sub = null;
    this.streaming.set(false);
  }

  copy(t: Turn): void {
    navigator.clipboard?.writeText(t.text).catch(() => {});
  }

  toggleThinking(i: number): void {
    this.openThinking.update(set => {
      const next = new Set(set);
      next.has(i) ? next.delete(i) : next.add(i);
      return next;
    });
  }

  private updateAnswer(raw: string): void {
    const { text, thinking, error, tokenLimit } = parseStream(raw);
    const last = this.turns().at(-1);
    // re-render only when the answer grew (thinking is shown as plain text)
    const html = last && last.text === text ? last.html : renderMarkdown(text);
    // follow the answer only while the user is at the end (scrolled up to read: stay there)
    const follow = this.atBottom();
    this.patchLast({ text, html, thinking: thinking || undefined, error, tokenLimit });
    if (follow) this.scrollDown();
  }

  private atBottom(): boolean {
    const el = this.scroller()?.nativeElement;
    return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  }

  private patchLast(patch: Partial<Turn>): void {
    this.turns.update(list => list.map((t, i) => i === list.length - 1 ? { ...t, ...patch } : t));
  }

  private scrollDown(): void {
    setTimeout(() => {
      const el = this.scroller()?.nativeElement;
      if (el) el.scrollTop = el.scrollHeight;
    });
  }
}
