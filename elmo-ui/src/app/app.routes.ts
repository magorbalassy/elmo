import { Routes } from '@angular/router';
import { LoginComponent } from './components/login/login';
import { ClustersComponent } from './components/clusters/clusters';
import { ClusterDetailComponent } from './components/cluster-detail/cluster-detail';

export const routes: Routes = [
  { path: 'login', component: LoginComponent },
  { path: 'clusters', component: ClustersComponent },
  { path: 'clusters/:uuid', component: ClusterDetailComponent },
  { path: '', redirectTo: '/clusters', pathMatch: 'full' }
];
