import { Routes } from '@angular/router';

export const routes: Routes = [
  { path: '', redirectTo: '/clusters', pathMatch: 'full' },
  { path: 'login', loadComponent: () => import('./components/login/login').then(m => m.LoginComponent) },
  { path: 'clusters', loadComponent: () => import('./components/clusters/clusters').then(m => m.ClustersComponent) },
  { path: 'clusters/:uuid/health', loadComponent: () => import('./components/cluster-detail/cluster-detail').then(m => m.ClusterDetailComponent) },
  { path: 'clusters/:uuid/indexing-pressure', loadComponent: () => import('./components/cluster-indexing-pressure/cluster-indexing-pressure').then(m => m.ClusterIndexingPressureComponent) },
];
