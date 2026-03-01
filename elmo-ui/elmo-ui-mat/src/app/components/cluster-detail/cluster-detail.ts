import { Component, OnInit, signal, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService } from '../../services/backend';

@Component({
  selector: 'app-cluster-detail',
  standalone: true,
  imports: [
    CommonModule,
    MatCardModule,
    MatChipsModule,
    MatIconModule,
    MatProgressBarModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './cluster-detail.html',
  styleUrl: './cluster-detail.scss'
})
export class ClusterDetailComponent implements OnInit {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);

  clusterUuid = '';
  loading = signal(true);
  error = signal('');
  health = signal<any>(null);

  ngOnInit(): void {
    this.clusterUuid = this.route.snapshot.paramMap.get('uuid') || '';
    this.loadHealth();
  }

  loadHealth(): void {
    this.loading.set(true);
    this.error.set('');

    this.backend.getClusterHealth(this.clusterUuid).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success && response.data) {
          this.health.set(response.data);
        } else {
          this.error.set(response.error || 'Failed to load cluster health');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  getHealthColor(status: string): string {
    switch (status) {
      case 'green': return '#4caf50';
      case 'yellow': return '#ff9800';
      case 'red': return '#f44336';
      default: return '#9e9e9e';
    }
  }

  getActivePercent(): number {
    const h = this.health();
    if (!h || !h.number_of_nodes) return 0;
    return (h.active_shards / (h.active_shards + h.unassigned_shards + h.relocating_shards + h.initializing_shards)) * 100;
  }
}