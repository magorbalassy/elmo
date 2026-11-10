import { Component, computed, input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DISK_THRESHOLDS, HEAP_THRESHOLDS, NodeSummary, groupInfo, levelColor } from '../../shared/nodes';
import { formatBytes } from '../../shared/poller';

@Component({
  selector: 'app-node-tile',
  standalone: true,
  imports: [CommonModule, MatIconModule, MatTooltipModule],
  templateUrl: './node-tile.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './node-tile.scss'
})
export class NodeTileComponent {
  node = input.required<NodeSummary>();

  group = computed(() => groupInfo(this.node().group));
  heapColor = computed(() => levelColor(this.node().heap_percent, HEAP_THRESHOLDS));
  diskColor = computed(() => levelColor(this.node().disk_percent, DISK_THRESHOLDS));
  rolesTooltip = computed(() => this.node().roles.join(', ') || 'coordinating only');

  readonly bytes = formatBytes;

  pct(value?: number | null): string {
    return value === null || value === undefined ? '-' : `${Math.round(value)}%`;
  }

  load(): string {
    const l = this.node().load;
    return l ? l.map(v => v ?? '-').join(' / ') : '-';
  }
}
