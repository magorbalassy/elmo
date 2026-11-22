import { ChangeDetectionStrategy, Component, computed, input, model, signal, viewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatMenuModule, MatMenuTrigger } from '@angular/material/menu';
import { MatSelect, MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { HISTORY_RANGES, WINDOW_LENGTHS, resolutionLabel } from '../../shared/history';

const PICK = -1;
const WINDOW = -2;

// Time range of the history charts: a preset up to now (live), or a start time and a length; with 1-minute /
// 5-minute points, average or maximum per point
@Component({
  selector: 'app-history-range',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatButtonToggleModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatMenuModule, MatSelectModule, MatTooltipModule
  ],
  template: `
    <mat-form-field appearance="outline" subscriptSizing="dynamic" class="range-select">
      <mat-label>Time range</mat-label>
      <mat-select [value]="selected()" (valueChange)="choose($event)">
        @for (r of ranges; track r.value) { <mat-option [value]="r.value">{{ r.label }}</mat-option> }
        @if (start() !== null) { <mat-option [value]="WINDOW">{{ windowLabel() }}</mat-option> }
        <mat-option [value]="PICK"><mat-icon>schedule</mat-icon> Start time...</mat-option>
      </mat-select>
    </mat-form-field>
    <span #trigger="matMenuTrigger" [matMenuTriggerFor]="picker" class="menu-anchor"></span>
    <mat-menu #picker="matMenu" class="history-range-menu">
      <div class="picker" (click)="$event.stopPropagation()" (keydown)="$event.stopPropagation()">
        <mat-form-field appearance="outline" subscriptSizing="dynamic">
          <mat-label>Start</mat-label>
          <input matInput type="datetime-local" [ngModel]="draftStart()" (ngModelChange)="draftStart.set($event)" />
        </mat-form-field>
        <div class="lengths">
          <span class="muted">Length</span>
          <mat-button-toggle-group [value]="draftLength()" (change)="draftLength.set($event.value)" hideSingleSelectionIndicator>
            @for (l of lengths; track l.value) { <mat-button-toggle [value]="l.value">{{ l.label }}</mat-button-toggle> }
          </mat-button-toggle-group>
        </div>
        <div class="actions">
          <button mat-button (click)="trigger.closeMenu()">Cancel</button>
          <button mat-flat-button [disabled]="!draftStart()" (click)="apply(); trigger.closeMenu()">Show</button>
        </div>
      </div>
    </mat-menu>
    @if (start() !== null) {
      <button mat-stroked-button (click)="live()" matTooltip="Back to the last {{ liveLabel() }} up to now">
        <mat-icon>play_arrow</mat-icon> Live
      </button>
    }
    @if (resolution()) {
      <mat-button-toggle-group [value]="peak() ? 'max' : 'avg'" (change)="peak.set($event.value === 'max')" hideSingleSelectionIndicator>
        <mat-button-toggle value="avg" matTooltip="Average of each point">Avg</mat-button-toggle>
        <mat-button-toggle value="max" matTooltip="Highest sample of each point (short spikes)">Max</mat-button-toggle>
      </mat-button-toggle-group>
      <span class="muted" matTooltip="Older or longer ranges are shown with averaged points; Max shows the highest sample in each">{{ resolutionText() }}</span>
    }
  `,
  styles: `
    :host { display: inline-flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
    .range-select { width: 210px; }
    .menu-anchor { position: relative; top: 20px; left: -210px; width: 0; height: 0; }
    ::ng-deep .history-range-menu.mat-mdc-menu-panel { max-width: none; }
    .picker { display: flex; flex-direction: column; gap: 0.75rem; padding: 0.75rem 1rem; }
    .lengths { display: flex; flex-direction: column; gap: 0.3rem; }
    .actions { display: flex; justify-content: flex-end; gap: 0.5rem; }
    .muted { font-size: 0.8rem; color: var(--mat-sys-on-surface-variant); }
  `
})
export class HistoryRangeComponent {
  readonly ranges = HISTORY_RANGES;
  readonly lengths = WINDOW_LENGTHS;
  readonly PICK = PICK;
  readonly WINDOW = WINDOW;

  // range in minutes, start of a window (epoch seconds; null = live up to now), maximum per point instead of average
  minutes = model.required<number>();
  start = model<number | null>(null);
  peak = model(false);
  // seconds per point of the loaded history (0 = each sample)
  resolution = input(0);

  private trigger = viewChild.required<MatMenuTrigger>('trigger');
  private select = viewChild.required(MatSelect);
  draftStart = signal('');
  draftLength = signal(180);
  // live range to go back to
  private liveMinutes = 30;

  selected = computed(() => this.start() !== null ? WINDOW : this.minutes());
  resolutionText = computed(() => resolutionLabel(this.resolution()));
  liveLabel = computed(() => HISTORY_RANGES.find(r => r.value === this.liveMinutes)?.label ?? '');
  windowLabel = computed(() => {
    const s = this.start();
    if (s === null) return '';
    const d = new Date(s * 1000);
    const len = WINDOW_LENGTHS.find(l => l.value === this.minutes())?.label ?? `${this.minutes()} min`;
    return `${d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} ${d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}, ${len}`;
  });

  choose(value: number): void {
    if (value === WINDOW) return;
    if (value === PICK) {
      // keep showing the current range until a start time is applied
      this.select().writeValue(this.selected());
      this.openPicker();
      return;
    }
    this.start.set(null);
    this.minutes.set(value);
  }

  live(): void {
    this.start.set(null);
    this.minutes.set(this.liveMinutes);
  }

  apply(): void {
    const t = new Date(this.draftStart()).getTime();
    if (isNaN(t)) return;
    if (this.start() === null) this.liveMinutes = this.minutes();
    this.minutes.set(this.draftLength());
    this.start.set(Math.floor(t / 1000));
  }

  private openPicker(): void {
    const s = this.start();
    const at = s !== null ? new Date(s * 1000) : new Date(Date.now() - 24 * 3600 * 1000);
    if (s === null) at.setMinutes(0, 0, 0);
    const pad = (n: number) => String(n).padStart(2, '0');
    this.draftStart.set(`${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`);
    this.draftLength.set(s !== null ? this.minutes() : 180);
    // the select closes first, then the menu opens
    setTimeout(() => this.trigger().openMenu());
  }
}
