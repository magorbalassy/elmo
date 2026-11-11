import { ChangeDetectionStrategy, Component, HostListener, computed, effect, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { formatBytes } from '../../shared/poller';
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
    this.closed.emit();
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
