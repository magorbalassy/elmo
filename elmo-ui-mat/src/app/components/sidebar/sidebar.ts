import { Component, inject, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router, RouterModule } from '@angular/router';
import { MatListModule } from '@angular/material/list';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ClusterService } from '../../services/cluster';
import { BackendService } from '../../services/backend';
import { LayoutService } from '../../services/layout';

interface NavItem {
  label: string;
  icon: string;
  route: string;
}

@Component({
  selector: 'app-sidebar',
  standalone: true,
  imports: [
    CommonModule,
    RouterModule,
    MatListModule,
    MatIconModule,
    MatTooltipModule
  ],
  templateUrl: './sidebar.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './sidebar.scss'
})
export class SidebarComponent {
  clusterService = inject(ClusterService);
  backend = inject(BackendService);
  layout = inject(LayoutService);
  private router = inject(Router);

  private readonly clustersItem: NavItem = { label: 'Clusters', icon: 'dns', route: '/clusters' };
  private readonly kubernetesItem: NavItem = { label: 'Kubernetes', icon: 'cloud', route: '/kubernetes' };
  private readonly aiItem: NavItem = { label: 'AI', icon: 'smart_toy', route: '/ai' };

  // Kubernetes connections / ECK discovery and LLM endpoints: admins only
  get topNav(): NavItem[] {
    return this.backend.isAdmin() ? [this.clustersItem, this.kubernetesItem, this.aiItem] : [this.clustersItem];
  }

  clusterNav: NavItem[] = [
    { label: 'Health', icon: 'monitor_heart', route: 'health' },
    { label: 'Nodes', icon: 'dns', route: 'nodes' },
    { label: 'Performance', icon: 'insights', route: 'performance' },
    { label: 'Indexing Pressure', icon: 'speed', route: 'indexing-pressure' },
    { label: 'Ingest', icon: 'input', route: 'ingest' },
    { label: 'Indices', icon: 'inventory_2', route: 'indices' },
    { label: 'Shards', icon: 'grid_view', route: 'shards' },
    { label: 'Snapshots', icon: 'backup', route: 'snapshots' },
    { label: 'Tasks', icon: 'pending_actions', route: 'tasks' },
    { label: 'Hot threads', icon: 'local_fire_department', route: 'hot-threads' },
    { label: 'Pending tasks', icon: 'hourglass_top', route: 'pending-tasks' }
  ];

  navigate(item: NavItem): void {
    this.router.navigate([item.route]);
  }

  navigateCluster(item: NavItem): void {
    const uuid = this.clusterService.activeClusterUuid();
    if (uuid) {
      this.router.navigate(['/clusters', uuid, item.route]);
    }
  }
}