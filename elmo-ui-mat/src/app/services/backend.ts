import { Injectable, signal, computed } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, tap, map } from 'rxjs';

export interface User {
  username: string;
  name?: string;
  email?: string;
  groups?: string[];
  must_change_password?: boolean;
  roles?: string[];
  source?: 'local' | 'ldap';
}

export interface LoginResponse {
  success: boolean;
  user?: User;
  token?: string;
  error?: string;
}

export interface StandardResponse {
  success: boolean;
  message?: string;
  data?: any;
  error?: string;
}

export interface ClusterConfig {
  name?: string;
  url: string;
  username?: string;
  password?: string;
  api_key?: string;
  cert_file?: string;
  key_file?: string;
  verify_certs: boolean;
}

// Auth header and 401 handling are done in auth/auth-interceptor.ts
@Injectable({
  providedIn: 'root'
})
export class BackendService {
  // Relative URL: served by the backend in production, proxied by the dev server (proxy.conf.mjs) in development
  private baseUrl = '/api';

  private token = signal<string | null>(localStorage.getItem('token'));
  currentUser = signal<User | null>(
    localStorage.getItem('user') ? JSON.parse(localStorage.getItem('user') as string) : null
  );

  // computed instead of plain signal so it reacts to currentUser changes
  isLoggedIn = computed(() => this.currentUser() !== null);
  // e.g. default admin/admin: everything except the change password page is blocked by the backend
  mustChangePassword = computed(() => this.currentUser()?.must_change_password === true);
  isAdmin = computed(() => this.currentUser()?.roles?.includes('admin') === true);
  isLocalUser = computed(() => this.currentUser()?.source !== 'ldap');

  constructor(private http: HttpClient) {}

  getToken(): string | null {
    return this.token();
  }

  clearSession(): void {
    this.token.set(null);
    this.currentUser.set(null);
    localStorage.removeItem('token');
    localStorage.removeItem('user');
  }

  login(username: string, password: string): Observable<LoginResponse> {
    return this.http.post<LoginResponse>(`${this.baseUrl}/login`, { username, password }).pipe(
      tap(response => {
        if (response.success && response.user && response.token) {
          this.token.set(response.token);
          this.currentUser.set(response.user);
          localStorage.setItem('token', response.token);
          localStorage.setItem('user', JSON.stringify(response.user));
        }
      })
    );
  }

  logout(): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/logout`, {}).pipe(
      tap(() => this.clearSession())
    );
  }

  changePassword(currentPassword: string, newPassword: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/me/password`, {
      current_password: currentPassword,
      new_password: newPassword
    }).pipe(
      tap(response => {
        if (response.success && response.data) {
          this.currentUser.set(response.data as User);
          localStorage.setItem('user', JSON.stringify(response.data));
        }
      })
    );
  }

  checkSession(): Observable<LoginResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/me`).pipe(
      map(res => ({
        success: res.success,
        user: res.data as User,
        error: res.error
      })),
      tap(response => {
        if (response.success && response.user) {
          this.currentUser.set(response.user);
          localStorage.setItem('user', JSON.stringify(response.user));
        }
      })
    );
  }

  getClusters(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters`);
  }

  addCluster(name: string, url: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/clusters`, { name, url, verify_certs: true });
  }

  deleteCluster(uuid: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(`${this.baseUrl}/clusters/${uuid}`);
  }

  getClusterHealth(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/health`);
  }

  getClusterIndexingPressure(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${uuid}/nodes/stats?metric=indexing_pressure,jvm`
    );
  }
}
