import { ChangeDetectionStrategy, Component, ElementRef, OnDestroy, effect, inject, input, viewChild } from '@angular/core';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { ThemeService } from '../../services/theme';

echarts.use([LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

export interface ChartSeries {
  name: string;
  data: (number | null)[];
}

// Time series line chart (ECharts). `timestamps` in epoch seconds, one value per timestamp in each series.
@Component({
  selector: 'app-line-chart',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div #chart class="chart" [style.height.px]="height()"></div>`,
  styles: `:host { display: block; } .chart { width: 100%; }`
})
export class LineChartComponent implements OnDestroy {
  private theme = inject(ThemeService);
  private el = viewChild.required<ElementRef<HTMLDivElement>>('chart');

  title = input('');
  unit = input('');
  timestamps = input.required<number[]>();
  series = input.required<ChartSeries[]>();
  height = input(220);
  format = input<(v: number) => string>(v => String(v));

  private chart?: echarts.ECharts;
  private chartDark?: boolean;
  private resize = new ResizeObserver(() => this.chart?.resize());

  constructor() {
    effect(() => {
      const dark = this.theme.isDark();
      if (!this.chart || this.chartDark !== dark) {
        this.chart?.dispose();
        this.chart = echarts.init(this.el().nativeElement, dark ? 'dark' : undefined);
        this.chartDark = dark;
        this.resize.observe(this.el().nativeElement);
      }
      this.render();
    });
  }

  private render(): void {
    const ts = this.timestamps().map(t => t * 1000);
    const fmt = this.format();
    const unit = this.unit();
    this.chart!.setOption({
      backgroundColor: 'transparent',
      animation: false,
      title: undefined,
      grid: { left: 8, right: 16, top: 30, bottom: 50, containLabel: true },
      tooltip: {
        trigger: 'axis',
        confine: true,
        order: 'valueDesc',
        valueFormatter: (v: number | null) => v === null || v === undefined ? '-' : `${fmt(v)}${unit ? ' ' + unit : ''}`,
      },
      legend: { type: 'scroll', bottom: 0, textStyle: { fontSize: 11 } },
      xAxis: { type: 'time', axisLabel: { fontSize: 10, hideOverlap: true } },
      yAxis: {
        type: 'value', name: unit, nameTextStyle: { fontSize: 10, align: 'left' }, min: 0,
        axisLabel: { fontSize: 10, formatter: (v: number) => fmt(v) },
      },
      series: this.series().map(s => ({
        name: s.name,
        type: 'line',
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1.5 },
        emphasis: { focus: 'series' },
        data: s.data.map((v, i) => [ts[i], v]),
      })),
    }, { notMerge: true });
  }

  ngOnDestroy(): void {
    this.resize.disconnect();
    this.chart?.dispose();
  }
}
