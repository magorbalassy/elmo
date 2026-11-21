import { Component, inject, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { MatToolbarModule } from '@angular/material/toolbar';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSelectModule } from '@angular/material/select';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { ClusterService } from '../../services/cluster';
import { ThemeService } from '../../services/theme';
import { LayoutService } from '../../services/layout';

@Component({
  selector: 'app-toolbar',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    RouterLink,
    MatToolbarModule,
    MatButtonModule,
    MatIconModule,
    MatSelectModule,
    MatFormFieldModule,
    MatTooltipModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './toolbar.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './toolbar.scss'
})
export class ToolbarComponent {
  backend = inject(BackendService);
  clusterService = inject(ClusterService);
  themeService = inject(ThemeService);
  layout = inject(LayoutService);
  aiChat = inject(AiChatService);
  private router = inject(Router);

  onClusterChange(uuid: string): void {
    this.clusterService.setActiveCluster(uuid);
    this.router.navigate(['/clusters', uuid, 'health']);
  }

  changePassword(): void {
    this.router.navigate(['/change-password']);
  }

  logout(): void {
    this.backend.logout().subscribe(() => {
      this.clusterService.clearActiveCluster();
      this.router.navigate(['/login']);
    });
  }
}