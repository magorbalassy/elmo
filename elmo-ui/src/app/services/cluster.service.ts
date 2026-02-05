import { Injectable, signal, computed, inject } from '@angular/core';
import { BackendService } from './backend.service';

export interface Cluster {
  cluster_uuid: string;
  name: string;
  url: string;
  status: string;
  health?: string;
  version?: string;
  cluster_name?: string;
}

@Injectable({
  providedIn: 'root'
})
export class ClusterService {
  private backend = inject(BackendService);

  // State Signals
  private clustersState = signal<Cluster[]>([]);
  public activeClusterUuid = signal<string | null>(null);

  // Computed / Public Signals
  clusters = this.clustersState.asReadonly();
  
  activeCluster = computed(() => 
    this.clustersState().find(c => c.cluster_uuid === this.activeClusterUuid()) || null
  );

  constructor() {
    this.loadClusters();
  }

  loadClusters(): void {
    this.backend.getClusters().subscribe({
      next: (response) => {
        if (response.success && response.data?.clusters) {
          this.clustersState.set(response.data.clusters);
        }
      },
      error: (err) => console.error('Failed to load clusters for global service', err)
    });
  }

  setActiveCluster(uuid: string | null): void {
    this.activeClusterUuid.set(uuid);
  }

  clearActiveCluster(): void {
    this.activeClusterUuid.set(null);
  }
}
