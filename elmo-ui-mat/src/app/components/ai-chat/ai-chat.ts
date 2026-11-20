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

// Must match LLM_ERROR_MARK in backend/elmo.py
const ERROR_MARK = '\n[[elmo-error]]';

interface Turn {
  role: 'user' | 'assistant';
  text: string;        // shown (the user's question / the answer so far)
  context?: string;    // first user turn: the data sent with the question
  error?: string;
  html?: string;       // rendered answer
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
    const first = this.turns().length === 0;
    const turns: Turn[] = [...this.turns(), { role: 'user', text: question, context: first ? req.context : undefined }];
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
      },
      complete: () => {
        this.streaming.set(false);
        this.sub = null;
      }
    });
  }

  stop(): void {
    this.sub?.unsubscribe();
    this.sub = null;
    this.streaming.set(false);
  }

  copy(t: Turn): void {
    navigator.clipboard?.writeText(t.text).catch(() => {});
  }

  private updateAnswer(raw: string): void {
    const i = raw.indexOf(ERROR_MARK);
    const text = i >= 0 ? raw.slice(0, i) : raw;
    this.patchLast({ text, html: renderMarkdown(text), error: i >= 0 ? raw.slice(i + ERROR_MARK.length) : undefined });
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
