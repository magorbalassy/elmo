import { Component, OnInit, signal, ViewChild, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CardModule } from 'primeng/card';
import { TagModule } from 'primeng/tag';
import { ProgressSpinnerModule } from 'primeng/progressspinner';
import { TooltipModule } from 'primeng/tooltip';
import { ConfirmDialogModule } from 'primeng/confirmdialog';
import { ConfirmationService } from 'primeng/api';
import { BackendService } from '../../services/backend.service';
import { ClusterService } from '../../services/cluster.service';
import { ClusterAddComponent } from '../cluster-add/cluster-add';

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
    ButtonModule,
    CardModule,
    TagModule,
    ProgressSpinnerModule,
    TooltipModule,
    ClusterAddComponent,
    ConfirmDialogModule
  ],
  providers: [ConfirmationService],
  templateUrl: './clusters.html',
  styleUrl: './clusters.scss'
})
export class ClustersComponent implements OnInit {
  @ViewChild(ClusterAddComponent) clusterAddDialog!: ClusterAddComponent;
  
  private clusterService = inject(ClusterService);
  private confirmationService = inject(ConfirmationService);

  clusters = signal<Cluster[]>([]);
  loading = signal(true);
  error = signal('');

  constructor(
    private backend: BackendService, 
    private router: Router,
    private route: ActivatedRoute
  ) {}

  ngOnInit(): void {
    this.loadClusters();
    
    this.route.queryParams.subscribe(params => {
      if (params['action'] === 'add') {
        this.router.navigate([], { queryParams: {} });
        setTimeout(() => this.clusterAddDialog.open(), 0);
      }
    });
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
    this.clusterAddDialog.open();
  }

  onClusterAdded(): void {
    this.loadClusters();
    this.clusterService.loadClusters();
  }

  viewCluster(cluster: Cluster): void {
    this.clusterService.setActiveCluster(cluster.cluster_uuid);
    this.router.navigate(['/clusters', cluster.cluster_uuid, 'health']);
  }

  deleteCluster(cluster: Cluster, event: Event): void {
    event.stopPropagation();
    
    this.confirmationService.confirm({
        target: event.target as EventTarget,
        message: `Are you sure you want to delete cluster "${cluster.name}"?`,
        header: 'Delete Cluster',
        icon: 'pi pi-info-circle',
        rejectButtonProps: {
            label: 'Cancel',
            severity: 'secondary',
            outlined: true
        },
        acceptButtonProps: {
            label: 'Delete',
            severity: 'danger'
        },
        accept: () => {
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

  getHealthSeverity(health?: string): "success" | "warn" | "danger" | "secondary" {
    switch (health) {
      case 'green': return 'success';
      case 'yellow': return 'warn';
      case 'red': return 'danger';
      default: return 'secondary';
    }
  }

  getStatusSeverity(status: string): "success" | "danger" | "secondary" {
    switch (status) {
      case 'connected': return 'success';
      case 'error': return 'danger';
      default: return 'secondary';
    }
  }
}
