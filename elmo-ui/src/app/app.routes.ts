import { Routes } from '@angular/router';
import { LoginComponent } from './components/login/login';
import { ClustersComponent } from './components/clusters/clusters';
import { ClusterDetailComponent } from './components/cluster-detail/cluster-detail';
import { ClusterAddComponent } from './components/cluster-add/cluster-add';
import { ClusterIndexingPressureComponent } from './components/cluster-indexing-pressure/cluster-indexing-pressure';

export const routes: Routes = [
  { path: 'login', component: LoginComponent },
  { path: 'clusters', component: ClustersComponent },
  { path: 'clusters/add', component: ClusterAddComponent },
  { path: 'clusters/:uuid', component: ClusterDetailComponent },
  { path: 'clusters/:uuid/health', component: ClusterDetailComponent }, // Reuse detail for health for now
  { path: 'clusters/:uuid/indexing-pressure', component: ClusterIndexingPressureComponent },
  { path: '', redirectTo: '/clusters', pathMatch: 'full' },
];
