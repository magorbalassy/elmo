import { Component, ChangeDetectionStrategy } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ToolbarComponent } from './components/toolbar/toolbar';
import { SidebarComponent } from './components/sidebar/sidebar';
import { BackendService } from './services/backend';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, ToolbarComponent, SidebarComponent],
  templateUrl: './app.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './app.scss'
})
export class AppComponent {
  constructor(public backend: BackendService) {
    // Refresh the stored user (roles, password change flag) from the backend; an expired session goes to login (interceptor)
    if (backend.isLoggedIn()) {
      backend.checkSession().subscribe({ error: () => {} });
    }
  }
}
