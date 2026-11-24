import { Component, ChangeDetectionStrategy, effect } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ToolbarComponent } from './components/toolbar/toolbar';
import { SidebarComponent } from './components/sidebar/sidebar';
import { BackendService } from './services/backend';
import { NodeDrawerService } from './services/node-drawer';
import { AiChatService } from './services/ai-chat';
import { NodeDrawerComponent } from './components/node-drawer/node-drawer';
import { AiChatComponent } from './components/ai-chat/ai-chat';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, ToolbarComponent, SidebarComponent, NodeDrawerComponent, AiChatComponent],
  templateUrl: './app.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './app.scss'
})
export class AppComponent {
  constructor(public backend: BackendService, public drawer: NodeDrawerService, public aiChat: AiChatService) {
    // Refresh the stored user (roles, password change flag) from the backend; an expired session goes to login (interceptor)
    if (backend.isLoggedIn()) {
      backend.checkSession().subscribe({ error: () => {} });
    }
    // LLM endpoints of the logged-in user (Ask AI buttons); the chat closes on logout
    effect(() => {
      if (backend.isLoggedIn()) aiChat.ensureLoaded();
      else aiChat.close();
    });
    // Open chat docks on wide screens (--chat-dock in styles.scss)
    effect(() => document.body.classList.toggle('chat-open', backend.isLoggedIn() && !!aiChat.request()));
  }
}
