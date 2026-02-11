import { Component, OnInit, signal, inject } from '@angular/core'; // Added imports
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { CardModule } from 'primeng/card';
import { ProgressBarModule } from 'primeng/progressbar';
import { TagModule } from 'primeng/tag';
import { TooltipModule } from 'primeng/tooltip';
import { MeterGroupModule } from 'primeng/metergroup';
import { KnobModule } from 'primeng/knob';
import { FormsModule } from '@angular/forms';
import { BackendService } from '../../services/backend.service';

// Shape for our processed metrics
interface NodePressureStats {
  name: string;
  ip: string;
  roles: string[];
  
  // 1. Saturation Score
  memoryCurrent: number;
  memoryLimit: number;
  saturationPercentage: number; // (current / limit) * 100
  
  // 2. Bottleneck Detector (Breakdown in bytes)
  coordinating: number;
  primary: number;
  replica: number;

  // 3. Rejections (Cumulative)
  totalRejections: number;

  // 4. JVM Context (Double Donut)
  jvmHeapUsed: number;
  jvmHeapMax: number;
  jvmHeapPercentage: number;
}

@Component({
  selector: 'app-cluster-indexing-pressure',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    CardModule,
    ProgressBarModule,
    TagModule,
    TooltipModule,
    MeterGroupModule,
    KnobModule
  ],
  templateUrl: './cluster-indexing-pressure.html',
  styleUrl: './cluster-indexing-pressure.scss'
})
export class ClusterIndexingPressureComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private backend = inject(BackendService);

  clusterUuid = signal<string | null>(null);
  loading = signal(true);
  error = signal('');
  
  // The processed data for the UI
  nodes = signal<NodePressureStats[]>([]);

  ngOnInit() {
    this.route.paramMap.subscribe(params => {
      const uuid = params.get('uuid');
      if (uuid) {
        this.clusterUuid.set(uuid);
        this.loadData(uuid);
      }
    });
  }

  loadData(uuid: string) {
    this.loading.set(true);
    this.backend.getClusterIndexingPressure(uuid).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success && response.data?.nodes) {
          this.processNodes(response.data.nodes);
        } else {
          this.error.set(response.error || 'No data available');
        }
      },
      error: (err) => {
        this.loading.set(false);
        this.error.set('Failed to load indexing pressure stats');
        console.error(err);
      }
    });
  }

  private processNodes(rawNodes: any) {
    const processed: NodePressureStats[] = [];

    // The API returns a dictionary: { "nodeId": { ...stats } }
    Object.values(rawNodes).forEach((node: any) => {
      const pressure = node.indexing_pressure?.memory;
      const jvm = node.jvm?.mem; // Grab JVM stats
      
      if (!pressure) return;

      const current = pressure.current;
      const total = pressure.total;
      const limit = pressure.limit_in_bytes || 1; // Prevent div by zero

      // Calculate Saturation
      const saturation = (current.all_in_bytes / limit) * 100;

      // Calculate JVM Percentage
      const heapUsed = jvm?.heap_used_in_bytes || 0;
      const heapMax = jvm?.heap_max_in_bytes || 1;
      const heapPercent = (heapUsed / heapMax) * 100;

      // Calculate Total Rejections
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

        // Map JVM Stats
        jvmHeapUsed: heapUsed,
        jvmHeapMax: heapMax,
        jvmHeapPercentage: heapPercent
      });
    });

    // Sort by Saturation (Healthiest nodes at bottom, busiest at top)
    processed.sort((a, b) => b.saturationPercentage - a.saturationPercentage);

    this.nodes.set(processed);
  }

  // Helper for MeterGroup
  getBottleneckMeters(node: NodePressureStats) {
    // Total is needed to calculate percentages for the meter group
    const total = node.coordinating + node.primary + node.replica || 1; 
    return [
      { label: 'Coordinating', value: node.coordinating, color: '#3b82f6', icon: 'pi pi-share-alt' }, // Blue
      { label: 'Primary', value: node.primary, color: '#f97316', icon: 'pi pi-file-edit' }, // Orange
      { label: 'Replica', value: node.replica, color: '#a855f7', icon: 'pi pi-copy' } // Purple
    ];
  }

  // Helper for saturation knob color
  getSaturationColor(percentage: number): string {
    if (percentage > 75) return '#ef4444';
    if (percentage > 50) return '#f59e0b';
    return '#22c55e';
  }
}
