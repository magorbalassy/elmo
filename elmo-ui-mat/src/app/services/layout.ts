import { Injectable, effect, signal } from '@angular/core';
import { loadSetting, saveSetting } from '../shared/poller';

// App layout state shared by the toolbar (hamburger) and the sidebar; remembered in the browser
@Injectable({
  providedIn: 'root'
})
export class LayoutService {
  sidebarCollapsed = signal<boolean>(loadSetting('sidebar.collapsed', false));

  constructor() {
    effect(() => saveSetting('sidebar.collapsed', this.sidebarCollapsed()));
  }

  toggleSidebar(): void {
    this.sidebarCollapsed.update(c => !c);
  }
}
