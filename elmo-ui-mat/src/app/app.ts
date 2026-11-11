import { Component, ChangeDetectionStrategy } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ToolbarComponent } from './components/toolbar/toolbar';
import { SidebarComponent } from './components/sidebar/sidebar';
import { BackendService } from './services/backend';
import { NodeDrawerService } from './services/node-drawer';
import { NodeDrawerComponent } from './components/node-drawer/node-drawer';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, ToolbarComponent, SidebarComponent, NodeDrawerComponent],
  templateUrl: './app.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './app.scss'
})
export class AppComponent {
  constructor(public backend: BackendService, public drawer: NodeDrawerService) {
    // Refresh the stored user (roles, password change flag) from the backend; an expired session goes to login (interceptor)
    if (backend.isLoggedIn()) {
      backend.checkSession().subscribe({ error: () => {} });
    }
  }
}
