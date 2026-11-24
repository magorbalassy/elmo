import { Injectable, signal } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

export interface DrawerNode {
  uuid: string;   // cluster
  id: string;     // node id
  name: string;
}

// Node drawer (side panel with the details of one node), opened from the nodes / performance / pressure pages
@Injectable({ providedIn: 'root' })
export class NodeDrawerService {
  readonly node = signal<DrawerNode | null>(null);

  // The drawer belongs to the page it was opened on: it closes when another page opens (query param changes keep it)
  constructor(router: Router) {
    let path = router.url.split('?')[0];
    router.events.pipe(filter((e): e is NavigationEnd => e instanceof NavigationEnd)).subscribe(e => {
      const next = e.urlAfterRedirects.split('?')[0];
      if (next !== path) this.close();
      path = next;
    });
  }

  open(uuid: string, id: string, name: string): void {
    this.node.set({ uuid, id, name });
  }

  close(): void {
    this.node.set(null);
  }
}
