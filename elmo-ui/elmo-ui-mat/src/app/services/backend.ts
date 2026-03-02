import { Injectable, isDevMode, signal, computed } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Observable, tap, catchError, throwError, map } from 'rxjs';

export interface User {
  username: string;
  name?: string;
  email?: string;
  groups?: string[];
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

@Injectable({
  providedIn: 'root'
})
export class BackendService {
  private baseUrl = isDevMode() ? 'http://192.0.2.5:8000/api' : '/api';

  private token = signal<string | null>(localStorage.getItem('token'));
  currentUser = signal<User | null>(
    localStorage.getItem('user') ? JSON.parse(localStorage.getItem('user') as string) : null
  );

  // computed instead of plain signal so it reacts to currentUser changes
  isLoggedIn = computed(() => this.currentUser() !== null);

  constructor(private http: HttpClient) {}

  private getHeaders(includeAuth = true): HttpHeaders {
    let headers = new HttpHeaders({ 'Content-Type': 'application/json' });
    const token = this.token();
    if (includeAuth && token) {
      headers = headers.set('Authorization', `Bearer ${token}`);
    }
    return headers;
  }

  private clearSession(): void {
    this.token.set(null);
    this.currentUser.set(null);
    localStorage.removeItem('token');
    localStorage.removeItem('user');
  }

  private handleError(error: any): Observable<never> {
    if (error?.status === 401) {
      this.clearSession();
    }
    return throwError(() => error);
  }

  login(username: string, password: string): Observable<LoginResponse> {
    console.log('Fucking login clicked')
    return this.http.post<LoginResponse>(
      `${this.baseUrl}/login`,
      { username, password },
      { headers: this.getHeaders(false) }
    ).pipe(
      tap(response => {
        if (response.success && response.user && response.token) {
          this.token.set(response.token);
          this.currentUser.set(response.user);
          localStorage.setItem('token', response.token);
          localStorage.setItem('user', JSON.stringify(response.user));
        }
      }),
      catchError(err => this.handleError(err))
    );
  }

  logout(): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(
      `${this.baseUrl}/logout`,
      {},
      { headers: this.getHeaders() }
    ).pipe(
      tap(() => this.clearSession()),
      catchError(err => this.handleError(err))
    );
  }

  checkSession(): Observable<LoginResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/me`,
      { headers: this.getHeaders() }
    ).pipe(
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
      }),
      catchError(err => this.handleError(err))
    );
  }

  getClusters(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  addCluster(name: string, url: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(
      `${this.baseUrl}/clusters`,
      { name, url, verify_certs: true },
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  deleteCluster(uuid: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(
      `${this.baseUrl}/clusters/${uuid}`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getClusterHealth(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${uuid}/health`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getClusterIndexingPressure(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${uuid}/nodes/stats?metric=indexing_pressure,jvm`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }
}