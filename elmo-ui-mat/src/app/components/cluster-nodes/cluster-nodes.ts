import { Component, computed, effect, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService, StandardResponse } from '../../services/backend';
import { NodeDrawerService } from '../../services/node-drawer';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { NodeTileComponent } from '../node-tile/node-tile';
import { NodeTableComponent } from '../node-table/node-table';
import { ClusterPolling, loadSetting, saveSetting } from '../../shared/poller';
import { NODE_GROUPS, NodeGroup, NodeSummary } from '../../shared/nodes';

type ViewMode = 'tiered' | 'all' | 'table';

@Component({
  selector: 'app-cluster-nodes',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatIconModule,
    MatButtonModule,
    MatButtonToggleModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    MatProgressSpinnerModule,
    RefreshControlComponent,
    NodeTileComponent,
    NodeTableComponent
  ],
  templateUrl: './cluster-nodes.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-nodes.scss'
})
export class ClusterNodesComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private drawer = inject(NodeDrawerService);
  // Reading of the node stats collected in the background
  polling = new ClusterPolling();
  uuid = signal('');

  // Per-browser settings
  viewMode = signal<ViewMode>(loadSetting('nodes.view', 'tiered'));

  // Filters
  search = signal('');
  groupFilter = signal<NodeGroup[]>([]);

  data = signal<{ nodes: NodeSummary[]; collected_at: number } | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  nodes = computed(() => this.data()?.nodes ?? []);

  // Tier / role groups present in the cluster, with node counts (filter chips)
  groups = computed(() => NODE_GROUPS
    .map(g => ({ ...g, count: this.nodes().filter(n => n.group === g.id).length }))
    .filter(g => g.count > 0));

  // Only nodes with problems (heap, disk watermark, rejections, breaker trips)
  onlyFlagged = signal(false);
  flaggedCount = computed(() => this.nodes().filter(n => n.flags?.length).length);

  filteredNodes = computed(() => {
    const q = this.search().trim().toLowerCase();
    const groups = this.groupFilter();
    const flagged = this.onlyFlagged();
    return this.nodes().filter(n =>
      (!groups.length || groups.includes(n.group)) &&
      (!flagged || !!n.flags?.length) &&
      (!q || n.name.toLowerCase().includes(q) || (n.ip ?? '').includes(q))
    );
  });

  // Tiered view: one section per tier / role group
  sections = computed(() => this.groups()
    .map(g => ({ ...g, nodes: this.filteredNodes().filter(n => n.group === g.id) }))
    .filter(s => s.nodes.length > 0));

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

  openNode(node: NodeSummary): void {
    this.drawer.open(this.uuid(), node.id, node.name);
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  toggleGroup(id: NodeGroup): void {
    this.groupFilter.update(list => list.includes(id) ? list.filter(g => g !== id) : [...list, id]);
  }
}
