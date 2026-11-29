import { Routes } from '@angular/router';
import { adminGuard, authGuard } from './auth/auth-guard';

export const routes: Routes = [
  { path: '', redirectTo: '/clusters', pathMatch: 'full' },
  { path: 'login', loadComponent: () => import('./components/login/login').then(m => m.LoginComponent) },
  { path: 'change-password', canActivate: [authGuard], loadComponent: () => import('./components/change-password/change-password').then(m => m.ChangePasswordComponent) },
  { path: 'clusters', canActivate: [authGuard], loadComponent: () => import('./components/clusters/clusters').then(m => m.ClustersComponent) },
  { path: 'settings', redirectTo: '/settings/ai', pathMatch: 'full' },
  { path: 'settings/:tab', canActivate: [authGuard, adminGuard], loadComponent: () => import('./components/settings/settings').then(m => m.SettingsComponent) },
  { path: 'kubernetes', redirectTo: '/settings/kubernetes', pathMatch: 'full' },
  { path: 'ai', redirectTo: '/settings/ai', pathMatch: 'full' },
  { path: 'clusters/:uuid/health', canActivate: [authGuard], loadComponent: () => import('./components/cluster-detail/cluster-detail').then(m => m.ClusterDetailComponent) },
  { path: 'clusters/:uuid/nodes', canActivate: [authGuard], loadComponent: () => import('./components/cluster-nodes/cluster-nodes').then(m => m.ClusterNodesComponent) },
  { path: 'clusters/:uuid/performance', canActivate: [authGuard], loadComponent: () => import('./components/cluster-performance/cluster-performance').then(m => m.ClusterPerformanceComponent) },
  { path: 'clusters/:uuid/tasks', canActivate: [authGuard], loadComponent: () => import('./components/cluster-tasks/cluster-tasks').then(m => m.ClusterTasksComponent) },
  { path: 'clusters/:uuid/pending-tasks', canActivate: [authGuard], loadComponent: () => import('./components/cluster-pending-tasks/cluster-pending-tasks').then(m => m.ClusterPendingTasksComponent) },
  { path: 'clusters/:uuid/hot-threads', canActivate: [authGuard], loadComponent: () => import('./components/cluster-hot-threads/cluster-hot-threads').then(m => m.ClusterHotThreadsComponent) },
  { path: 'clusters/:uuid/indices', canActivate: [authGuard], loadComponent: () => import('./components/cluster-indices/cluster-indices').then(m => m.ClusterIndicesComponent) },
  { path: 'clusters/:uuid/ilm', canActivate: [authGuard], loadComponent: () => import('./components/cluster-ilm/cluster-ilm').then(m => m.ClusterIlmComponent) },
  { path: 'clusters/:uuid/shards', canActivate: [authGuard], loadComponent: () => import('./components/cluster-shards/cluster-shards').then(m => m.ClusterShardsComponent) },
  { path: 'clusters/:uuid/jobs', canActivate: [authGuard], loadComponent: () => import('./components/cluster-jobs/cluster-jobs').then(m => m.ClusterJobsComponent) },
  { path: 'clusters/:uuid/snapshots', canActivate: [authGuard], loadComponent: () => import('./components/cluster-snapshots/cluster-snapshots').then(m => m.ClusterSnapshotsComponent) },
  { path: 'clusters/:uuid/ingest', canActivate: [authGuard], loadComponent: () => import('./components/cluster-ingest/cluster-ingest').then(m => m.ClusterIngestComponent) },
  { path: 'clusters/:uuid/indexing-pressure', canActivate: [authGuard], loadComponent: () => import('./components/cluster-indexing-pressure/cluster-indexing-pressure').then(m => m.ClusterIndexingPressureComponent) },
];
