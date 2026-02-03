import { Component, OnInit, signal, computed, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router } from '@angular/router';
import { FormsModule } from '@angular/forms'; // Added
import { ButtonModule } from 'primeng/button';
import { CardModule } from 'primeng/card';
import { TooltipModule } from 'primeng/tooltip';
import { ProgressSpinnerModule } from 'primeng/progressspinner';
import { TagModule } from 'primeng/tag';
import { SelectModule } from 'primeng/select'; // Added
import { BackendService } from '../../services/backend.service';
import { Subscription, timer, switchMap, retry, forkJoin } from 'rxjs';

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule, // Added
    ButtonModule, 
    CardModule, 
    TooltipModule,
    ProgressSpinnerModule,
    TagModule,
    SelectModule // Added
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

  // New State for UI controls
  refreshRate = signal<number>(5);
  viewMode = signal<'tiered' | 'list'>('tiered');
  
  refreshOptions = [
    { label: '5s', value: 5 },
    { label: '10s', value: 10 },
    { label: '30s', value: 30 },
    { label: '60s', value: 60 }
  ];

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

  // Handle Dropdown Change
  onRefreshRateChange(): void {
    if (this.clusterUuid()) {
      this.startPolling(this.clusterUuid());
    }
  }

  toggleViewMode(): void {
    this.viewMode.update(m => m === 'tiered' ? 'list' : 'tiered');
  }

  startPolling(uuid: string): void {
    if (this.poller) {
      this.poller.unsubscribe();
    }

    // Poll every X seconds for Stats AND Health
    this.poller = timer(0, this.refreshRate() * 1000).pipe(
      switchMap(() => forkJoin({
        // Fetch OS, FS, and JVM stats for node tiles
        stats: this.backend.getNodesStats(uuid, 'os,fs,jvm'),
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
                   this.swapStatus.set({ color: 'green', tooltip: 'Swap: Disabled (all nodes)' });
                } else if (withSwap.length === total) {
                   this.swapStatus.set({ color: 'red', tooltip: 'Swap: Enabled (all nodes)' });
                } else {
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

  toGB(bytes: any): string {
    if (!bytes || isNaN(bytes)) return '0 GB';
    return (Number(bytes) / (1024 * 1024 * 1024)).toFixed(1) + ' GB';
  }
}
