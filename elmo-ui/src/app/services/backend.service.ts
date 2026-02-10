import { Injectable, isDevMode, signal, computed } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Router } from '@angular/router';
import { Observable, tap, catchError, throwError } from 'rxjs';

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
  private baseUrl = isDevMode() ? 'http://localhost:8000/api' : '/api';

  private currentUser = signal<User | null>(null);
  private token = signal<string | null>(null);

  isLoggedIn = computed(() => this.currentUser() !== null);
  user = computed(() => this.currentUser());

  constructor(private http: HttpClient, private router: Router) {
    this.checkSession();
  }

  private checkSession(): void {
    const storedToken = localStorage.getItem('token');
    const storedUser = localStorage.getItem('user');
    if (storedToken && storedUser) {
      this.token.set(storedToken);
      this.currentUser.set(JSON.parse(storedUser));
    }
  }

  private getHeaders(includeAuth = true): HttpHeaders {
    let headers = new HttpHeaders({ 'Content-Type': 'application/json' });
    const token = this.token();
    if (includeAuth && token) {
      headers = headers.set('Authorization', `Bearer ${token}`);
    }
    return headers;
  }

  private handleError(error: any): Observable<never> {
    if (error.status === 401) {
      this.clearSession();
      this.router.navigate(['/login']);
    }
    return throwError(() => error);
  }

  private clearSession(): void {
    this.token.set(null);
    this.currentUser.set(null);
    localStorage.removeItem('token');
    localStorage.removeItem('user');
  }

  login(username: string, password: string): Observable<LoginResponse> {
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
      })
    );
  }

  logout(): void {
    const token = this.token();
    if (token) {
      this.http.post<StandardResponse>(
        `${this.baseUrl}/logout`,
        {},
        { headers: this.getHeaders() }
      ).subscribe();
    }
    this.clearSession();
    this.router.navigate(['/login']);
  }

  getMe(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/me`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getClusters(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  addCluster(config: ClusterConfig): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(
      `${this.baseUrl}/clusters`,
      config,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  deleteCluster(clusterUuid: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(
      `${this.baseUrl}/clusters/${clusterUuid}`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getNodesStats(clusterUuid: string, metric?: string): Observable<StandardResponse> {
    let params: any = {};
    if (metric) {
      params['metric'] = metric;
    }
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${clusterUuid}/nodes/stats`,
      { headers: this.getHeaders(), params }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getNodesJvm(clusterUuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${clusterUuid}/nodes/jvm`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getClusterIndexingPressure(clusterUuid: string): Observable<StandardResponse> {
    // Request both 'indexing_pressure' and 'jvm' metrics
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${clusterUuid}/nodes/stats?metric=indexing_pressure,jvm`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }

  getClusterHealth(clusterUuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.baseUrl}/clusters/${clusterUuid}/health`,
      { headers: this.getHeaders() }
    ).pipe(catchError(err => this.handleError(err)));
  }
}