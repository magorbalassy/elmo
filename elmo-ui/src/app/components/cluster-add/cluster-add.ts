import { Component, signal, output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { FloatLabelModule } from 'primeng/floatlabel';
import { CheckboxModule } from 'primeng/checkbox';
import { PasswordModule } from 'primeng/password';
import { MessageModule } from 'primeng/message';
import { BackendService, ClusterConfig } from '../../services/backend.service';

type AuthMethod = 'userpass' | 'apikey' | 'mtls';

interface AuthOption {
  label: string;
  value: AuthMethod;
}

@Component({
  selector: 'app-cluster-add',
  standalone: true,
  imports: [
    FormsModule,
    ButtonModule,
    DialogModule,
    InputTextModule,
    SelectModule,
    FloatLabelModule,
    CheckboxModule,
    PasswordModule,
    MessageModule
  ],
  templateUrl: './cluster-add.html',
  styleUrl: './cluster-add.scss'
})
export class ClusterAddComponent {
  visible = signal(false);
  loading = signal(false);
  error = signal('');

  clusterAdded = output<void>();

  name = '';
  url = '';
  authMethod: AuthMethod = 'userpass';
  username = '';
  password = '';
  apiKey = '';
  certFile = '';
  keyFile = '';
  skipVerify = false;

  authOptions: AuthOption[] = [
    { label: 'Username / Password', value: 'userpass' },
    { label: 'API Key', value: 'apikey' },
    { label: 'mTLS Certificate', value: 'mtls' }
  ];

  constructor(private backend: BackendService) {}

  open(): void {
    this.reset();
    this.visible.set(true);
  }

  close(): void {
    this.visible.set(false);
  }

  reset(): void {
    this.name = '';
    this.url = '';
    this.authMethod = 'userpass';
    this.username = '';
    this.password = '';
    this.apiKey = '';
    this.certFile = '';
    this.keyFile = '';
    this.skipVerify = false;
    this.error.set('');
  }

  isValid(): boolean {
    if (!this.url.trim()) return false;

    switch (this.authMethod) {
      case 'userpass':
        return !!this.username.trim() && !!this.password.trim();
      case 'apikey':
        return !!this.apiKey.trim();
      case 'mtls':
        return !!this.certFile.trim() && !!this.keyFile.trim();
      default:
        return false;
    }
  }

  save(): void {
    if (!this.isValid()) return;

    this.loading.set(true);
    this.error.set('');

    // Trim whitespace here
    this.url = this.url.trim();

    const config: ClusterConfig = {
      name: this.name || undefined,
      url: this.url,
      verify_certs: !this.skipVerify
    };

    switch (this.authMethod) {
      case 'userpass':
        config.username = this.username;
        config.password = this.password;
        break;
      case 'apikey':
        config.api_key = this.apiKey;
        break;
      case 'mtls':
        config.cert_file = this.certFile;
        config.key_file = this.keyFile;
        break;
    }

    this.backend.addCluster(config).subscribe({
      next: (response) => {
        this.loading.set(false);
        if (response.success) {
          this.clusterAdded.emit();
          this.close();
        } else {
          this.error.set(response.error || 'Failed to add cluster');
        }
      },
      error: (err) => {
        this.loading.set(false);
        this.error.set(err.error?.error || 'Failed to connect to backend');
      }
    });
  }
}
