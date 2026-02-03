import { Component, OnInit, signal, computed, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { CardModule } from 'primeng/card';
import { TooltipModule } from 'primeng/tooltip';
import { ProgressSpinnerModule } from 'primeng/progressspinner';
import { TagModule } from 'primeng/tag'; // Add TagModule
import { BackendService } from '../../services/backend.service';
import { Subscription, timer, switchMap, retry, forkJoin } from 'rxjs';

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule, 
    ButtonModule, 
    CardModule, 
    TooltipModule,
    ProgressSpinnerModule,
    TagModule
  ],
  templateUrl: './cluster-detail.html',
  styleUrl: './cluster-detail.scss'
})
export class ClusterDetailComponent implements OnInit, OnDestroy {
  clusterUuid = signal<string>('');
  clusterName = signal<string>(''); 
  loading = signal<boolean>(true);
  osStats = signal<any>(null);
  health = signal<any>(null);
  jvmStatus = signal<{ color: string, tooltip: string } | null>(null);
  swapStatus = signal<{ color: string, tooltip: string } | null>(null);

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
    
    // Fetch JVM info once (static info)
    this.loadJvmInfo(uuid);
  }

  loadJvmInfo(uuid: string): void {
      this.backend.getNodesJvm(uuid).subscribe(res => {
          if (res.success && res.data?.nodes) {
              const nodes = Object.values(res.data.nodes) as any[];
              const total = nodes.length;
              
              // Find nodes NOT using compressed pointers
              const uncompressed = nodes.filter(n => {
                  const val = n.jvm?.using_compressed_ordinary_object_pointers;
                  return val === false || val === 'false';
              });
              
              if (uncompressed.length === 0) {
                  // All Good
                  this.jvmStatus.set({ color: 'green', tooltip: 'Compressed JVM pointers: True' });
              } else if (uncompressed.length === total) {
                  // All Bad
                  this.jvmStatus.set({ color: 'red', tooltip: 'Compressed JVM pointers: False (all nodes)' });
              } else {
                  // Mixed
                  const names = uncompressed.map(n => n.name).join(', ');
                  this.jvmStatus.set({ color: 'yellow', tooltip: `Compressed JVM pointers: False (${names})` });
              }
          }
      });
  }

  ngOnDestroy(): void {
    if (this.poller) {
      this.poller.unsubscribe();
    }
  }

  startPolling(uuid: string): void {
    // Poll every 5 seconds for Stats AND Health
    this.poller = timer(0, 5000).pipe(
      switchMap(() => forkJoin({
        stats: this.backend.getNodesStats(uuid, 'os'),
        health: this.backend.getClusterHealth(uuid)
      })),
      retry(3) 
    ).subscribe({
      next: ({ stats, health }) => {
        this.loading.set(false);
        
        if (stats.success) {
            this.osStats.set(stats.data);
            if (!this.clusterName() && stats.data.cluster_name) {
                this.clusterName.set(stats.data.cluster_name);
            }
            
            // Calculate Aggregate Swap Status
            if (stats.data?.nodes) {
                const nodes = Object.values(stats.data.nodes) as any[];
                const total = nodes.length;
                const withSwap = nodes.filter(n => n.os?.swap?.total_in_bytes > 0);
                
                if (withSwap.length === 0) {
                   // All Good (0 nodes have swap enabled)
                   this.swapStatus.set({ color: 'green', tooltip: 'Swap: Disabled (all nodes)' });
                } else if (withSwap.length === total) {
                   // All Bad
                   this.swapStatus.set({ color: 'red', tooltip: 'Swap: Enabled (all nodes)' });
                } else {
                   // Mixed
                   const names = withSwap.map(n => n.name).join(', ');
                   this.swapStatus.set({ color: 'yellow', tooltip: `Swap: Enabled on ${names}` });
                }
            }
        }
        
        if (health.success) {
            this.health.set(health.data);
            if (!this.clusterName() && health.data.cluster_name) {
                this.clusterName.set(health.data.cluster_name);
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

  toGB(bytes: any): string {
    if (!bytes || isNaN(bytes)) return '0 GB';
    return (Number(bytes) / (1024 * 1024 * 1024)).toFixed(1) + ' GB';
  }
}
