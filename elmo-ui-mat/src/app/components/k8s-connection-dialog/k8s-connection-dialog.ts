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
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { BackendService, K8sConnection, K8sConnectionRequest, KubeconfigContext } from '../../services/backend';

// No data = add, { connection } = edit
export interface K8sConnectionDialogData {
  connection?: K8sConnection;
}

@Component({
  selector: 'app-k8s-connection-dialog',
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
    MatTooltipModule,
    MatProgressSpinnerModule,
    MatSelectModule
  ],
  templateUrl: './k8s-connection-dialog.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './k8s-connection-dialog.scss'
})
export class K8sConnectionDialogComponent {
  private backend = inject(BackendService);
  private dialogRef = inject(MatDialogRef<K8sConnectionDialogComponent>);
  private data: K8sConnectionDialogData | null = inject(MAT_DIALOG_DATA, { optional: true });

  readonly stored = this.data?.connection;
  readonly isEdit = !!this.stored;

  name = this.stored?.name || '';
  kind: 'token' | 'kubeconfig' = this.stored?.kind === 'kubeconfig' ? 'kubeconfig' : 'token';
  server = this.stored?.kind === 'token' ? this.stored.server || '' : '';
  token = '';
  verify = this.stored?.verify ?? true;
  caCert = this.stored?.ca_cert || '';
  kubeconfig = '';
  context = this.stored?.context || '';

  contexts = signal<KubeconfigContext[]>([]);
  loading = signal(false);
  testing = signal(false);
  error = signal('');
  testResult = signal('');

  // A stored secret is kept when its field is left empty (same kind only)
  hasStoredToken(): boolean {
    return this.stored?.kind === 'token' && this.stored.has_token;
  }

  hasStoredKubeconfig(): boolean {
    return this.stored?.kind === 'kubeconfig' && this.stored.has_kubeconfig;
  }

  canSubmit(): boolean {
    if (!this.name.trim()) return false;
    if (this.kind === 'token') {
      return !!this.server.trim() && (!!this.token.trim() || this.hasStoredToken());
    }
    return !!this.kubeconfig.trim() || this.hasStoredKubeconfig();
  }

  loadFile(event: Event, field: 'ca_cert' | 'kubeconfig'): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    file.text().then(text => {
      if (field === 'ca_cert') this.caCert = text;
      if (field === 'kubeconfig') {
        this.kubeconfig = text;
        this.loadContexts();
      }
    });
    input.value = '';  // allow loading the same file again
  }

  // Contexts of the pasted / uploaded kubeconfig, for the picker
  loadContexts(): void {
    this.error.set('');
    if (!this.kubeconfig.trim()) {
      this.contexts.set([]);
      return;
    }
    this.backend.getKubeconfigContexts(this.kubeconfig).subscribe({
      next: (res) => {
        if (!res.success) {
          this.contexts.set([]);
          this.error.set(res.error || 'Invalid kubeconfig');
          return;
        }
        const contexts: KubeconfigContext[] = res.data.contexts;
        this.contexts.set(contexts);
        const current = contexts.find(c => c.name === res.data.current && c.supported) || contexts.find(c => c.supported);
        if (!contexts.some(c => c.name === this.context && c.supported)) this.context = current?.name || '';
      },
      error: () => this.error.set('Failed to read the kubeconfig')
    });
  }

  private request(): K8sConnectionRequest {
    return this.kind === 'token'
      ? {
          name: this.name.trim(), kind: 'token', server: this.server.trim(),
          token: this.token.trim() || undefined, verify: this.verify,
          ca_cert: this.verify && this.caCert.trim() ? this.caCert : undefined,
        }
      : {
          name: this.name.trim(), kind: 'kubeconfig', verify: true,
          kubeconfig: this.kubeconfig.trim() ? this.kubeconfig : undefined, context: this.context || undefined,
        };
  }

  test(): void {
    this.testing.set(true);
    this.error.set('');
    this.testResult.set('');
    this.backend.testK8sConnection({ ...this.request(), id: this.stored?.id }).subscribe({
      next: (res) => {
        this.testing.set(false);
        if (res.success) this.testResult.set(res.message || 'Connection OK');
        else this.error.set(res.error || 'Connection failed');
      },
      error: () => {
        this.testing.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }

  cancel(): void {
    this.dialogRef.close(false);
  }

  save(): void {
    this.loading.set(true);
    this.error.set('');
    this.testResult.set('');
    const call = this.stored
      ? this.backend.updateK8sConnection(this.stored.id, this.request())
      : this.backend.addK8sConnection(this.request());
    call.subscribe({
      next: (res) => {
        this.loading.set(false);
        if (res.success) this.dialogRef.close(true);
        else this.error.set(res.error || 'Failed to save the connection');
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }
}
