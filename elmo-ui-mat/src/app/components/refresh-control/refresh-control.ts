import { Component, input, output, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';

// Last update time + background polling state + refresh button (polling is set in the cluster page's panel)
@Component({
  selector: 'app-refresh-control',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatTooltipModule, MatProgressSpinnerModule],
  template: `
    <div class="refresh-control">
      @if (!polled()) {
        <span class="off" matTooltip="Background polling of this data is off (cluster page, Polling). Refresh loads it once.">
          <mat-icon>pause_circle</mat-icon> Polling off
        </span>
      }
      @if (lastUpdated()) {
        <span class="updated" [class.stale]="stale()"
              [matTooltip]="stale() ? 'Last update failed, showing older data' : polled() && interval() ? 'Polled every ' + interval() + 's in the background' : ''">
          {{ stale() ? 'Outdated:' : 'Updated' }} {{ lastUpdated() | date:'HH:mm:ss' }}
        </span>
      }
      <button mat-icon-button (click)="refreshNow.emit()" [disabled]="loading()" matTooltip="Refresh now (fetch from the cluster)">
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
    .updated { font-size: 0.8rem; color: var(--mat-sys-on-surface-variant); }
    .updated.stale { color: var(--mat-sys-error); }
    .off { display: inline-flex; align-items: center; gap: 0.25rem; font-size: 0.8rem; color: var(--mat-sys-on-surface-variant); }
    .off mat-icon { font-size: 18px; width: 18px; height: 18px; }
  `
})
export class RefreshControlComponent {
  polled = input(true);
  interval = input(0);
  lastUpdated = input<Date | null>(null);
  stale = input(false);
  loading = input(false);
  refreshNow = output<void>();
}
