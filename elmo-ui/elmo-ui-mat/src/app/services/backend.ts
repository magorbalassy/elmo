import { Injectable, signal } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Observable, tap } from 'rxjs';

export interface User {
  username: string;
}

export interface LoginResponse {
  success: boolean;
  user?: User;
  error?: string;
}

export interface StandardResponse {
  success: boolean;
  data?: any;
  error?: string;
}

export interface ClusterConfig {
  cluster_uuid: string;
  name: string;
  url: string;
  status: string;
}

@Injectable({
  providedIn: 'root'
})
export class BackendService {
  private apiUrl = 'http://localhost:5000';

  currentUser = signal<User | null>(null);
  isLoggedIn = signal(false);

  constructor(private http: HttpClient) {}

  private getHeaders(): HttpHeaders {
    return new HttpHeaders({ 'Content-Type': 'application/json' });
  }

  login(username: string, password: string): Observable<LoginResponse> {
    return this.http.post<LoginResponse>(
      `${this.apiUrl}/api/login`,
      { username, password },
      { headers: this.getHeaders(), withCredentials: true }
    ).pipe(
      tap(response => {
        if (response.success && response.user) {
          this.currentUser.set(response.user);
          this.isLoggedIn.set(true);
        }
      })
    );
  }

  logout(): Observable<any> {
    return this.http.post(
      `${this.apiUrl}/api/logout`,
      {},
      { headers: this.getHeaders(), withCredentials: true }
    ).pipe(
      tap(() => {
        this.currentUser.set(null);
        this.isLoggedIn.set(false);
      })
    );
  }

  checkSession(): Observable<LoginResponse> {
    return this.http.get<LoginResponse>(
      `${this.apiUrl}/api/check-session`,
      { headers: this.getHeaders(), withCredentials: true }
    ).pipe(
      tap(response => {
        if (response.success && response.user) {
          this.currentUser.set(response.user);
          this.isLoggedIn.set(true);
        }
      })
    );
  }

  getClusters(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.apiUrl}/api/clusters`,
      { headers: this.getHeaders(), withCredentials: true }
    );
  }

  addCluster(name: string, url: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(
      `${this.apiUrl}/api/clusters`,
      { name, url },
      { headers: this.getHeaders(), withCredentials: true }
    );
  }

  deleteCluster(uuid: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(
      `${this.apiUrl}/api/clusters/${uuid}`,
      { headers: this.getHeaders(), withCredentials: true }
    );
  }

  getClusterHealth(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.apiUrl}/api/clusters/${uuid}/health`,
      { headers: this.getHeaders(), withCredentials: true }
    );
  }

  getClusterIndexingPressure(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(
      `${this.apiUrl}/api/clusters/${uuid}/indexing-pressure`,
      { headers: this.getHeaders(), withCredentials: true }
    );
  }
}