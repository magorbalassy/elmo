import { Injectable, signal, computed, inject, effect } from '@angular/core';
import { Router, NavigationEnd } from '@angular/router';
import { BackendService } from './backend.service';
import { filter } from 'rxjs';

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
  private router = inject(Router);

  // State Signals
  private clustersState = signal<Cluster[]>([]);
  public activeClusterUuid = signal<string | null>(null);

  clusters = this.clustersState.asReadonly();
  
  activeCluster = computed(() => 
    this.clustersState().find(c => c.cluster_uuid === this.activeClusterUuid()) || null
  );

  constructor() {
    effect(() => {
      if (this.backend.isLoggedIn()) {
        this.loadClusters();
      } else {
        this.clustersState.set([]);
      }
    });

    // Listen to route changes to sync active cluster from URL (e.g. on refresh)
    this.router.events.pipe(
      filter(event => event instanceof NavigationEnd)
    ).subscribe((event: any) => {
      const match = event.urlAfterRedirects.match(/\/clusters\/([^\/]+)/);
      if (match && match[1] && match[1] !== 'add') {
         this.activeClusterUuid.set(match[1]);
      }
    });
  }

  loadClusters(): void {
    this.backend.getClusters().subscribe({
      next: (response) => {
        if (response.success && response.data?.clusters) {
          const clusters = response.data.clusters;
          this.clustersState.set(clusters);

          // Auto-select if only one cluster exists and none is selected
          if (clusters.length === 1 && !this.activeClusterUuid()) {
            this.activeClusterUuid.set(clusters[0].cluster_uuid);
          }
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
