import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { map } from 'rxjs';
import { MatIconModule } from '@angular/material/icon';
import { MatTabsModule } from '@angular/material/tabs';
import { AiEndpointsComponent } from '../ai-endpoints/ai-endpoints';
import { KubernetesComponent } from '../kubernetes/kubernetes';
import { HistorySettingsComponent } from './history-settings';
import { LdapSettingsComponent } from './ldap-settings';

const TABS = ['ai', 'kubernetes', 'history', 'ldap'];

// Admin settings: LLM endpoints, Kubernetes connections, performance history, LDAP (one tab each, in the URL)
@Component({
  selector: 'app-settings',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MatIconModule, MatTabsModule, AiEndpointsComponent, KubernetesComponent, HistorySettingsComponent, LdapSettingsComponent],
  template: `
    <div class="page-header"><h2><mat-icon class="title-icon">settings</mat-icon> Settings</h2></div>
    <mat-tab-group [selectedIndex]="index()" (selectedIndexChange)="select($event)" animationDuration="0ms" mat-stretch-tabs="false">
      <mat-tab label="AI"><ng-template matTabContent><app-ai-endpoints /></ng-template></mat-tab>
      <mat-tab label="Kubernetes"><ng-template matTabContent><app-kubernetes /></ng-template></mat-tab>
      <mat-tab label="History"><ng-template matTabContent><app-history-settings /></ng-template></mat-tab>
      <mat-tab label="LDAP"><ng-template matTabContent><app-ldap-settings /></ng-template></mat-tab>
    </mat-tab-group>
  `,
  styles: `
    :host { display: block; }
    mat-tab-group ::ng-deep .mat-mdc-tab-body-content { padding-top: 0.75rem; }
    .title-icon { vertical-align: middle; color: var(--mat-sys-primary); }
  `
})
export class SettingsComponent {
  private router = inject(Router);
  private tab = toSignal(inject(ActivatedRoute).paramMap.pipe(map(p => p.get('tab') ?? 'ai')), { initialValue: 'ai' });
  index = computed(() => Math.max(0, TABS.indexOf(this.tab())));

  select(index: number): void {
    this.router.navigate(['/settings', TABS[index]]);
  }
}
