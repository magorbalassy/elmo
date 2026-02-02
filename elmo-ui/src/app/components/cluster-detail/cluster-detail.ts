import { Component, OnInit, signal, computed, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CardModule } from 'primeng/card';
import { TooltipModule } from 'primeng/tooltip';
import { ProgressSpinnerModule } from 'primeng/progressspinner';
import { BackendService } from '../../services/backend.service';
import { Subscription, timer, switchMap, retry } from 'rxjs';

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule, 
    ButtonModule, 
    CardModule, 
    TooltipModule,
    ProgressSpinnerModule
  ],
  templateUrl: './cluster-detail.html',
  styleUrl: './cluster-detail.scss'
})
export class ClusterDetailComponent implements OnInit, OnDestroy {
  clusterUuid = signal<string>('');
  clusterName = signal<string>(''); 
  loading = signal<boolean>(true);
  osStats = signal<any>(null);
  
  private poller!: Subscription;

  // Transform the object response into an array of nodes
  nodes = computed(() => {
    const stats = this.osStats();
    if (!stats || !stats.nodes) return [];
    
    return Object.keys(stats.nodes).map(key => ({
      id: key,
      ...stats.nodes[key]
    })).sort((a: any, b: any) => a.name.localeCompare(b.name));
  });

  constructor(
    private route: ActivatedRoute,
    private router: Router,
    private backend: BackendService
  ) {}

  ngOnInit(): void {
    const uuid = this.route.snapshot.paramMap.get('uuid');
    if (!uuid) {
      this.back();
      return;
    }
    this.clusterUuid.set(uuid);
    this.startPolling(uuid);
  }

  ngOnDestroy(): void {
    if (this.poller) {
      this.poller.unsubscribe();
    }
  }

  startPolling(uuid: string): void {
    // Poll every 5 seconds
    this.poller = timer(0, 5000).pipe(
      switchMap(() => this.backend.getNodesStats(uuid, 'os')),
      retry(3) 
    ).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
            this.osStats.set(response.data);
            // Get cluster name from the stats response
            if (!this.clusterName() && response.data.cluster_name) {
                this.clusterName.set(response.data.cluster_name);
            }
        }
      },
      error: (err) => console.error('Polling error', err)
    });
  }

  back(): void {
    this.router.navigate(['/clusters']);
  }

  formatBytes(bytes: number): string {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  }
}
