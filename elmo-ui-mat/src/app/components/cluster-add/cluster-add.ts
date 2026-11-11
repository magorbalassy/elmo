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
import { of, switchMap } from 'rxjs';
import { AUTO_POLL_TYPES, BackendService, ClusterAuthType, ClusterRequest, ClusterSettings, DEFAULT_POLL_INTERVALS, PollDataType, PollIntervals, StandardResponse } from '../../services/backend';
import { REFRESH_OPTIONS } from '../../shared/poller';

// Dialog data: no data = add, { cluster_uuid } = edit
export interface ClusterFormData {
  cluster_uuid?: string;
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

  readonly pollOptions = REFRESH_OPTIONS;
  readonly pollTypes: { id: PollDataType; label: string }[] = [
    { id: 'nodes', label: 'Node stats' },
    { id: 'pressure', label: 'Indexing pressure' },
    { id: 'performance', label: 'Performance' },
    { id: 'health', label: 'Cluster health' },
    { id: 'shards', label: 'Shards' },
    { id: 'indices', label: 'Indices' },
    { id: 'index_stats', label: 'Index rates' },
    { id: 'tasks', label: 'Tasks' },
    { id: 'settings', label: 'Cluster settings' },
  ];
  // Defaults until loaded (same as backend/poll_store.py); null = auto by shard count
  intervals: PollIntervals = { ...DEFAULT_POLL_INTERVALS };
  readonly autoTypes = AUTO_POLL_TYPES;
  // Auto interval in effect and the shard count it comes from (known once loaded)
  auto = signal<{ seconds: number; shards: number | null } | null>(null);
  private loadedIntervals: PollIntervals | null = null;

  // Edit mode: secrets stored in the backend (never sent to the UI)
  stored = signal<ClusterSettings | null>(null);

  loading = signal(false);
  loadingSettings = signal(this.isEdit);
  testing = signal(false);
  error = signal('');
  testResult = signal('');

  constructor() {
    if (this.uuid) {
      this.backend.getPolling(this.uuid).subscribe({
        next: (res) => {
          if (res.success) {
            const intervals = { ...res.data.intervals };
            for (const t of res.data.auto as PollDataType[]) intervals[t] = null;
            this.intervals = intervals;
            this.loadedIntervals = { ...intervals };
            this.auto.set({ seconds: res.data.intervals['shards'], shards: res.data.shard_count });
          }
        },
        error: () => {}
      });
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
    this.backend.testCluster({ ...this.request(), cluster_uuid: this.uuid }).subscribe({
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

  private changedIntervals(): Partial<PollIntervals> {
    const base = this.loadedIntervals ?? DEFAULT_POLL_INTERVALS;
    return Object.fromEntries(this.pollTypes
      .filter(t => this.intervals[t.id] !== base[t.id])
      .map(t => [t.id, this.intervals[t.id]]));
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
      : this.backend.addCluster(this.request());

    // Polling intervals are saved after the connection settings (new cluster: needs its uuid)
    call.pipe(
      switchMap(response => {
        const uuid = this.uuid || response.data?.cluster_uuid;
        const changed = this.changedIntervals();
        if (!response.success || !uuid || !Object.keys(changed).length) return of(response);
        return this.backend.setPolling(uuid, changed).pipe(
          switchMap(res => of(res.success ? response : { success: false, error: `Cluster saved, but polling not: ${res.error}` } as StandardResponse))
        );
      })
    ).subscribe({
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
