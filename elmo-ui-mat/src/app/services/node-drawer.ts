import { Injectable, signal } from '@angular/core';

export interface DrawerNode {
  uuid: string;   // cluster
  id: string;     // node id
  name: string;
}

// Node drawer (side panel with the details of one node), opened from the nodes / performance / pressure pages
@Injectable({ providedIn: 'root' })
export class NodeDrawerService {
  readonly node = signal<DrawerNode | null>(null);

  open(uuid: string, id: string, name: string): void {
    this.node.set({ uuid, id, name });
  }

  close(): void {
    this.node.set(null);
  }
}
