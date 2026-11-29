import { Component, OnDestroy, OnInit, signal, inject, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatChipsModule } from '@angular/material/chips';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { BackendService } from '../../services/backend';
import { ClusterService } from '../../services/cluster';
import { ClusterAddComponent, ClusterFormData } from '../cluster-add/cluster-add';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog';

export interface Cluster {
  cluster_uuid: string;
  name: string;
  url: string;
  version?: string;
  cluster_name?: string;
  status?: 'loading' | 'connected' | 'error';  // loaded per cluster, after the list
  health?: 'green' | 'yellow' | 'red';
  error?: string;
  summary?: ClusterCardSummary;
}

// Card details: health just fetched, the rest from the backend's cached samples (null when not collected yet)
export interface ClusterCardSummary {
  nodes: number | null;
  shards: number | null;
  unassigned: number | null;
  heap_max_percent: number | null;
  disk_max_percent: number | null;
  index_rate: number | null;
  search_rate: number | null;
  advisor: { critical: number; warning: number } | null;
}

const REFRESH_MS = 30_000;

@Component({
  selector: 'app-clusters',
  standalone: true,
  imports: [
    CommonModule,
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatChipsModule,
    MatProgressSpinnerModule,
    MatTooltipModule,
    MatDialogModule
  ],
  templateUrl: './clusters.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './clusters.scss'
})
export class ClustersComponent implements OnInit, OnDestroy {
  backend = inject(BackendService);
  private clusterService = inject(ClusterService);
  private router = inject(Router);
  private dialog = inject(MatDialog);
  private snackBar = inject(MatSnackBar);

  clusters = signal<Cluster[]>([]);
  loading = signal(true);
  error = signal('');
  private timer?: ReturnType<typeof setInterval>;

  ngOnInit(): void {
    this.loadClusters();
    // Card details refresh in place (no spinner)
    this.timer = setInterval(() => this.clusters().forEach(c => this.loadStatus(c.cluster_uuid)), REFRESH_MS);
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  // Card title is the configured name; the Elasticsearch cluster name only when it differs
  showClusterName(c: Cluster): boolean {
    return !!c.cluster_name && c.cluster_name !== (c.name || c.cluster_name);
  }

  int(value: number | null | undefined): string {
    return value == null ? '-' : value.toLocaleString();
  }

  num(value: number | null | undefined): string {
    if (value == null) return '-';
    if (value >= 100) return Math.round(value).toLocaleString();
    return value >= 10 ? value.toFixed(0) : value.toFixed(1);
  }

  pct(value: number | null | undefined): string {
    return value == null ? '-' : `${Math.round(value)}%`;
  }

  openHealth(cluster: Cluster, event: Event): void {
    event.stopPropagation();
    this.viewCluster(cluster);
  }

  loadClusters(): void {
    this.loading.set(true);
    this.error.set('');

    this.backend.getClusters().subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success && response.data?.clusters) {
          const clusters: Cluster[] = response.data.clusters.map((c: Cluster) => ({ ...c, status: 'loading' }));
          this.clusters.set(clusters);
          clusters.forEach(c => this.loadStatus(c.cluster_uuid));
        } else {
          this.error.set(response.error || 'Failed to load clusters');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  // Status of each cluster is loaded separately, so an unreachable cluster only delays its own card
  loadStatus(uuid: string): void {
    this.backend.getClusterStatus(uuid).subscribe({
      next: (response) => {
        const update: Partial<Cluster> = response.success
          ? { error: undefined, summary: undefined, ...response.data }
          : { status: 'error', error: response.error || 'Failed to load status', summary: undefined };
        this.updateCluster(uuid, update);
      },
      error: () => this.updateCluster(uuid, { status: 'error', error: 'Failed to load status', summary: undefined })
    });
  }

  private updateCluster(uuid: string, update: Partial<Cluster>): void {
    this.clusters.update(list => list.map(c => c.cluster_uuid === uuid ? { ...c, ...update } : c));
  }

  addCluster(): void {
    this.openClusterForm({});
  }

  editCluster(cluster: Cluster, event: Event): void {
    event.stopPropagation();
    this.openClusterForm({ cluster_uuid: cluster.cluster_uuid });
  }

  private openClusterForm(data: ClusterFormData): void {
    const dialogRef = this.dialog.open(ClusterAddComponent, {
      width: '600px',
      maxHeight: '90vh',
      data
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.loadClusters();
        this.clusterService.loadClusters();
      }
    });
  }

  viewCluster(cluster: Cluster): void {
    this.clusterService.setActiveCluster(cluster.cluster_uuid);
    this.router.navigate(['/clusters', cluster.cluster_uuid, 'health']);
  }

  deleteCluster(cluster: Cluster, event: Event): void {
    event.stopPropagation();

    const dialogRef = this.dialog.open(ConfirmDialogComponent, {
      width: '400px',
      data: {
        title: 'Delete Cluster',
        message: `Are you sure you want to delete cluster "${cluster.name}"?`
      }
    });

    dialogRef.afterClosed().subscribe(confirmed => {
      if (confirmed) {
        this.backend.deleteCluster(cluster.cluster_uuid).subscribe({
          next: (response) => {
            if (response.success) {
              // ECK clusters: the read-only API key Elmo created could not be cancelled in Elasticsearch
              if (response.data?.warning) {
                this.snackBar.open(response.data.warning, 'Close', { duration: 15000 });
              }
              this.loadClusters();
              this.clusterService.loadClusters();

              if (this.clusterService.activeCluster()?.cluster_uuid === cluster.cluster_uuid) {
                this.clusterService.clearActiveCluster();
              }
            }
          }
        });
      }
    });
  }

  getHealthColor(health?: string): string {
    switch (health) {
      case 'green': return 'green';
      case 'yellow': return 'orange';
      case 'red': return 'red';
      default: return 'gray';
    }
  }

  getStatusColor(status?: string): string {
    switch (status) {
      case 'connected': return 'green';
      case 'error': return 'red';
      default: return 'gray';
    }
  }
}