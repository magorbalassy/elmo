import { Component, ElementRef, inject, input, model, viewChild, ChangeDetectionStrategy } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatIconModule } from '@angular/material/icon';
import { MatSelect } from '@angular/material/select';

// Keys the select's list handles (move / pick / close); everything else stays in the search box
const LIST_KEYS = ['ArrowDown', 'ArrowUp', 'Enter', 'Escape', 'Tab'];

// Search box at the top of a mat-select's list: put it first inside <mat-select> and filter the options by `value`.
// Focused when the list opens (again after picking in a multiple select), cleared when it closes.
@Component({
  selector: 'app-select-search',
  standalone: true,
  imports: [MatIconModule],
  template: `
    <div class="select-search">
      <mat-icon>search</mat-icon>
      <input #box [placeholder]="placeholder()" [value]="value()" (input)="value.set(box.value)" (keydown)="keydown($event)"
             autocomplete="off" />
      @if (value()) {
        <button type="button" class="clear" (click)="clear()" aria-label="Clear"><mat-icon>close</mat-icon></button>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      position: sticky;
      top: 0;
      z-index: 1;
      background: var(--mat-select-panel-background-color, var(--mat-sys-surface-container));
      border-bottom: 1px solid var(--mat-sys-outline-variant);
    }
    .select-search {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      padding: 0 0.5rem 0 1rem;
      height: 44px;
    }
    mat-icon {
      color: var(--mat-sys-on-surface-variant);
      font-size: 20px;
      width: 20px;
      height: 20px;
    }
    input {
      flex: 1;
      min-width: 0;
      border: none;
      outline: none;
      background: transparent;
      color: var(--mat-sys-on-surface);
      font: inherit;
      font-size: 0.875rem;
    }
    .clear {
      display: flex;
      padding: 4px;
      border: none;
      border-radius: 50%;
      background: transparent;
      cursor: pointer;
    }
    .clear:hover {
      background: var(--mat-sys-surface-container-highest);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class SelectSearchComponent {
  readonly value = model('');
  readonly placeholder = input('Search');
  private select = inject(MatSelect);
  private box = viewChild.required<ElementRef<HTMLInputElement>>('box');

  constructor() {
    this.select.openedChange.pipe(takeUntilDestroyed()).subscribe(open => {
      if (open) this.focus();
      else this.value.set('');
    });
    // a multiple select takes the focus back after each pick
    this.select.selectionChange.pipe(takeUntilDestroyed()).subscribe(() => {
      if (this.select.panelOpen) this.focus();
    });
  }

  keydown(event: KeyboardEvent): void {
    if (!LIST_KEYS.includes(event.key)) event.stopPropagation();
  }

  clear(): void {
    this.value.set('');
    this.focus();
  }

  private focus(): void {
    setTimeout(() => this.box().nativeElement.focus());
  }
}

// Case-insensitive "contains" match of any of the texts
export function matchesSearch(search: string, ...texts: (string | null | undefined)[]): boolean {
  const q = search.trim().toLowerCase();
  return !q || texts.some(t => (t ?? '').toLowerCase().includes(q));
}
