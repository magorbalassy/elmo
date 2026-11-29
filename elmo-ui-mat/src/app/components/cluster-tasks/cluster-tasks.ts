import { Component, DestroyRef, computed, effect, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, distinctUntilChanged, map, merge, of, skip, switchMap, tap } from 'rxjs';
import { AgGridAngular } from 'ag-grid-angular';
import { CellClickedEvent, ColDef, GetRowIdParams, ICellRendererParams, IRowNode, PostSortRowsParams } from 'ag-grid-community';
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
import { AiChatService } from '../../services/ai-chat';
import { tasksRequest } from '../../shared/ai-sources';
import { RefreshControlComponent } from '../refresh-control/refresh-control';
import { SelectSearchComponent, matchesSearch } from '../select-search/select-search';
import { ClusterPolling, loadSetting, saveSetting } from '../../shared/poller';
import { escapeHtml, gridTheme } from '../../shared/grid';

// Task as returned by GET /api/clusters/{uuid}/tasks (prepared in backend/collector.py)
interface Task {
  id: string;
  node: string;
  node_name: string;
  action: string;
  description: string;
  running_time_ms: number;
  start_time?: number;
  cancellable?: boolean;
  cancelled?: boolean;
  parent_task_id?: string;
  child_count?: number;
  children?: Task[];
}

interface TasksData {
  total: number;
  top_level: number;
  matching: number;
  limit: number;
  persistent: number;
  actions: Record<string, number>;
  per_node: Record<string, number>;
  tasks: Task[];
  poll_interval: number;
  collected_at: number;
}

// Grid row: a top-level task, or a child row (root = id of its top-level task) shown when expanded
type TaskRow = Task & { root?: string };

export const TASK_LIMITS = [50, 100, 500, 1000];

export function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return '-';
  if (ms < 1000) return `${ms} ms`;
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${(ms / 1000).toFixed(1)}s`;
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}

@Component({
  selector: 'app-cluster-tasks',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    AgGridAngular,
    MatButtonModule,
    MatFormFieldModule,
    MatIconModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatTooltipModule,
    RefreshControlComponent,
    SelectSearchComponent
  ],
  templateUrl: './cluster-tasks.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-tasks.scss'
})
export class ClusterTasksComponent {
  private backend = inject(BackendService);
  private route = inject(ActivatedRoute);
  private themeService = inject(ThemeService);

  polling = new ClusterPolling();
  uuid = signal('');

  readonly limits = TASK_LIMITS;
  limit = signal<number>(loadSetting('tasks.limit', 100));
  // Action filter: chip click cycles off -> show only -> hide -> off
  actionStates = signal<Record<string, 'include' | 'exclude'>>({});
  hidePersistent = signal<boolean>(loadSetting('tasks.hidePersistent', true));
  nodeFilter = signal('');
  search = signal('');
  expanded = signal<Set<string>>(new Set());

  data = signal<TasksData | null>(null);
  error = signal('');
  lastUpdated = signal<Date | null>(null);
  fetching = signal(false);

  theme = computed(() => gridTheme(this.themeService.isDark()));
  actions = computed(() => Object.entries(this.data()?.actions ?? {}).map(([action, count]) => ({ action, count })));
  nodes = computed(() => Object.entries(this.data()?.per_node ?? {}).map(([node, count]) => ({ node, count })));
  nodeSearch = signal('');
  shownNodes = computed(() => this.nodes().filter(n => matchesSearch(this.nodeSearch(), n.node)));

  rows = computed<TaskRow[]>(() => {
    const open = this.expanded();
    return (this.data()?.tasks ?? []).flatMap(t =>
      open.has(t.id) ? [t, ...(t.children ?? []).map(c => ({ ...c, root: t.id }))] : [t]);
  });

  readonly getRowId = (p: GetRowIdParams<TaskRow>) => p.data.id;
  readonly defaultColDef: ColDef<TaskRow> = { sortable: true, resizable: true };

  // Child rows stay right below their top-level task, whatever the sort
  readonly postSortRows = (p: PostSortRowsParams<TaskRow>) => {
    const children = new Map<string, IRowNode<TaskRow>[]>();
    const top: IRowNode<TaskRow>[] = [];
    for (const n of p.nodes) {
      if (n.data?.root) {
        children.set(n.data.root, [...(children.get(n.data.root) ?? []), n]);
      } else {
        top.push(n);
      }
    }
    p.nodes.length = 0;
    for (const n of top) p.nodes.push(n, ...(children.get(n.data!.id) ?? []));
  };

  readonly columns: ColDef<TaskRow>[] = [
    {
      colId: 'expand', headerName: '', width: 70, sortable: false, resizable: false, pinned: 'left',
      cellRenderer: (p: ICellRendererParams<TaskRow>) => {
        const t = p.data;
        if (!t || t.root || !t.child_count) return '';
        const open = this.expanded().has(t.id);
        return `<span class="expander" title="${t.child_count} child tasks">${open ? '▾' : '▸'} ${t.child_count}</span>`;
      },
    },
    {
      field: 'action', headerName: 'Action', width: 300, pinned: 'left', tooltipField: 'action',
      cellClassRules: { 'child-row': p => !!p.data?.root },
    },
    { field: 'node_name', headerName: 'Node', width: 160, tooltipValueGetter: p => p.data?.node },
    {
      field: 'running_time_ms', headerName: 'Running', type: 'numericColumn', width: 100, sort: 'desc',
      valueFormatter: p => formatDuration(p.value),
    },
    {
      field: 'start_time', headerName: 'Started', width: 100,
      valueFormatter: p => p.value ? new Date(p.value).toLocaleTimeString() : '-',
      tooltipValueGetter: p => p.data?.start_time ? new Date(p.data.start_time).toLocaleString() : '',
    },
    {
      field: 'cancellable', headerName: 'Cancellable', width: 100,
      valueFormatter: p => p.data?.cancelled ? 'cancelling' : p.value ? 'yes' : 'no',
    },
    {
      field: 'description', headerName: 'Description', flex: 1, minWidth: 250, tooltipField: 'description',
      cellRenderer: (p: ICellRendererParams<TaskRow>) => `<span class="mono">${escapeHtml(p.value)}</span>`,
    },
    { field: 'id', headerName: 'Task ID', width: 200, cellClass: 'mono' },
  ];

  // The page filters in words, for Ask AI (empty: none)
  private filterText(): string {
    const states = this.actionStates();
    const pick = (state: string) => Object.keys(states).filter(a => states[a] === state);
    return [
      pick('include').length ? `only actions ${pick('include').join(', ')}` : '',
      pick('exclude').length ? `without actions ${pick('exclude').join(', ')}` : '',
      this.nodeFilter() ? `node ${this.nodeFilter()}` : '',
      this.hidePersistent() ? 'persistent tasks hidden' : '',
    ].filter(Boolean).join(', ');
  }

  constructor() {
    inject(AiChatService).register('page', {
      hint: 'What is the cluster busy with? (task counts per action / node, the longest running with the page filters)',
      ready: () => !!this.data(),
      build: () => of(tasksRequest(this.data(), this.filterText())),
    }, inject(DestroyRef));

    effect(() => saveSetting('tasks.limit', this.limit()));
    effect(() => saveSetting('tasks.hidePersistent', this.hidePersistent()));

    // Changing a filter asks the backend again (it filters its cached sample, no ES call)
    const params = computed(() => {
      const states = this.actionStates();
      const pick = (state: string) => Object.keys(states).filter(a => states[a] === state);
      return { limit: this.limit(), include: pick('include'), exclude: pick('exclude'), node: this.nodeFilter(), hidePersistent: this.hidePersistent() };
    });
    const paramChanges$ = toObservable(params).pipe(skip(1), map(() => false));

    this.route.paramMap.pipe(
      map(p => p.get('uuid') || ''),
      distinctUntilChanged(),
      tap(uuid => {
        this.uuid.set(uuid);
        this.polling.reset();
        this.data.set(null);
        this.error.set('');
        this.lastUpdated.set(null);
        this.actionStates.set({});
        this.nodeFilter.set('');
        this.expanded.set(new Set());
      }),
      switchMap(uuid => merge(this.polling.ticks$, paramChanges$).pipe(
        switchMap(manual => {
          this.fetching.set(true);
          const p = params();
          return this.backend.getTasks(uuid, manual, p).pipe(
            catchError(() => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse))
          );
        })
      )),
      takeUntilDestroyed()
    ).subscribe(res => {
      this.fetching.set(false);
      if (res.success && res.data) {
        this.polling.sync(res.data);
        this.data.set(res.data);
        this.lastUpdated.set(new Date(res.data.collected_at * 1000));
        this.error.set('');
      } else {
        this.error.set(res.error || 'Failed to load tasks');
      }
    });
  }

  refreshNow(): void {
    this.polling.refreshNow();
  }

  cycleAction(action: string): void {
    this.actionStates.update(states => {
      const next = { ...states };
      if (!next[action]) next[action] = 'include';
      else if (next[action] === 'include') next[action] = 'exclude';
      else delete next[action];
      return next;
    });
  }

  actionTooltip(action: string): string {
    const state = this.actionStates()[action];
    const next = !state ? 'show only these' : state === 'include' ? 'hide these' : 'reset';
    return `${action} - click: ${next}`;
  }

  hasFilters(): boolean {
    return Object.keys(this.actionStates()).length > 0 || !!this.nodeFilter() || !!this.search();
  }

  clearFilters(): void {
    this.actionStates.set({});
    this.nodeFilter.set('');
    this.search.set('');
  }

  onCellClicked(e: CellClickedEvent<TaskRow>): void {
    const t = e.data;
    if (e.column.getColId() !== 'expand' || !t || t.root || !t.child_count) return;
    this.expanded.update(set => {
      const next = new Set(set);
      next.has(t.id) ? next.delete(t.id) : next.add(t.id);
      return next;
    });
    e.api.refreshCells({ columns: ['expand'], force: true });
  }

  shortAction(action: string): string {
    return action.length > 40 ? '…' + action.slice(-39) : action;
  }
}
