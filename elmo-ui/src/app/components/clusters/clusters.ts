import { Component, OnInit, signal, ViewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CardModule } from 'primeng/card';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { ProgressSpinnerModule } from 'primeng/progressspinner';
import { BackendService } from '../../services/backend.service';
import { ClusterAddComponent } from '../cluster-add/cluster-add';

interface Cluster {
  cluster_uuid: string;
  name: string;
  url: string;
  version?: string;
  cluster_name?: string;
  status: string;
  error?: string;
}

@Component({
  selector: 'app-clusters',
  standalone: true,
  imports: [
    CommonModule,
    ButtonModule,
    CardModule,
    TableModule,
    TagModule,
    ProgressSpinnerModule,
    ClusterAddComponent
  ],
  templateUrl: './clusters.html',
  styleUrl: './clusters.scss'
})
export class ClustersComponent implements OnInit {
  @ViewChild(ClusterAddComponent) clusterAddDialog!: ClusterAddComponent;

  clusters = signal<Cluster[]>([]);
  loading = signal(true);
  error = signal('');

  constructor(private backend: BackendService, private router: Router) {}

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
    this.clusterAddDialog.open();
  }

  viewCluster(cluster: Cluster): void {
    this.router.navigate(['/clusters', cluster.cluster_uuid]);
  }

  getStatusSeverity(status: string): "success" | "secondary" | "info" | "warn" | "danger" | "contrast" | undefined {
    switch (status) {
      case 'connected': return 'success';
      case 'error': return 'danger';
      default: return 'secondary';
    }
  }
}
