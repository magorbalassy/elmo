import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Observable, catchError, of } from 'rxjs';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BackendService, LdapSettings, LdapSettingsInfo, LdapSettingsRequest, StandardResponse } from '../../services/backend';

type Field = keyof LdapSettings | 'bind_password';
type TextField = 'url' | 'bind_dn' | 'user_base' | 'user_filter' | 'group_base' | 'group_filter' | 'group_name_attr' | 'ca_cert';

// The page form: groups edited one per line
interface Form extends Omit<LdapSettings, 'admin_groups' | 'viewer_groups'> {
  admin_groups: string;
  viewer_groups: string;
  bind_password: string;
}

interface UserResult {
  dn: string;
  name: string | null;
  email: string | null;
  groups: string[];
  group_dns: string[];
  roles: string[];
}

const failed = () => of({ success: false, error: 'Failed to connect to backend' } as StandardResponse);

// Settings > LDAP: login with LDAP users; environment variables (ELMO_LDAP_*) win over the page, field by field
@Component({
  selector: 'app-ldap-settings',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule,
    MatProgressSpinnerModule, MatSlideToggleModule, MatTooltipModule],
  templateUrl: './ldap-settings.html',
  styleUrl: './ldap-settings.scss'
})
export class LdapSettingsComponent implements OnInit {
  private backend = inject(BackendService);

  loading = signal(true);
  loadError = signal('');
  info = signal<LdapSettingsInfo | null>(null);
  form = signal<Form | null>(null);
  saving = signal(false);
  testing = signal(false);
  message = signal('');
  error = signal('');
  // Test user
  testUsername = '';
  testPassword = '';
  userTesting = signal(false);
  userError = signal('');
  userMessage = signal('');
  userResult = signal<UserResult | null>(null);
  // bumped on edits so the OnPush view re-checks the form
  private version = signal(0);
  private saved = '';

  ngOnInit(): void {
    this.backend.getLdapSettings().pipe(catchError(failed)).subscribe(res => {
      this.loading.set(false);
      if (!res.success || !res.data) {
        this.loadError.set(res.error || 'Failed to load the LDAP settings');
        return;
      }
      this.load(res.data as LdapSettingsInfo);
    });
  }

  private load(info: LdapSettingsInfo): void {
    const s = info.settings;
    const form: Form = {
      ...s, admin_groups: s.admin_groups.join('\n'), viewer_groups: s.viewer_groups.join('\n'), bind_password: '',
    };
    this.info.set(info);
    this.form.set(form);
    this.saved = JSON.stringify(this.request(form));
  }

  touch(): void {
    this.version.update(v => v + 1);
    this.message.set('');
  }

  locked(field: Field): boolean {
    const info = this.info();
    if (!info) return false;
    return field === 'enabled' ? info.env_enabled : field in info.env;
  }

  envName(field: Field): string {
    return field === 'enabled' ? 'ELMO_LDAP_URL' : this.info()?.env_names[field] ?? '';
  }

  // The value of an environment variable as shown in its read-only field
  envValue(field: Field): string {
    const v = this.info()?.env[field];
    if (Array.isArray(v)) return v.join('\n');
    if (field === 'ca_cert' && v) return `File: ${v}`;
    return v === undefined || v === null ? '' : String(v);
  }

  envBool(field: 'verify'): boolean {
    return this.info()?.env[field] !== false;
  }

  placeholder(field: 'user_filter' | 'group_filter' | 'group_name_attr'): string {
    return String(this.info()?.defaults[field] ?? '');
  }

  private lines(text: string): string[] {
    return text.split('\n').map(l => l.trim()).filter(l => l);
  }

  private request(f: Form): LdapSettingsRequest {
    const text = (k: TextField) => (f[k] ?? '').trim();
    return {
      enabled: f.enabled, url: text('url'), bind_dn: text('bind_dn'), bind_password: f.bind_password || undefined,
      user_base: text('user_base'), user_filter: text('user_filter'), group_base: text('group_base'),
      group_filter: text('group_filter'), group_name_attr: text('group_name_attr'),
      admin_groups: this.lines(f.admin_groups), viewer_groups: this.lines(f.viewer_groups),
      ca_cert: text('ca_cert'), verify: f.verify, timeout: Number(f.timeout) || 10,
    };
  }

  changed(): boolean {
    this.version();
    const f = this.form();
    return !!f && JSON.stringify(this.request(f)) !== this.saved;
  }

  revert(): void {
    const info = this.info();
    if (info) this.load(info);
    this.error.set('');
    this.touch();
  }

  save(): void {
    const f = this.form();
    if (!f) return;
    this.saving.set(true);
    this.error.set('');
    this.backend.setLdapSettings(this.request(f)).pipe(catchError(failed)).subscribe(res => {
      this.saving.set(false);
      if (res.success && res.data) {
        this.load(res.data as LdapSettingsInfo);
        this.touch();
        this.message.set(res.message || 'Saved');
      } else {
        this.error.set(res.error || 'Failed to save');
      }
    });
  }

  test(): void {
    const f = this.form();
    if (!f) return;
    this.run(this.backend.testLdapConnection(this.request(f)), this.testing, res => {
      if (res.success) this.message.set(res.message || 'OK');
      else this.error.set(res.error || 'Test failed');
    }, () => { this.message.set(''); this.error.set(''); });
  }

  testUser(): void {
    const f = this.form();
    if (!f) return;
    this.run(this.backend.testLdapUser(this.request(f), this.testUsername.trim(), this.testPassword), this.userTesting, res => {
      if (res.success) {
        this.userResult.set(res.data as UserResult);
        this.userMessage.set(res.message || '');
      } else {
        this.userError.set(res.error || 'Test failed');
      }
    }, () => { this.userResult.set(null); this.userMessage.set(''); this.userError.set(''); });
  }

  private run(call: Observable<StandardResponse>, busy: ReturnType<typeof signal<boolean>>,
              done: (res: StandardResponse) => void, reset: () => void): void {
    reset();
    busy.set(true);
    call.pipe(catchError(failed)).subscribe(res => {
      busy.set(false);
      done(res);
    });
  }
}
