import { Component, input, inject, computed } from '@angular/core';
import { RouterModule } from '@angular/router';
import { TooltipModule } from 'primeng/tooltip';
import { ClusterService } from '../../services/cluster.service';

@Component({
  selector: 'app-sidebar',
  standalone: true,
  imports: [TooltipModule, RouterModule],
  templateUrl: './sidebar.html',
  styleUrl: './sidebar.scss',
})
export class SidebarComponent {
  private clusterService = inject(ClusterService);

  // Input signal for collapsed state
  collapsed = input<boolean>(false);

  // Helper to check if a cluster is active
  hasActiveCluster = computed(() => !!this.clusterService.activeCluster());

  // Helper to get link for active cluster
  getLink(subpath: string): string[] {
    const uuid = this.clusterService.activeCluster()?.cluster_uuid;
    return uuid ? ['/clusters', uuid, subpath] : [];
  }
}
