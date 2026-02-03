import { Injectable, signal, inject, computed } from '@angular/core';
import { Router } from '@angular/router';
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
  private router = inject(Router);

  private clustersState = signal<Cluster[]>([]);
  private activeClusterUuid = signal<string | null>(localStorage.getItem('activeClusterUuid'));

  clusters = this.clustersState.asReadonly();
  
  activeCluster = computed(() => 
    this.clustersState().find(c => c.cluster_uuid === this.activeClusterUuid()) || null
  );

  constructor() {
    this.loadClusters();
  }

  loadClusters(): void {
    this.backend.getClusters().subscribe(response => {
      if (response.success && response.data?.clusters) {
        this.clustersState.set(response.data.clusters);
      }
    });
  }

  setActiveCluster(uuid: string): void {
    this.activeClusterUuid.set(uuid);
    localStorage.setItem('activeClusterUuid', uuid);
    this.router.navigate(['/clusters', uuid, 'health']);
  }
}
