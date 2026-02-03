import { Component, model, computed, inject } from '@angular/core';
import { Router, RouterModule } from '@angular/router';
import { ToolbarModule } from 'primeng/toolbar';
import { ButtonModule } from 'primeng/button';
import { MenuModule } from 'primeng/menu';
import { TooltipModule } from 'primeng/tooltip';
import { MenuItem } from 'primeng/api';
import { BackendService } from '../../services/backend.service';
import { ClusterService } from '../../services/cluster.service';

@Component({
  selector: 'app-toolbar',
  standalone: true,
  imports: [ToolbarModule, ButtonModule, MenuModule, TooltipModule, RouterModule],
  templateUrl: './toolbar.html',
  styleUrl: './toolbar.scss',
})
export class ToolbarComponent {
  private backend = inject(BackendService);
  private clusterService = inject(ClusterService);
  private router = inject(Router);

  title = 'Elmo';
  sidebarCollapsed = model<boolean>(false);
  isLoggedIn = computed(() => this.backend.isLoggedIn());

  // Dynamic label for the button
  activeClusterName = computed(() => this.clusterService.activeCluster()?.name || 'Select Cluster');

  // Dynamic menu items
  clusterMenuItems = computed<MenuItem[]>(() => {
    const items: MenuItem[] = this.clusterService.clusters().map((c) => ({
      label: c.name,
      icon: 'pi pi-server',
      command: () => this.clusterService.setActiveCluster(c.cluster_uuid),
    }));

    items.push(
      { separator: true },
      {
        label: 'Add Cluster',
        icon: 'pi pi-plus',
        command: () => this.router.navigate(['/clusters'], { queryParams: { action: 'add' } }),
      },
    );

    return items;
  });

  toggleSidebar(): void {
    this.sidebarCollapsed.update((v) => !v);
  }

  logout(): void {
    this.backend.logout();
  }
}
