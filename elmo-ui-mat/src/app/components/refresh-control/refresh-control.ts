import { Component, input, model, output, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { REFRESH_OPTIONS } from '../../shared/poller';

// Refresh rate selector + refresh button + last update time
@Component({
  selector: 'app-refresh-control',
  standalone: true,
  imports: [CommonModule, MatSelectModule, MatButtonModule, MatIconModule, MatTooltipModule, MatProgressSpinnerModule],
  template: `
    <div class="refresh-control">
      @if (lastUpdated()) {
        <span class="updated" [class.stale]="stale()" [matTooltip]="stale() ? 'Last update failed, showing older data' : ''">
          {{ stale() ? 'Outdated:' : 'Updated' }} {{ lastUpdated() | date:'HH:mm:ss' }}
        </span>
      }
      <mat-select class="rate" [value]="refresh()" (valueChange)="refresh.set($event)"
                  matTooltip="Polling interval of this cluster, shared with all users. Manual: pauses only this tab.">
        @for (o of options; track o.value) {
          <mat-option [value]="o.value">{{ o.label }}</mat-option>
        }
      </mat-select>
      <button mat-icon-button (click)="refreshNow.emit()" [disabled]="loading()" matTooltip="Refresh now">
        @if (loading()) {
          <mat-spinner diameter="18"></mat-spinner>
        } @else {
          <mat-icon>refresh</mat-icon>
        }
      </button>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.Eager,
  styles: `
    .refresh-control { display: flex; align-items: center; gap: 0.5rem; }
    .rate { width: 6rem; }
    .updated { font-size: 0.8rem; color: var(--mat-sys-on-surface-variant); }
    .updated.stale { color: var(--mat-sys-error); }
  `
})
export class RefreshControlComponent {
  readonly options = REFRESH_OPTIONS;
  refresh = model.required<number>();
  lastUpdated = input<Date | null>(null);
  stale = input(false);
  loading = input(false);
  refreshNow = output<void>();
}
