import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, HistorySettings, HistorySettingsInfo, HistoryUsage, StandardResponse } from '../../services/backend';
import { formatBytes } from '../../shared/poller';

type HoursField = 'full_hours' | 'minute_hours' | 'five_hours';

// One editable row: a cluster, or the defaults for new clusters ('*'); hours edited as days
interface Row {
  uuid: string;
  name: string;
  saved: HistorySettings;
  compress: boolean;
  days: Record<HoursField, number>;
  usage: { label: string; rows: number; bytes: number }[] | null;
  bytes: number;
  saving: boolean;
  error: string;
}

const FIELDS: { key: HoursField; label: string; help: string }[] = [
  { key: 'full_hours', label: 'Full detail', help: 'Each sample (every poll, 10s by default)' },
  { key: 'minute_hours', label: '1-minute', help: 'Average and maximum per minute, kept this long after the full detail' },
  { key: 'five_hours', label: '5-minute', help: 'Average and maximum per 5 minutes, kept this long after the 1-minute points' },
];
const RESOLUTIONS: { key: '0' | '60' | '300'; label: string }[] = [
  { key: '0', label: 'full' }, { key: '60', label: '1-min' }, { key: '300', label: '5-min' },
];

// Settings > History: per cluster how long the performance / indexing pressure / ingest history is kept on disk
@Component({
  selector: 'app-history-settings',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CommonModule, FormsModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatSlideToggleModule, MatTooltipModule],
  template: `
    <p class="intro">
      The charts of the Performance, Indexing pressure and Ingest pages and the node panel are stored on disk, per cluster:
      every sample (full detail), then 1-minute and 5-minute averages with their maximums. Each is kept for the time set here
      (in days), after the finer one; older data is deleted within a minute. Compression applies to data written from now on.
    </p>
    @if (loading()) {
      <mat-spinner diameter="32"></mat-spinner>
    } @else if (error()) {
      <p class="error"><mat-icon>warning</mat-icon> {{ error() }}</p>
    } @else {
      <table class="history-table">
        <thead>
          <tr>
            <th>Cluster</th>
            <th matTooltip="zlib: about 2-8x smaller, a little CPU per write and read">Compress</th>
            @for (f of fields; track f.key) { <th [matTooltip]="f.help">{{ f.label }} (days)</th> }
            <th matTooltip="How far back the charts go (all three added up)">History</th>
            <th>Stored</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track r.uuid) {
            <tr [class.defaults]="r.uuid === '*'">
              <td class="name">{{ r.name }}</td>
              <td><mat-slide-toggle [(ngModel)]="r.compress" (ngModelChange)="touch()" /></td>
              @for (f of fields; track f.key) {
                <td>
                  <input class="days" type="number" step="0.25" [min]="limitDays(f.key, 0)" [max]="limitDays(f.key, 1)"
                         [(ngModel)]="r.days[f.key]" (ngModelChange)="touch()" />
                </td>
              }
              <td class="muted">{{ total(r) }}</td>
              <td class="muted">
                @if (r.usage) {
                  <span [matTooltip]="usageText(r)">{{ bytes(r.bytes) }}</span>
                } @else { - }
              </td>
              <td>
                <div class="actions">
                  <button mat-stroked-button [disabled]="!changed(r) || r.saving || !!invalid(r)" (click)="save(r)"
                          [matTooltip]="invalid(r) ?? ''">
                    @if (r.saving) { <mat-spinner diameter="16"></mat-spinner> } @else { Save }
                  </button>
                  @if (changed(r)) { <button mat-button (click)="revert(r)">Undo</button> }
                  @if (r.error) { <span class="error small">{{ r.error }}</span> }
                </div>
              </td>
            </tr>
          }
        </tbody>
      </table>
      <p class="muted">History file on disk: {{ bytes(fileBytes()) }} (includes free space that new data reuses)</p>
    }
  `,
  styles: `
    .intro { max-width: 900px; color: var(--mat-sys-on-surface-variant); font-size: 0.875rem; }
    .history-table { border-collapse: collapse; font-size: 0.875rem; }
    th, td { padding: 0.35rem 0.6rem; text-align: left; border-bottom: 1px solid var(--mat-sys-outline-variant); white-space: nowrap; }
    th { font-weight: 500; color: var(--mat-sys-on-surface-variant); }
    tr.defaults td { font-style: italic; background: var(--mat-sys-surface-container-low); }
    .name { font-weight: 500; }
    .days { width: 70px; padding: 0.3rem; border-radius: 4px; border: 1px solid var(--mat-sys-outline-variant);
            background: var(--mat-sys-surface); color: var(--mat-sys-on-surface); font: inherit; }
    .actions { display: flex; align-items: center; gap: 0.4rem; }
    .muted { color: var(--mat-sys-on-surface-variant); font-size: 0.8rem; }
    .error { display: inline-flex; align-items: center; gap: 0.3rem; color: var(--mat-sys-error); }
    .small { font-size: 0.8rem; white-space: normal; }
  `
})
export class HistorySettingsComponent implements OnInit {
  private backend = inject(BackendService);

  readonly fields = FIELDS;
  readonly bytes = formatBytes;
  loading = signal(true);
  error = signal('');
  rows = signal<Row[]>([]);
  fileBytes = signal(0);
  private limits: HistorySettingsInfo['limits'] | null = null;
  // bumped on edits so the OnPush view re-checks the rows
  private version = signal(0);

  ngOnInit(): void {
    this.backend.getHistorySettings().pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      this.loading.set(false);
      if (!res.success || !res.data) {
        this.error.set(res.error || 'Failed to load the history settings');
        return;
      }
      const info = res.data as HistorySettingsInfo;
      this.limits = info.limits;
      this.fileBytes.set(info.file_bytes);
      this.rows.set([
        this.row('*', 'Defaults for new clusters', info.defaults, null),
        ...info.clusters.map(c => this.row(c.cluster_uuid, c.name || c.cluster_uuid, c.settings, c.usage)),
      ]);
    });
  }

  private row(uuid: string, name: string, s: HistorySettings, usage: Partial<Record<string, HistoryUsage>> | null): Row {
    const parts = usage ? RESOLUTIONS.map(r => ({ label: r.label, rows: usage[r.key]?.rows ?? 0, bytes: usage[r.key]?.bytes ?? 0 })) : null;
    return {
      uuid, name, saved: s, compress: s.compress, days: this.toDays(s), usage: parts,
      bytes: parts ? parts.reduce((a, p) => a + p.bytes, 0) : 0, saving: false, error: '',
    };
  }

  private toDays(s: HistorySettings): Record<HoursField, number> {
    return { full_hours: s.full_hours / 24, minute_hours: s.minute_hours / 24, five_hours: s.five_hours / 24 };
  }

  limitDays(key: HoursField, i: 0 | 1): number {
    return (this.limits?.[key][i] ?? 0) / 24;
  }

  private hours(r: Row): Record<HoursField, number> {
    return {
      full_hours: Math.round(r.days.full_hours * 24),
      minute_hours: Math.round(r.days.minute_hours * 24),
      five_hours: Math.round(r.days.five_hours * 24),
    };
  }

  touch(): void {
    this.version.update(v => v + 1);
  }

  changed(r: Row): boolean {
    this.version();
    const h = this.hours(r);
    return r.compress !== r.saved.compress || FIELDS.some(f => h[f.key] !== r.saved[f.key]);
  }

  invalid(r: Row): string | null {
    const h = this.hours(r);
    for (const f of FIELDS) {
      const v = r.days[f.key];
      if (v === null || v === undefined || isNaN(v)) return `${f.label}: enter a number`;
      const [low, high] = this.limits?.[f.key] ?? [0, Infinity];
      if (h[f.key] < low || h[f.key] > high) return `${f.label}: ${low / 24}..${high / 24} days`;
    }
    return null;
  }

  // How far back the coarsest points go
  total(r: Row): string {
    const h = this.hours(r);
    const hours = h.full_hours + h.minute_hours + h.five_hours;
    return hours % 24 ? `${hours} hours` : `${hours / 24} days`;
  }

  usageText(r: Row): string {
    return (r.usage ?? []).map(u => `${u.label}: ${u.rows.toLocaleString()} rows, ${formatBytes(u.bytes)}`).join(' | ');
  }

  revert(r: Row): void {
    r.compress = r.saved.compress;
    r.days = this.toDays(r.saved);
    r.error = '';
    this.touch();
  }

  save(r: Row): void {
    r.saving = true;
    r.error = '';
    this.touch();
    this.backend.setHistorySettings(r.uuid, { compress: r.compress, ...this.hours(r) }).pipe(
      catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
    ).subscribe(res => {
      r.saving = false;
      if (res.success && res.data) {
        r.saved = res.data as HistorySettings;
        r.compress = r.saved.compress;
        r.days = this.toDays(r.saved);
      } else {
        r.error = res.error || 'Failed to save';
      }
      this.touch();
    });
  }
}
