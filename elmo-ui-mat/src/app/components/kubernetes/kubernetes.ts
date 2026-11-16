import { Component, OnInit, signal, computed, inject, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { BackendService, K8sCluster, K8sConnection, K8sDiscoveryGroup } from '../../services/backend';
import { ClusterService } from '../../services/cluster';
import { ClusterAddComponent, ClusterFormData } from '../cluster-add/cluster-add';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog';
import { K8sConnectionDialogComponent, K8sConnectionDialogData } from '../k8s-connection-dialog/k8s-connection-dialog';

// Kubernetes connections (admins) and the ECK Elasticsearch resources discovered through them
@Component({
  selector: 'app-kubernetes',
  standalone: true,
  imports: [
    CommonModule,
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    MatTooltipModule,
    MatDialogModule
  ],
  templateUrl: './kubernetes.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './kubernetes.scss'
})
export class KubernetesComponent implements OnInit {
  private backend = inject(BackendService);
  private clusterService = inject(ClusterService);
  private router = inject(Router);
  private dialog = inject(MatDialog);

  connections = signal<K8sConnection[]>([]);
  groups = signal<K8sDiscoveryGroup[]>([]);
  loading = signal(true);
  discovering = signal(false);
  error = signal('');

  // Discovery result per connection id (status column)
  groupById = computed(() => new Map(this.groups().map(g => [g.id, g])));

  readonly kindLabels: Record<string, string> = {
    token: 'Token', kubeconfig: 'Kubeconfig', env: 'Kubeconfig file (env)', in_cluster: 'In-cluster'
  };

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    this.backend.getK8sConnections().subscribe({
      next: (res) => {
        this.loading.set(false);
        if (res.success) {
          this.connections.set(res.data.connections);
          this.discover();
        } else {
          this.error.set(res.error || 'Failed to load connections');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  discover(): void {
    this.discovering.set(true);
    this.backend.getK8sClusters().subscribe({
      next: (res) => {
        this.discovering.set(false);
        this.groups.set(res.success ? res.data.connections : []);
      },
      error: () => this.discovering.set(false)
    });
  }

  addConnection(): void {
    this.openConnectionForm({});
  }

  editConnection(connection: K8sConnection): void {
    this.openConnectionForm({ connection });
  }

  private openConnectionForm(data: K8sConnectionDialogData): void {
    this.dialog.open(K8sConnectionDialogComponent, { width: '640px', maxHeight: '90vh', data })
      .afterClosed().subscribe(saved => { if (saved) this.load(); });
  }

  deleteConnection(connection: K8sConnection): void {
    this.dialog.open(ConfirmDialogComponent, {
      width: '420px',
      data: {
        title: 'Delete Kubernetes connection',
        message: `Delete "${connection.name}"? Clusters added through it stay; their API key is no longer cancelled when they are deleted.`
      }
    }).afterClosed().subscribe(confirmed => {
      if (confirmed) {
        this.backend.deleteK8sConnection(connection.id).subscribe(() => this.load());
      }
    });
  }

  setInCluster(enabled: boolean): void {
    this.backend.setK8sInCluster(enabled).subscribe(() => this.load());
  }

  addCluster(group: K8sDiscoveryGroup, c: K8sCluster): void {
    const data: ClusterFormData = { k8s: { connection: group.id, namespace: c.namespace, name: c.name } };
    this.dialog.open(ClusterAddComponent, { width: '600px', maxHeight: '90vh', data })
      .afterClosed().subscribe(added => {
        if (added) {
          this.discover();
          this.clusterService.loadClusters();
        }
      });
  }

  openCluster(uuid: string): void {
    this.clusterService.setActiveCluster(uuid);
    this.router.navigate(['/clusters', uuid, 'health']);
  }

  healthColor(health?: string): string {
    switch (health) {
      case 'green': return 'green';
      case 'yellow': return 'orange';
      case 'red': return 'red';
      default: return 'gray';
    }
  }
}
