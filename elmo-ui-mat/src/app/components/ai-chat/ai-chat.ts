import { ChangeDetectionStrategy, Component, ElementRef, HostListener, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Subscription } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, ChatMessage } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { loadSetting, saveSetting } from '../../shared/poller';
import { renderMarkdown } from '../../shared/markdown';

interface Turn {
  role: 'user' | 'assistant';
  text: string;        // shown (the user's question / the answer so far)
  context?: string;    // first user turn: the data sent with the question
  thinking?: string;   // the model's reasoning (shown collapsed, not sent back)
  error?: string;
  html?: string;       // rendered answer
}

// The answer stream so far (JSON lines from POST /api/llm/chat: {text} / {thinking} / {error}); an unfinished
// last line is left for the next update
function parseStream(raw: string): { text: string; thinking: string; error?: string } {
  const out: { text: string; thinking: string; error?: string } = { text: '', thinking: '' };
  const lines = raw.split('\n');
  if (!raw.endsWith('\n')) lines.pop();
  for (const line of lines) {
    if (!line) continue;
    try {
      const part = JSON.parse(line);
      if (typeof part.text === 'string') out.text += part.text;
      else if (typeof part.thinking === 'string') out.thinking += part.thinking;
      else if (typeof part.error === 'string') out.error = part.error;
    } catch { /* not a complete line */ }
  }
  return out;
}

// "Ask AI" chat in a side panel: preset question (editable) + the data, then follow-up questions.
// The whole conversation is sent with each question; nothing is stored, closing the panel ends the chat.
@Component({
  selector: 'app-ai-chat',
  standalone: true,
  imports: [CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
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
  private sub: Subscription | null = null;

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
    const turns: Turn[] = [...kept, { role: 'user', text: question, context: first ? req.context : undefined }];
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

  // No answer: the question goes back into the box, so Send asks it again (or an edited version)
  private restoreFailed(): void {
    if (this.lastFailed() && !this.draft().trim()) this.draft.set(this.turns().at(-2)?.text ?? '');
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
    const { text, thinking, error } = parseStream(raw);
    const last = this.turns().at(-1);
    // re-render only when the answer grew (thinking is shown as plain text)
    const html = last && last.text === text ? last.html : renderMarkdown(text);
    this.patchLast({ text, html, thinking: thinking || undefined, error });
    this.scrollDown();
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
