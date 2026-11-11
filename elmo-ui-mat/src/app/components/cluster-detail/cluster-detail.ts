import { Component, computed, effect, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { NodeTileComponent } from '../node-tile/node-tile';
import { NodeTableComponent } from '../node-table/node-table';
import { PollingPanelComponent } from '../polling-panel/polling-panel';
import { ClusterPolling, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { ClusterTotals, NODE_GROUPS, NodeGroup, NodeSummary, flagColor, formatRate } from '../../shared/nodes';

interface NodesSummary {
  cluster_name: string;
  health: any;
  nodes: NodeSummary[];
  totals: ClusterTotals;
  poll_interval: number;
  collected_at: number;
  flags: { swap_on: string[]; compressed_oops_off: string[]; compressed_oops_unknown: string[] };
}

type ViewMode = 'tiered' | 'all' | 'table';

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatCardModule,
    MatChipsModule,
    MatIconModule,
    MatButtonModule,
    MatButtonToggleModule,
    MatFormFieldModule,
    MatInputModule,
    MatExpansionModule,
    MatTooltipModule,
    MatProgressBarModule,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    RefreshControlComponent,
    PollingPanelComponent,
    NodeTileComponent,
    NodeTableComponent
  ],
  templateUrl: './cluster-detail.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-detail.scss'
})
export class ClusterDetailComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private drawer = inject(NodeDrawerService);
  // Reading of the node stats collected in the background
  polling = new ClusterPolling();
  uuid = signal('');
  readonly isAdmin = this.backend.isAdmin;
  // Background polling of the whole cluster (null = not loaded yet), the per data type panel
  pollingAll = signal<boolean | null>(null);
  pollingOpen = signal(false);

  // Per-browser settings
  viewMode = signal<ViewMode>(loadSetting('nodes.view', 'tiered'));

  // Filters
  search = signal('');
  groupFilter = signal<NodeGroup[]>([]);

  data = signal<NodesSummary | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  health = computed(() => this.data()?.health ?? null);
  nodes = computed(() => this.data()?.nodes ?? []);
  totals = computed(() => this.data()?.totals ?? null);

  readonly bytes = formatBytes;
  readonly rate = formatRate;

  // Tier / role groups present in the cluster, with node counts (filter chips)
  groups = computed(() => NODE_GROUPS
    .map(g => ({ ...g, count: this.nodes().filter(n => n.group === g.id).length }))
    .filter(g => g.count > 0));

  filteredNodes = computed(() => {
    const q = this.search().trim().toLowerCase();
    const groups = this.groupFilter();
    return this.nodes().filter(n =>
      (!groups.length || groups.includes(n.group)) &&
      (!q || n.name.toLowerCase().includes(q) || (n.ip ?? '').includes(q))
    );
  });

  // Tiered view: one section per tier / role group
  sections = computed(() => this.groups()
    .map(g => ({ ...g, nodes: this.filteredNodes().filter(n => n.group === g.id) }))
    .filter(s => s.nodes.length > 0));

  swapFlag = computed(() => {
    const names = this.data()?.flags.swap_on ?? [];
    return {
      color: flagColor(names.length, this.nodes().length),
      tooltip: names.length ? `Swap enabled on: ${this.nameList(names)}` : 'Swap disabled on all nodes'
    };
  });

  oopsFlag = computed(() => {
    const flags = this.data()?.flags;
    const off = flags?.compressed_oops_off ?? [];
    const unknown = flags?.compressed_oops_unknown ?? [];
    if (unknown.length && unknown.length >= this.nodes().length) {
      return { color: 'grey', tooltip: 'Compressed oops: unknown (JVM info not available)' };
    }
    return {
      color: flagColor(off.length, this.nodes().length),
      tooltip: off.length ? `Compressed oops OFF on: ${this.nameList(off)}` : 'Compressed oops on all nodes'
    };
  });

  constructor() {
    effect(() => saveSetting('nodes.view', this.viewMode()));

    // Per cluster: poll; a request still running skips the next tick (slow cluster), a new cluster cancels it
    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.groupFilter.set([]);
        this.pollingAll.set(null);
        this.backend.getPolling(uuid).subscribe({
          next: res => { if (res.success && uuid === this.uuid()) this.pollingAll.set(res.data.all); },
          error: () => {}
        });
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getNodesSummary(uuid, manual).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        this.polling.sync(res.data);
        this.data.set(res.data);
        this.lastUpdated.set(new Date(res.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load nodes');
      }
    });
  }

  setPollingAll(on: boolean): void {
    const uuid = this.uuid();
    this.backend.setPolling(uuid, { all: on }).subscribe({
      next: res => {
        if (uuid !== this.uuid()) return;
        if (res.success) {
          this.pollingAll.set(res.data.all);
        } else {
          this.pollingAll.set(!on);
        }
      },
      error: () => { if (uuid === this.uuid()) this.pollingAll.set(!on); }
    });
  }

  openNode(node: NodeSummary): void {
    this.drawer.open(this.uuid(), node.id, node.name);
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }

  toggleGroup(id: NodeGroup): void {
    this.groupFilter.update(list => list.includes(id) ? list.filter(g => g !== id) : [...list, id]);
  }

  private nameList(names: string[]): string {
    return names.length > 10 ? `${names.slice(0, 10).join(', ')} and ${names.length - 10} more` : names.join(', ');
  }

  getHealthColor(status: string): string {
    switch (status) {
      case 'green': return '#4caf50';
      case 'yellow': return '#ff9800';
      case 'red': return '#f44336';
      default: return '#9e9e9e';
    }
  }

  flagCssColor(color: string): string {
    return this.getHealthColor(color);
  }

  getActivePercent(): number {
    const h = this.health();
    if (!h) return 0;
    const total = h.active_shards + h.unassigned_shards + h.relocating_shards + h.initializing_shards;
    return total ? (h.active_shards / total) * 100 : 0;
  }
}
