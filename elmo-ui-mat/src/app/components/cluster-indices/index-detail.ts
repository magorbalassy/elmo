import { ChangeDetectionStrategy, Component, DestroyRef, HostListener, computed, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { formatBytes } from '../../shared/poller';
import { AiChatRequest, AiChatService, contextBlock } from '../../services/ai-chat';
import { table } from '../../shared/ai-context';
import { formatDuration } from '../cluster-tasks/cluster-tasks';
import { UNASSIGNED_REASONS } from '../../shared/shards';
import type { IndexRow } from './cluster-indices';
import type { Shard } from '../cluster-shards/cluster-shards';

// GET /api/clusters/{uuid}/indices/{index}/detail (prepared in backend/index_summary.py index_detail)
interface IndexDetail {
  index: string;
  row?: IndexRow | null;
  data_stream?: { name: string; write_index?: string | null; template?: string | null; ilm_policy?: string | null; generation?: number; hidden: boolean; system: boolean } | null;
  key_settings: Record<string, string>;
  settings: Record<string, unknown>;
  aliases: { name: string; is_write_index?: boolean; is_hidden?: boolean; filter?: unknown; routing?: unknown }[];
  ilm: Record<string, unknown>;
  shards: Shard[];
  fields?: { count: number; limit: number; percent: number | null } | null;
  errors: Record<string, string>;
  collected_at: number;
}

@Component({
  selector: 'app-index-detail',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule],
  templateUrl: './index-detail.html',
  styleUrl: './index-detail.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class IndexDetailComponent {
  private backend = inject(BackendService);
  aiChat = inject(AiChatService);

  uuid = input.required<string>();
  index = input.required<string>();
  closed = output<void>();

  data = signal<IndexDetail | null>(null);
  error = signal('');
  loading = signal(false);
  showAll = signal(false);

  readonly bytes = formatBytes;
  readonly reasonHelp = UNASSIGNED_REASONS;

  allSettings = computed(() => Object.entries(this.data()?.settings ?? {}).sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => ({ key, value: typeof value === 'object' ? JSON.stringify(value) : String(value) })));
  keySettings = computed(() => Object.entries(this.data()?.key_settings ?? {}).map(([key, value]) => ({
    key: key.replace(/^index\./, ''), value: key === 'index.creation_date' ? new Date(Number(value)).toLocaleString() : value,
  })));
  ilmFailed = computed(() => !!this.data()?.ilm['failed_step']);

  constructor() {
    // Open: the toolbar Ask AI button asks about this index
    this.aiChat.register('panel', {
      hint: 'Is anything wrong with this index? (health, shards, ILM, settings, aliases)',
      ready: () => !!this.data(),
      build: () => of(this.aiRequest(this.data()!)),
    }, inject(DestroyRef));

    // Another index clicked: load it
    effect(() => {
      const name = this.index();
      this.uuid();
      this.data.set(null);
      this.showAll.set(false);
      this.load(name);
    });
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    // the AI chat on top closes first
    if (!this.aiChat.request()) this.closed.emit();
  }

  askAi(): void {
    if (this.data()) this.aiChat.open(this.aiRequest(this.data()!));
  }

  // Everything the panel shows: numbers, data stream, ILM, settings, aliases, shards
  private aiRequest(d: IndexDetail): AiChatRequest {
    const r = d.row;
    const ds = d.data_stream;
    const json = (v: unknown) => typeof v === 'object' ? JSON.stringify(v) : String(v);
    const parts = [`Index: ${d.index}`];
    if (r) {
      parts.push(`Health ${r.health ?? '-'}, status ${r.status ?? '-'}, ${r.pri ?? '-'} primaries / ${r.rep ?? '-'} replicas, ` +
        `${r.docs ?? '-'} docs (${r.docs_deleted ?? 0} deleted), size ${formatBytes(r.store)} (${formatBytes(r.pri_store)} primaries), ` +
        `created ${r.created ? new Date(r.created).toISOString() : '-'}`);
    }
    if (d.fields) parts.push(`Mapped fields: ${d.fields.count} of index.mapping.total_fields.limit ${d.fields.limit} (${d.fields.percent ?? '-'}%)`);
    if (ds) parts.push(`Data stream ${ds.name}: write index ${ds.write_index ?? '-'}, template ${ds.template ?? '-'}, ILM policy ${ds.ilm_policy ?? '-'}, generation ${ds.generation ?? '-'}`);
    for (const [part, error] of Object.entries(d.errors)) parts.push(`${part}: not available (${error})`);
    if (!d.errors['ilm']) {
      parts.push('', 'ILM explain:', d.ilm['managed'] === false ? 'not managed by ILM'
        : Object.entries(d.ilm).map(([k, v]) => `${k}: ${json(v).slice(0, 1000)}`).join('\n'));
    }
    if (!d.errors['aliases']) {
      parts.push('', 'Aliases:', d.aliases.length ? d.aliases.map(a => `${a.name}${a.is_write_index ? ' (write index)' : ''}` +
        `${a.is_hidden ? ' hidden' : ''}${a.filter ? ' filter ' + json(a.filter) : ''}${a.routing ? ' routing ' + json(a.routing) : ''}`).join('\n') : 'none');
    }
    if (this.allSettings().length) parts.push('', 'Index settings:', this.allSettings().map(s => `${s.key}: ${s.value}`).join('\n'));
    parts.push('', `Shards (${d.shards.length}):`, d.shards.length ? table(['shard', 'copy', 'state', 'unassigned reason', 'node', 'docs', 'size'],
      d.shards.slice(0, 200).map(s => [s.shard, s.prirep === 'p' ? 'primary' : 'replica', s.state, s.unassigned_reason,
        s.relocating_to ? `${s.node} -> ${s.relocating_to}` : s.node, s.docs, formatBytes(s.store)])) : 'none found');
    return {
      title: `Index: ${d.index}`,
      question: 'Is anything wrong with this index (health, shards, ILM, settings, size)? Explain what you see and what I should do.',
      context: contextBlock('Elasticsearch index details (collected by Elmo)', parts.join('\n')),
    };
  }

  refresh(): void {
    this.load(this.index());
  }

  private load(name: string): void {
    this.loading.set(true);
    this.error.set('');
    this.backend.getIndexDetail(this.uuid(), name).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      if (name !== this.index()) return;  // answer for an index not shown anymore
      this.loading.set(false);
      if (res.success && res.data) {
        this.data.set(res.data);
      } else {
        this.error.set(res.error || 'Failed to load the index');
      }
    });
  }

  ilmValue(key: string): string {
    const v = this.data()?.ilm[key];
    if (v === undefined || v === null) return '-';
    if (key.endsWith('_millis') && typeof v === 'number') return `${new Date(v).toLocaleString()} (${formatDuration(Date.now() - v)} ago)`;
    return typeof v === 'object' ? JSON.stringify(v) : String(v);
  }

  hasIlm(key: string): boolean {
    const v = this.data()?.ilm[key];
    return v !== undefined && v !== null;
  }
}
