import { Component, computed, inject, input, output, ChangeDetectionStrategy } from '@angular/core';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, ICellRendererParams, RowClickedEvent, ValueFormatterParams } from 'ag-grid-community';
import { ThemeService } from '../../services/theme';
import {
  DISK_THRESHOLDS, HEAP_THRESHOLDS, NodeSummary, formatRate, formatUptime, groupInfo, levelColor
} from '../../shared/nodes';
import { formatBytes } from '../../shared/poller';
import { escapeHtml as escape, gridTheme } from '../../shared/grid';

// RAM is usually high on ES nodes (page cache), so only the bar, no warning colors
const NO_THRESHOLDS = { warn: 101, danger: 101 };

// Percentage with a small bar (heap / RAM / disk)
function barRenderer(thresholds: { warn: number; danger: number }, text?: (n: NodeSummary) => string) {
  return (p: ICellRendererParams<NodeSummary>) => {
    const value = p.value as number | null | undefined;
    if (value === null || value === undefined || !p.data) return '-';
    const extra = text ? `<span class="cell-sub">${escape(text(p.data))}</span>` : '';
    return `<div class="cell-bar"><div class="bar"><div class="fill" style="width:${Math.min(value, 100)}%;background:${levelColor(value, thresholds)}"></div></div>`
      + `<span class="cell-value">${Math.round(value)}%</span>${extra}</div>`;
  };
}

const rate = (p: ValueFormatterParams<NodeSummary>) => formatRate(p.value);
const rateColumn = (field: keyof NodeSummary, headerName: string, headerTooltip: string, warnAboveZero = false): ColDef<NodeSummary> => ({
  field, headerName, headerTooltip, type: 'numericColumn', width: 100, valueFormatter: rate,
  cellClassRules: warnAboveZero ? { 'cell-warn': p => (p.value ?? 0) > 0 } : undefined,
});

@Component({
  selector: 'app-node-table',
  standalone: true,
  imports: [AgGridAngular],
  template: `
    <ag-grid-angular
      class="grid"
      [theme]="theme()"
      [rowData]="nodes()"
      [columnDefs]="columns()"
      [defaultColDef]="defaultColDef"
      [getRowId]="getRowId"
      [tooltipShowDelay]="300"
      [suppressCellFocus]="true"
      [enableCellTextSelection]="true"
      [rowClass]="'clickable'"
      (rowClicked)="onRowClicked($event)" />
  `,
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './node-table.scss'
})
export class NodeTableComponent {
  private themeService = inject(ThemeService);
  nodes = input.required<NodeSummary[]>();
  // Row clicked: open the node drawer
  nodeClicked = output<NodeSummary>();

  theme = computed(() => gridTheme(this.themeService.isDark()));

  // Most common version: nodes on another version are highlighted (rolling upgrade, forgotten node)
  private mainVersion = computed(() => {
    const counts = new Map<string, number>();
    for (const n of this.nodes()) {
      if (n.version) counts.set(n.version, (counts.get(n.version) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  });

  readonly defaultColDef: ColDef<NodeSummary> = { sortable: true, resizable: true, suppressMovable: false };
  readonly getRowId = (p: GetRowIdParams<NodeSummary>) => p.data.id;

  columns = computed<ColDef<NodeSummary>[]>(() => {
    const mainVersion = this.mainVersion();
    return [
      {
        field: 'name', headerName: 'Name', pinned: 'left', width: 200, sort: 'asc',
        comparator: (a: string, b: string) => (a ?? '').localeCompare(b ?? '', undefined, { numeric: true }),
        cellRenderer: (p: ICellRendererParams<NodeSummary>) =>
          `${p.data?.master ? '<span class="master" title="Elected master">★</span>' : ''}${escape(p.value)}`,
        tooltipField: 'name',
      },
      {
        headerName: '', colId: 'flags', width: 56, pinned: 'left', headerTooltip: 'Problems: heap, disk watermark, rejections, breaker trips',
        valueGetter: p => p.data?.flags?.length ?? 0,
        cellRenderer: (p: ICellRendererParams<NodeSummary>) => {
          const flags = p.data?.flags ?? [];
          if (!flags.length) return '';
          const danger = flags.some(f => f.level === 'danger');
          return `<span class="flags ${danger ? 'danger' : 'warn'}">⚠${flags.length > 1 ? ' ' + flags.length : ''}</span>`;
        },
        tooltipValueGetter: p => (p.data?.flags ?? []).map(f => f.text).join('\n'),
      },
      {
        field: 'group', headerName: 'Tier', width: 110,
        comparator: (a: string, b: string) => this.groupOrder(a) - this.groupOrder(b),
        cellRenderer: (p: ICellRendererParams<NodeSummary>) => {
          const g = groupInfo(p.value);
          return `<span class="tier" style="background:${g.color};border-color:${g.border}">${escape(g.label)}</span>`;
        },
      },
      {
        field: 'role_letters', headerName: 'Roles', width: 90, cellClass: 'mono',
        tooltipValueGetter: p => p.data?.roles.join(', ') || 'coordinating only',
      },
      { field: 'ip', headerName: 'IP', width: 125, cellClass: 'mono' },
      {
        field: 'version', headerName: 'Version', width: 90,
        cellClassRules: { 'cell-warn': p => !!p.value && !!mainVersion && p.value !== mainVersion },
        tooltipValueGetter: p => p.value && mainVersion && p.value !== mainVersion ? `Differs from most nodes (${mainVersion})` : '',
      },
      {
        field: 'cpu_percent', headerName: 'CPU', type: 'numericColumn', width: 95, headerTooltip: 'CPU usage (cores)',
        valueFormatter: p => p.value === null || p.value === undefined ? '-' : `${p.value}%${p.data?.cpu_cores ? ` (${p.data.cpu_cores})` : ''}`,
      },
      {
        headerName: 'Load', colId: 'load', type: 'numericColumn', width: 80, headerTooltip: 'Load average 1m (tooltip: 1m / 5m / 15m)',
        valueGetter: p => p.data?.load?.[0] ?? null,
        tooltipValueGetter: p => p.data?.load ? p.data.load.map(v => v ?? '-').join(' / ') : '',
      },
      {
        field: 'heap_percent', headerName: 'Heap', width: 150,
        cellRenderer: barRenderer(HEAP_THRESHOLDS),
        tooltipValueGetter: p => `${formatBytes(p.data?.heap_used)} / ${formatBytes(p.data?.heap_max)}`,
      },
      {
        field: 'mem_percent', headerName: 'RAM', width: 150,
        cellRenderer: barRenderer(NO_THRESHOLDS),
        headerTooltip: 'Container memory (usage / limit) when the node has a memory limit, otherwise host RAM',
        tooltipValueGetter: p => `${formatBytes(p.data?.mem_used)} / ${formatBytes(p.data?.mem_total)} (${p.data?.mem_source === 'container' ? 'container limit' : 'host'})`,
      },
      {
        field: 'disk_percent', headerName: 'Disk', width: 230,
        cellRenderer: barRenderer(DISK_THRESHOLDS, n => `${formatBytes(n.disk_used)} / ${formatBytes(n.disk_total)}`),
        tooltipValueGetter: p => `${formatBytes(p.data?.disk_free)} free`,
      },
      {
        field: 'uptime_ms', headerName: 'Uptime', type: 'numericColumn', width: 90,
        valueFormatter: p => formatUptime(p.value),
      },
      rateColumn('index_rate', 'Index/s', 'Documents indexed per second (primaries + replicas)'),
      rateColumn('search_rate', 'Search/s', 'Search queries per second (per shard)'),
      {
        field: 'write_queue', headerName: 'Write queue', type: 'numericColumn', width: 100,
        headerTooltip: 'Write thread pool queue (now)',
        cellClassRules: { 'cell-warn': p => (p.value ?? 0) > 0 },
      },
      rateColumn('write_rejected_rate', 'Write rej/s', 'Write thread pool rejections per second', true),
      {
        field: 'pressure_percent', headerName: 'Pressure', type: 'numericColumn', width: 95,
        headerTooltip: 'Indexing pressure: memory in use / limit (now)',
        valueFormatter: p => p.value === null || p.value === undefined ? '-' : `${p.value}%`,
        cellClassRules: { 'cell-warn': p => (p.value ?? 0) > 50 },
      },
      rateColumn('pressure_rejected_rate', 'Pressure rej/s', 'Indexing pressure rejections per second', true),
      {
        field: 'gc_old_rate', headerName: 'Old GC/min', type: 'numericColumn', width: 100,
        headerTooltip: 'Old generation collections per minute',
        valueGetter: p => p.data?.gc_old_rate === null || p.data?.gc_old_rate === undefined ? null : p.data.gc_old_rate * 60,
        valueFormatter: rate,
        cellClassRules: { 'cell-warn': p => (p.value ?? 0) > 0 },
      },
      rateColumn('gc_old_time_rate', 'Old GC ms/s', 'Milliseconds spent in old generation GC per second'),
    ];
  });

  onRowClicked(e: RowClickedEvent<NodeSummary>): void {
    if (e.data) this.nodeClicked.emit(e.data);
  }

  private groupOrder(id: string): number {
    return ['hot', 'warm', 'cold', 'frozen', 'content', 'master', 'ml', 'coordinating'].indexOf(id);
  }
}
