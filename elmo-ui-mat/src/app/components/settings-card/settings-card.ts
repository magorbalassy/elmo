import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, of, switchMap, tap } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ClusterPolling } from '../../shared/poller';

// GET /api/clusters/{uuid}/settings (backend/settings_summary.py)
export interface ApiSetting { key: string; persistent: string | null; transient: string | null; default: string | null; }
export interface NodeSetting {
  key: string;
  auto: boolean;
  per_node: boolean;      // different on every node by nature (names, addresses, attributes)
  same: boolean;
  value: string | null;
  values: { value: string | null; count: number; nodes: string[] }[];
}
export interface SettingsData {
  api: ApiSetting[] | null;
  nodes_total: number | null;
  node_settings: NodeSetting[] | null;
  auto_settings: NodeSetting[] | null;
  errors: Record<string, string>;
  collected_at: number;
}

// Values listed per setting that differs between nodes (the rest counted)
const VALUES_SHOWN = 3;

// Health page: cluster settings set through the API and the node settings set in elasticsearch.yml
@Component({
  selector: 'app-settings-card',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatCardModule, MatIconModule, MatSlideToggleModule, MatTooltipModule],
  templateUrl: './settings-card.html',
  styleUrl: './settings-card.scss',
  changeDetection: ChangeDetectionStrategy.OnPush
})
export class SettingsCardComponent {
  private backend = inject(BackendService);

  uuid = input.required<string>();
  loaded = output<SettingsData>();

  polling = new ClusterPolling();
  data = signal<SettingsData | null>(null);
  error = signal('');
  filter = signal('');
  showAuto = signal(false);

  readonly valuesShown = VALUES_SHOWN;

  private matches = (key: string) => key.toLowerCase().includes(this.filter().trim().toLowerCase());
  api = computed(() => (this.data()?.api ?? []).filter(s => this.matches(s.key)));
  nodeRows = computed(() => [...(this.data()?.node_settings ?? []), ...(this.showAuto() ? this.data()?.auto_settings ?? [] : [])]
    .filter(s => this.matches(s.key)));
  // Settings with different values on the nodes (not the ones that differ by nature)
  differing = computed(() => (this.data()?.node_settings ?? []).filter(s => !s.same && !s.per_node).length);

  constructor() {
    toObservable(this.uuid).pipe(
      distinctUntilChanged(),
      tap(() => {
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => this.backend.getSettings(uuid, manual).pipe(
          catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
        ))
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      if (res.success && res.data) {
        this.polling.sync(res.data);
        this.data.set(res.data);
        this.error.set('');
        this.loaded.emit(res.data);
      } else {
        this.error.set(res.error || 'Failed to load the settings');
      }
    });
  }

  nodesTooltip(v: { count: number; nodes: string[] }): string {
    return v.nodes.join(', ') + (v.count > v.nodes.length ? `, ... (${v.count} nodes)` : '');
  }

  moreTooltip(s: NodeSetting): string {
    return s.values.slice(VALUES_SHOWN).map(v => `${v.value ?? 'not set'} (${v.count})`).join('\n');
  }
}
