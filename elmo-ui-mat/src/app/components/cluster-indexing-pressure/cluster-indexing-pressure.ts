import { Component, signal, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, exhaustMap, map, of, switchMap, tap } from 'rxjs';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ClusterPolling } from '../../shared/poller';

interface NodePressureStats {
  name: string;
  ip: string;
  roles: string[];
  memoryCurrent: number;
  memoryLimit: number;
  saturationPercentage: number;
  coordinating: number;
  primary: number;
  replica: number;
  totalRejections: number;
  jvmHeapUsed: number;
  jvmHeapMax: number;
  jvmHeapPercentage: number;
}

@Component({
  selector: 'app-cluster-indexing-pressure',
  standalone: true,
  imports: [
    CommonModule,
    MatCardModule,
    MatProgressBarModule,
    MatProgressSpinnerModule,
    MatChipsModule,
    MatIconModule,
    MatTooltipModule,
    RefreshControlComponent
  ],
  templateUrl: './cluster-indexing-pressure.html',
  styleUrl: './cluster-indexing-pressure.scss'
})
export class ClusterIndexingPressureComponent {
  private route = inject(ActivatedRoute);
  private backend = inject(BackendService);

  polling = new ClusterPolling(this.backend, 'pressure', 10);
  uuid = signal('');
  loading = signal(true);
  fetching = signal(false);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  nodes = signal<NodePressureStats[]>([]);

  constructor() {
    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.loading.set(true);
        this.nodes.set([]);
        this.error.set('');
        this.lastUpdated.set(null);
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        exhaustMap(manual => {
          this.fetching.set(true);
          return this.backend.getNodesPressure(uuid, manual).pipe(
            catchError(() => of({ success: false, error: 'Failed to load indexing pressure stats' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(response => {
      this.loading.set(false);
      this.fetching.set(false);
      if (response.success && response.data?.nodes) {
        this.polling.sync(response.data.poll_interval);
        this.processNodes(response.data.nodes);
        this.lastUpdated.set(new Date(response.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(response.error || 'No data available');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  private processNodes(rawNodes: any) {
    const processed: NodePressureStats[] = [];

    Object.values(rawNodes).forEach((node: any) => {
      const pressure = node.indexing_pressure?.memory;
      const jvm = node.jvm?.mem;

      if (!pressure) return;

      const current = pressure.current;
      const total = pressure.total;
      const limit = pressure.limit_in_bytes || 1;
      const saturation = (current.all_in_bytes / limit) * 100;

      const heapUsed = jvm?.heap_used_in_bytes || 0;
      const heapMax = jvm?.heap_max_in_bytes || 1;
      const heapPercent = (heapUsed / heapMax) * 100;

      const rejections = (total.coordinating_rejections || 0) +
                         (total.primary_rejections || 0) +
                         (total.replica_rejections || 0);

      processed.push({
        name: node.name,
        ip: node.ip,
        roles: node.roles || [],
        memoryCurrent: current.all_in_bytes,
        memoryLimit: limit,
        saturationPercentage: saturation,
        coordinating: current.coordinating_in_bytes || 0,
        primary: current.primary_in_bytes || 0,
        replica: current.replica_in_bytes || 0,
        totalRejections: rejections,
        jvmHeapUsed: heapUsed,
        jvmHeapMax: heapMax,
        jvmHeapPercentage: heapPercent
      });
    });

    processed.sort((a, b) => b.saturationPercentage - a.saturationPercentage);
    this.nodes.set(processed);
  }

  getSaturationColor(percentage: number): string {
    if (percentage > 75) return 'warn';
    if (percentage > 50) return 'accent';
    return 'primary';
  }

  formatBytes(bytes: number): string {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  }

  getPressureMax(node: NodePressureStats): number {
    return Math.max(node.coordinating + node.primary + node.replica, 1);
  }
}