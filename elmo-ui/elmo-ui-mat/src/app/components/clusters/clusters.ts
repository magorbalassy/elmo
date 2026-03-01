import { Component, OnInit, signal, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatChipsModule } from '@angular/material/chips';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { BackendService } from '../../services/backend';
import { ClusterService } from '../../services/cluster';
import { ClusterAddComponent } from '../cluster-add/cluster-add';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog';

export interface Cluster {
  cluster_uuid: string;
  name: string;
  url: string;
  version?: string;
  cluster_name?: string;
  status: string;
  health?: 'green' | 'yellow' | 'red';
  error?: string;
}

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
  styleUrl: './clusters.scss'
})
export class ClustersComponent implements OnInit {
  private backend = inject(BackendService);
  private clusterService = inject(ClusterService);
  private router = inject(Router);
  private dialog = inject(MatDialog);

  clusters = signal<Cluster[]>([]);
  loading = signal(true);
  error = signal('');

  ngOnInit(): void {
    this.loadClusters();
  }

  loadClusters(): void {
    this.loading.set(true);
    this.error.set('');

    this.backend.getClusters().subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success && response.data?.clusters) {
          this.clusters.set(response.data.clusters);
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

  addCluster(): void {
    const dialogRef = this.dialog.open(ClusterAddComponent, {
      width: '450px'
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

  getStatusColor(status: string): string {
    switch (status) {
      case 'connected': return 'green';
      case 'error': return 'red';
      default: return 'gray';
    }
  }
}