import { Routes } from '@angular/router';
import { LoginComponent } from './components/login/login';
import { ClustersComponent } from './components/clusters/clusters';

export const routes: Routes = [
  { path: 'login', component: LoginComponent },
  { path: 'clusters', component: ClustersComponent },
  { path: '', redirectTo: '/clusters', pathMatch: 'full' }
];
