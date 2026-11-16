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
import { BackendService, ClusterAuthType, ClusterRequest, ClusterSettings, K8sCluster, K8sClusterRef } from '../../services/backend';

// Dialog data: no data = add, { cluster_uuid } = edit, { k8s } = add a cluster found by the Kubernetes discovery
export interface ClusterFormData {
  cluster_uuid?: string;
  k8s?: K8sClusterRef;
  k8sConnections?: { id: string; name: string }[];  // all connections that reach the resource (picker when > 1)
}

type PemField = 'ca_cert' | 'client_cert' | 'client_key';

@Component({
  selector: 'app-cluster-add',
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
  templateUrl: './cluster-add.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './cluster-add.scss'
})
export class ClusterAddComponent {
  private backend = inject(BackendService);
  private dialogRef = inject(MatDialogRef<ClusterAddComponent>);
  private data: ClusterFormData | null = inject(MAT_DIALOG_DATA, { optional: true });

  readonly uuid = this.data?.cluster_uuid;
  readonly isEdit = !!this.uuid;
  readonly k8s = this.data?.k8s;
  readonly k8sConnections = this.data?.k8sConnections || [];
  k8sConnection = this.k8s?.connection || '';  // connection used to read the CA / elastic secret

  name = '';
  url = '';
  authType: ClusterAuthType = 'none';
  username = '';
  password = '';
  apiKey = '';
  verifyCerts = true;
  caCert = '';
  clientCert = '';
  clientKey = '';

  // Edit mode: secrets stored in the backend (never sent to the UI)
  stored = signal<ClusterSettings | null>(null);

  loading = signal(false);
  loadingSettings = signal(this.isEdit || !!this.k8s);
  testing = signal(false);
  error = signal('');
  testResult = signal('');

  constructor() {
    if (this.uuid) {
      this.backend.getClusterSettings(this.uuid).subscribe({
        next: (res) => {
          this.loadingSettings.set(false);
          if (!res.success) {
            this.error.set(res.error || 'Failed to load cluster settings');
            return;
          }
          const s = res.data as ClusterSettings;
          this.stored.set(s);
          this.name = s.name || '';
          this.url = s.url;
          this.authType = s.auth_type;
          this.username = s.username || '';
          this.verifyCerts = s.verify_certs;
          this.caCert = s.ca_cert || '';
          this.clientCert = s.client_cert || '';
        },
        error: () => {
          this.loadingSettings.set(false);
          this.error.set('Failed to load cluster settings');
        }
      });
    } else if (this.k8s) {
      // Prefilled from the Elasticsearch resource: service URL, public CA, read-only API key by default
      this.backend.getK8sCluster(this.k8s).subscribe({
        next: (res) => {
          this.loadingSettings.set(false);
          if (!res.success) {
            this.error.set(res.error || 'Failed to load the Kubernetes cluster');
            return;
          }
          const c = res.data as K8sCluster;
          this.name = c.name;
          this.url = c.url;
          this.caCert = c.ca_cert || '';
          this.authType = 'eck_api_key';
        },
        error: () => {
          this.loadingSettings.set(false);
          this.error.set('Failed to load the Kubernetes cluster');
        }
      });
    }
  }

  get isHttps(): boolean {
    return this.url.trim().toLowerCase().startsWith('https://');
  }

  // A stored secret is kept when its field is left empty
  hasStoredPassword(): boolean {
    return this.stored()?.auth_type === 'basic' && !!this.stored()?.has_password;
  }

  hasStoredApiKey(): boolean {
    return !!this.stored()?.has_api_key;
  }

  hasStoredClientKey(): boolean {
    return !!this.stored()?.has_client_key && !!this.clientCert.trim();
  }

  canSubmit(): boolean {
    if (!this.name.trim() || !this.url.trim()) return false;
    if (this.authType === 'basic' && (!this.username.trim() || (!this.password && !this.hasStoredPassword()))) return false;
    if (this.authType === 'api_key' && !this.apiKey.trim() && !this.hasStoredApiKey()) return false;
    if (this.clientCert.trim() && !this.clientKey.trim() && !this.hasStoredClientKey()) return false;
    if (!this.clientCert.trim() && this.clientKey.trim()) return false;
    return true;
  }

  loadFile(event: Event, field: PemField): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    file.text().then(text => {
      if (field === 'ca_cert') this.caCert = text;
      if (field === 'client_cert') this.clientCert = text;
      if (field === 'client_key') this.clientKey = text;
    });
    input.value = '';  // allow loading the same file again
  }

  removeClientCert(): void {
    this.clientCert = '';
    this.clientKey = '';
  }

  private request(): ClusterRequest {
    const https = this.isHttps;
    return {
      name: this.name.trim(),
      url: this.url.trim(),
      auth_type: this.authType,
      username: this.authType === 'basic' ? this.username.trim() : undefined,
      password: this.authType === 'basic' && this.password ? this.password : undefined,
      api_key: this.authType === 'api_key' && this.apiKey.trim() ? this.apiKey.trim() : undefined,
      verify_certs: this.verifyCerts,
      ca_cert: https && this.verifyCerts && this.caCert.trim() ? this.caCert : undefined,
      client_cert: https && this.clientCert.trim() ? this.clientCert : undefined,
      client_key: https && this.clientKey.trim() ? this.clientKey : undefined,
    };
  }

  test(): void {
    this.testing.set(true);
    this.error.set('');
    this.testResult.set('');
    const call = this.k8s
      ? this.backend.testK8sCluster({ ...this.k8s, connection: this.k8sConnection }, this.request())
      : this.backend.testCluster({ ...this.request(), cluster_uuid: this.uuid });
    call.subscribe({
      next: (res) => {
        this.testing.set(false);
        if (res.success) {
          this.testResult.set(res.message || 'Connection OK');
        } else {
          this.error.set(res.error || 'Connection failed');
        }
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

    const call = this.uuid
      ? this.backend.updateCluster(this.uuid, this.request())
      : this.k8s
        ? this.backend.addK8sCluster({ ...this.k8s, connection: this.k8sConnection }, this.request())
        : this.backend.addCluster(this.request());

    call.subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.dialogRef.close(true);
        } else {
          this.error.set(response.error || 'Failed to save cluster');
        }
      },
      error: () => {
        this.loading.set(false);
        this.error.set('Failed to connect to backend');
      }
    });
  }
}
