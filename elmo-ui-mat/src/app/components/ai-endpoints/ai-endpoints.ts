import { Component, OnInit, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { BackendService, LlmEndpoint } from '../../services/backend';
import { AiChatService } from '../../services/ai-chat';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog';
import { LlmEndpointDialogComponent, LlmEndpointDialogData } from '../llm-endpoint-dialog/llm-endpoint-dialog';

// LLM endpoints for "Ask AI" (admins)
@Component({
  selector: 'app-ai-endpoints',
  standalone: true,
  imports: [CommonModule, MatCardModule, MatButtonModule, MatIconModule, MatProgressSpinnerModule, MatTooltipModule, MatDialogModule],
  templateUrl: './ai-endpoints.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './ai-endpoints.scss'
})
export class AiEndpointsComponent implements OnInit {
  private backend = inject(BackendService);
  private dialog = inject(MatDialog);
  private chat = inject(AiChatService);

  endpoints = signal<LlmEndpoint[]>([]);
  defaultUrls = signal<Record<string, string>>({});
  loading = signal(true);
  error = signal('');

  readonly providerLabels: Record<string, string> = { openai: 'OpenAI-compatible', anthropic: 'Anthropic' };

  ngOnInit(): void {
    this.load();
  }

  load(): void {
    this.backend.getLlmEndpoints().subscribe({
      next: res => {
        this.loading.set(false);
        if (res.success) {
          this.endpoints.set(res.data.endpoints);
          this.defaultUrls.set(res.data.default_urls);
        } else {
          this.error.set(res.error || 'Failed to load the endpoints');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  add(): void {
    this.openForm({ defaultUrls: this.defaultUrls() });
  }

  edit(endpoint: LlmEndpoint): void {
    this.openForm({ endpoint, defaultUrls: this.defaultUrls() });
  }

  private openForm(data: LlmEndpointDialogData): void {
    this.dialog.open(LlmEndpointDialogComponent, { width: '640px', maxHeight: '90vh', data })
      .afterClosed().subscribe(saved => {
        if (saved) {
          this.load();
          this.chat.reloadEndpoints();
        }
      });
  }

  remove(endpoint: LlmEndpoint): void {
    this.dialog.open(ConfirmDialogComponent, {
      width: '420px',
      data: { title: 'Delete LLM endpoint', message: `Delete "${endpoint.name}"?` }
    }).afterClosed().subscribe(confirmed => {
      if (!confirmed) return;
      this.backend.deleteLlmEndpoint(endpoint.id).subscribe({
        next: res => {
          if (res.success) {
            this.load();
            this.chat.reloadEndpoints();
          } else {
            this.error.set(res.error || 'Failed to delete the endpoint');
          }
        },
        error: () => this.error.set('Failed to connect to backend')
      });
    });
  }
}
