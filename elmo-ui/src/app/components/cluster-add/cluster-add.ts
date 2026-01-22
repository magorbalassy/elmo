import { Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { FloatLabelModule } from 'primeng/floatlabel';
import { CheckboxModule } from 'primeng/checkbox';
import { PasswordModule } from 'primeng/password';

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
    PasswordModule
  ],
  templateUrl: './cluster-add.html',
  styleUrl: './cluster-add.scss'
})
export class ClusterAddComponent {
  visible = signal(false);
  loading = signal(false);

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

    // TODO: Call backend service
    console.log('Saving cluster:', {
      name: this.name,
      url: this.url,
      authMethod: this.authMethod,
      skipVerify: this.skipVerify
    });

    // Simulate save
    setTimeout(() => {
      this.loading.set(false);
      this.close();
    }, 1000);
  }
}
