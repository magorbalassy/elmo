import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, map, of, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { ColDef, GetRowIdParams, RowClickedEvent } from 'ag-grid-community';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, StandardResponse } from '../../services/backend';
import { ThemeService } from '../../services/theme';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { ChartSeries, LineChartComponent } from '../line-chart/line-chart';
import { ClusterPolling, PollingState, formatBytes, loadSetting, saveSetting } from '../../shared/poller';
import { formatRate } from '../../shared/nodes';
import { gridTheme } from '../../shared/grid';
import { PipelineDetailComponent } from './pipeline-detail';

// One pipeline summed over the nodes (backend/ingest_stats.py summarize_ingest); rates are null on the first sample
export interface Pipeline {
  name: string;
  count: number;
  failed: number;
  time_ms: number;
  current: number;
  bytes_in: number;
  bytes_out: number;
  nodes: number;
  docs_rate: number | null;
  latency_ms: number | null;
  failed_rate: number | null;
  bytes_in_rate: number | null;
  bytes_out_rate: number | null;
  lifetime_latency_ms: number | null;
}

interface IngestData extends PollingState {
  pipelines: Pipeline[];
  total: Omit<Pipeline, 'name'>;
  node_count: number;
  history: { timestamps: number[]; nodes: Record<string, string>; series: Record<string, Record<string, (number | null)[]>> } | null;
  collected_at: number;
}

const HISTORY_SECONDS = 2 * 3600;
const CHARTS = [
  { key: 'docs_rate', label: 'Docs per second', unit: 'docs/s', help: 'Documents processed by the pipeline per second (all nodes)' },
  { key: 'latency_ms', label: 'Time per doc', unit: 'ms', help: 'Average time per document in the pipeline' },
  { key: 'failed_rate', label: 'Failures per second', unit: '/s', help: 'Documents failing in the pipeline per second' },
];
const METRIC_KEYS = CHARTS.map(c => c.key).join(',');

// Ingest pipelines: totals, history charts of the busiest pipelines, table of all pipelines; click for processors
@Component({
  selector: 'app-cluster-ingest',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    CommonModule, FormsModule, AgGridAngular, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressSpinnerModule, MatSelectModule, MatSlideToggleModule, MatTooltipModule, RefreshControlComponent,
    LineChartComponent, PipelineDetailComponent
  ],
  templateUrl: './cluster-ingest.html',
  styleUrl: './cluster-ingest.scss'
})
export class ClusterIngestComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private themeService = inject(ThemeService);

  polling = new ClusterPolling();
  uuid = signal('');

  readonly ranges = [{ label: '15 min', value: 15 }, { label: '30 min', value: 30 }, { label: '1 hour', value: 60 }, { label: '2 hours', value: 120 }];
  readonly topOptions = [{ label: 'Top 5', value: 5 }, { label: 'Top 10', value: 10 }, { label: 'Top 20', value: 20 }, { label: 'All used', value: 0 }];
  readonly rate = formatRate;
  readonly bytes = formatBytes;

  // Per-browser settings
  range = signal<number>(loadSetting('ingest.range', 30));
  top = signal<number>(loadSetting('ingest.top', 10));
  usedOnly = signal<boolean>(loadSetting('ingest.usedOnly', true));
  search = signal('');

  latest = signal<IngestData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);
  detail = signal<string | null>(null);

  private timestamps = signal<number[]>([]);
  private values = signal<Record<string, Record<string, (number | null)[]>>>({});

  theme = computed(() => gridTheme(this.themeService.isDark()));
  usedCount = computed(() => (this.latest()?.pipelines ?? []).filter(p => p.count || p.current).length);

  rows = computed<Pipeline[]>(() => {
    const q = this.search().trim().toLowerCase();
    return (this.latest()?.pipelines ?? []).filter(p =>
      (!this.usedOnly() || p.count || p.current) && (!q || p.name.toLowerCase().includes(q)));
  });

  // Pipelines with the highest values in the shown time range, per chart
  charts = computed(() => {
    const all = this.timestamps();
    const from = all.length ? all[all.length - 1] - this.range() * 60 : 0;
    const start = all.findIndex(t => t >= from);
    const ts = start < 0 ? [] : all.slice(start);
    return CHARTS.map(def => {
      const ranked = Object.entries(this.values()[def.key] ?? {})
        .map(([name, data]) => {
          const shown = data.slice(start < 0 ? all.length : start);
          return { name, data: shown, peak: Math.max(-1, ...shown.filter((v): v is number => v !== null)) };
        })
        .filter(p => p.peak > 0)
        .sort((a, b) => b.peak - a.peak);
      const series: ChartSeries[] = (this.top() ? ranked.slice(0, this.top()) : ranked).map(p => ({ name: p.name, data: p.data }));
      return { def, ts, series, format: (v: number) => formatRate(v) };
    });
  });

  columns = computed<ColDef<Pipeline>[]>(() => {
    const num = (field: keyof Pipeline, headerName: string, headerTooltip: string, fmt: (v: number | null) => string, extra: Partial<ColDef<Pipeline>> = {}): ColDef<Pipeline> => ({
      field, headerName, headerTooltip, type: 'numericColumn', width: 120, valueFormatter: p => fmt(p.value ?? null), ...extra,
    });
    const count = (v: number | null) => v === null ? '-' : v.toLocaleString();
    const ms = (v: number | null) => v === null ? '-' : String(Math.round(v * 100) / 100);
    const perSec = (v: number | null) => v === null ? '-' : `${formatBytes(v)}/s`;
    const warn = { cellClassRules: { 'cell-warn': (p: { value: number | null }) => (p.value ?? 0) > 0 } };
    return [
      { field: 'name', headerName: 'Pipeline', pinned: 'left', width: 300, cellClass: 'mono', tooltipField: 'name' },
      num('docs_rate', 'Docs/s', 'Documents per second (all nodes, since the previous sample)', formatRate, { sort: 'desc' }),
      num('latency_ms', 'ms/doc', 'Average time per document since the previous sample', ms),
      num('failed_rate', 'Failures/s', 'Failed documents per second', formatRate, warn),
      num('current', 'In flight', 'Documents in the pipeline now', count),
      num('count', 'Docs', 'Documents processed since the nodes started', count, { width: 130 }),
      num('failed', 'Failed', 'Failed documents since the nodes started', count, warn),
      num('lifetime_latency_ms', 'ms/doc (all)', 'Average time per document since the nodes started', ms),
      num('bytes_in_rate', 'In', 'Bytes per second of the documents entering the pipeline (when it is the first pipeline)', perSec),
      num('bytes_out_rate', 'Out', 'Bytes per second of the documents leaving the pipeline (when it is the first pipeline)', perSec),
      num('nodes', 'Nodes', 'Nodes that ran the pipeline since they started', count, { width: 95 }),
    ];
  });

  readonly getRowId = (p: GetRowIdParams<Pipeline>) => p.data.name;
  readonly defaultColDef: ColDef<Pipeline> = { sortable: true, resizable: true };

  constructor() {
    effect(() => saveSetting('ingest.range', this.range()));
    effect(() => saveSetting('ingest.top', this.top()));
    effect(() => saveSetting('ingest.usedOnly', this.usedOnly()));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.latest.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.detail.set(null);
        this.timestamps.set([]);
        this.values.set({});
      }),
      switchMap(uuid => this.polling.ticks$.pipe(
        switchMap(manual => {
          this.fetching.set(true);
          const ts = this.timestamps();
          return this.backend.getIngest(uuid, manual, METRIC_KEYS, ts.length ? ts[ts.length - 1] : 0).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        const data = res.data as IngestData;
        this.polling.sync(data);
        this.latest.set(data);
        if (data.history) this.appendHistory(data.history);
        this.lastUpdated.set(new Date(data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load the ingest stats');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  onRowClicked(e: RowClickedEvent<Pipeline>): void {
    if (e.data) this.detail.set(e.data.name);
  }

  // Add the new samples; pipelines appearing later get nulls for the earlier samples
  private appendHistory(h: NonNullable<IngestData['history']>): void {
    if (!h.timestamps.length) return;
    const oldLength = this.timestamps().length;
    let ts = [...this.timestamps(), ...h.timestamps];
    const values: Record<string, Record<string, (number | null)[]>> = {};
    for (const key of new Set([...Object.keys(this.values()), ...Object.keys(h.series)])) {
      const old = this.values()[key] ?? {};
      const added = h.series[key] ?? {};
      const perPipeline: Record<string, (number | null)[]> = {};
      for (const name of new Set([...Object.keys(old), ...Object.keys(added)])) {
        perPipeline[name] = [
          ...(old[name] ?? new Array(oldLength).fill(null)),
          ...(added[name] ?? new Array(h.timestamps.length).fill(null)),
        ];
      }
      values[key] = perPipeline;
    }
    // Keep at most 2 hours, like the backend
    const drop = ts.findIndex(t => t >= ts[ts.length - 1] - HISTORY_SECONDS);
    if (drop > 0) {
      ts = ts.slice(drop);
      for (const perPipeline of Object.values(values)) {
        for (const name of Object.keys(perPipeline)) perPipeline[name] = perPipeline[name].slice(drop);
      }
    }
    this.timestamps.set(ts);
    this.values.set(values);
  }
}
