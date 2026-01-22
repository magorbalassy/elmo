import { Component, model, computed } from '@angular/core';
import { ToolbarModule } from 'primeng/toolbar';
import { ButtonModule } from 'primeng/button';
import { MenuModule } from 'primeng/menu';
import { TooltipModule } from 'primeng/tooltip';
import { MenuItem } from 'primeng/api';
import { BackendService } from '../../services/backend.service';

@Component({
  selector: 'app-toolbar',
  standalone: true,
  imports: [ToolbarModule, ButtonModule, MenuModule, TooltipModule],
  templateUrl: './toolbar.html',
  styleUrl: './toolbar.scss'
})
export class ToolbarComponent {
  title = 'Elmo';
  // Two-way binding signal for sidebar state
  sidebarCollapsed = model<boolean>(false);
  isLoggedIn = computed(() => this.backend.isLoggedIn());

  clusterMenuItems: MenuItem[] = [
    { label: 'Cluster 1', icon: 'pi pi-server' },
    { label: 'Cluster 2', icon: 'pi pi-server' },
    { separator: true },
    { label: 'Add Cluster', icon: 'pi pi-plus' }
  ];

  constructor(private backend: BackendService) {}

  toggleSidebar(): void {
    this.sidebarCollapsed.update(v => !v);
  }

  logout(): void {
    this.backend.logout();
  }
}
