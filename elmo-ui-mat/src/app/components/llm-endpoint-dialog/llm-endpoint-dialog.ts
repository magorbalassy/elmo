import { Component, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { BackendService, LlmEndpoint, LlmEndpointRequest } from '../../services/backend';

// No endpoint = add, { endpoint } = edit; defaultUrls: provider -> URL used when the field is left empty
export interface LlmEndpointDialogData {
  endpoint?: LlmEndpoint;
  defaultUrls: Record<string, string>;
}

@Component({
  selector: 'app-llm-endpoint-dialog',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatButtonToggleModule,
    MatSlideToggleModule,
    MatIconModule,
    MatProgressSpinnerModule
  ],
  templateUrl: './llm-endpoint-dialog.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './llm-endpoint-dialog.scss'
})
export class LlmEndpointDialogComponent {
  private backend = inject(BackendService);
  private dialogRef = inject(MatDialogRef<LlmEndpointDialogComponent>);
  readonly data: LlmEndpointDialogData = inject(MAT_DIALOG_DATA);

  readonly stored = this.data.endpoint;
  readonly isEdit = !!this.stored;

  name = this.stored?.name || '';
  provider: 'openai' | 'anthropic' = this.stored?.provider || 'openai';
  baseUrl = this.stored?.base_url || '';
  model = this.stored?.model || '';
  apiKey = '';
  maxTokens: number | null = this.stored?.max_tokens ?? null;
  viewers = this.stored?.viewers ?? true;
  verifyCerts = this.stored?.verify_certs ?? true;

  loading = signal(false);
  testing = signal(false);
  error = signal('');
  testResult = signal('');
  // the model accepts neither max tokens field: offer to empty Max tokens
  tokenLimit = signal(false);

  canSubmit(): boolean {
    return !!this.name.trim() && !!this.model.trim();
  }

  urlPlaceholder(): string {
    return this.data.defaultUrls[this.provider] || '';
  }

  private request(): LlmEndpointRequest {
    return {
      name: this.name.trim(), provider: this.provider, base_url: this.baseUrl.trim(), model: this.model.trim(),
      api_key: this.apiKey.trim() || undefined, max_tokens: this.maxTokens || null,
      viewers: this.viewers, verify_certs: this.verifyCerts,
    };
  }

  test(): void {
    this.testing.set(true);
    this.error.set('');
    this.testResult.set('');
    this.tokenLimit.set(false);
    this.backend.testLlmEndpoint({ ...this.request(), id: this.stored?.id }).subscribe({
      next: res => {
        this.testing.set(false);
        if (res.success) this.testResult.set(res.message || 'OK');
        else {
          this.error.set(res.error || 'Test failed');
          this.tokenLimit.set(res.data?.token_limit === true);
        }
      },
      error: () => {
        this.testing.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  removeMaxTokens(): void {
    this.maxTokens = null;
    this.test();
  }

  cancel(): void {
    this.dialogRef.close(false);
  }

  save(): void {
    this.loading.set(true);
    this.error.set('');
    this.testResult.set('');
    const call = this.stored
      ? this.backend.updateLlmEndpoint(this.stored.id, this.request())
      : this.backend.addLlmEndpoint(this.request());
    call.subscribe({
      next: res => {
        this.loading.set(false);
        if (res.success) this.dialogRef.close(true);
        else this.error.set(res.error || 'Failed to save the endpoint');
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }
}
