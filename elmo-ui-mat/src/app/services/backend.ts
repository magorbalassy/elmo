import { Injectable, signal, computed } from '@angular/core';
import { HttpClient, HttpDownloadProgressEvent, HttpEventType } from '@angular/common/http';
import { Observable, filter, tap, map } from 'rxjs';
import { HistoryQuery } from '../shared/history';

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

// eck_api_key: clusters from the Kubernetes discovery only (Elmo creates a read-only API key)
export type ClusterAuthType = 'none' | 'basic' | 'api_key' | 'eck_api_key';

// Elasticsearch resource found by the Kubernetes (ECK) discovery
export interface K8sCluster {
  uid?: string;
  connections?: { id: string; name: string }[];  // connections that reach this resource (list only)
  namespace: string;
  name: string;
  version?: string;
  health: string;
  phase: string;
  available_nodes: number;
  nodes: number;
  url: string;
  created?: string;
  cluster_uuid?: string;  // set when already added
  ca_cert?: string;       // single cluster only (add form)
}

// A discovered Elasticsearch resource: connection id + namespace + name
export interface K8sClusterRef {
  connection: string;
  namespace: string;
  name: string;
}

// Discovery result of one connection: number of resources found, or the error
export interface K8sConnectionStatus {
  id: string;
  name: string;
  found: number;
  error?: string;
}

// token / kubeconfig: added in the UI; env: ELMO_KUBECONFIG file; in_cluster: the pod's service account
export type K8sConnectionKind = 'token' | 'kubeconfig' | 'env' | 'in_cluster';

// Kubernetes connection as returned to the UI (secrets only as flags)
export interface K8sConnection {
  id: string;
  name: string;
  kind: K8sConnectionKind;
  server?: string;
  ca_cert?: string;
  verify: boolean;
  context?: string;
  has_token: boolean;
  has_kubeconfig: boolean;
  editable: boolean;
  disabled: boolean;
}

// Add / edit / test a connection. On edit, empty token / kubeconfig keep the stored value.
export interface K8sConnectionRequest {
  name: string;
  kind: 'token' | 'kubeconfig';
  server?: string;
  token?: string;
  ca_cert?: string;
  verify: boolean;
  kubeconfig?: string;
  context?: string;
  id?: string;  // test only: use the stored secrets of this connection
}

export interface KubeconfigContext {
  name: string;
  server?: string;
  user?: string;
  supported: boolean;
}

// Sent on add / edit / test. On edit, empty password / api_key / client_key keep the stored value.
export interface ClusterRequest {
  name?: string;
  url: string;
  auth_type: ClusterAuthType;
  username?: string;
  password?: string;
  api_key?: string;
  verify_certs: boolean;
  ca_cert?: string;
  client_cert?: string;
  client_key?: string;
  cluster_uuid?: string;  // test only: use the stored secrets of this cluster
}

// Stored settings as returned for the edit form (secrets only as flags)
export interface ClusterSettings {
  cluster_uuid: string;
  name?: string;
  url: string;
  auth_type: ClusterAuthType;
  username?: string;
  has_password: boolean;
  has_api_key: boolean;
  verify_certs: boolean;
  ca_cert?: string;
  client_cert?: string;
  has_client_key: boolean;
  k8s_namespace?: string;
  k8s_name?: string;
}

// Collector polling interval per data type, seconds (0 = manual refresh only)
export interface IndexFilters {
  limit: number;
  search: string;
  health: string;
  hideSystem: boolean;
  writeOnly: boolean;
  view: 'flat' | 'streams';
  sort: 'size' | 'docs' | 'index_rate' | 'search_rate';
  rates: boolean;
}

export type PollDataType = 'nodes' | 'pressure' | 'performance' | 'health' | 'shards' | 'indices' | 'index_stats' | 'tasks' | 'pending_tasks' | 'settings' | 'advisor' | 'ingest' | 'snapshots' | 'jobs';
// Seconds, null = auto (by shard count: shards, indices, index_stats)
export type PollIntervals = Record<PollDataType, number | null>;

// GET /api/clusters/{uuid}/polling (backend/elmo.py polling_data)
export interface PollTypeStatus {
  polled: boolean;
  interval: number;
  collected_at: number | null;
  duration: number | null;
  error: string | null;
  fetching: boolean;
  failures: number;          // consecutive failed fetches
  retry_in: number | null;   // seconds until the next try (backoff after failures)
}
export interface PollingInfo {
  all: boolean;
  enabled: Record<PollDataType, boolean>;
  intervals: Record<PollDataType, number>;   // in effect (auto resolved)
  auto: PollDataType[];
  auto_types: PollDataType[];
  shard_count: number | null;
  defaults: PollIntervals;
  min_interval: number;
  max_interval: number;
  status: Partial<Record<PollDataType, PollTypeStatus>>;
}
// PUT: missing = unchanged
export interface PollingUpdate {
  intervals?: Partial<PollIntervals>;
  enabled?: Partial<Record<PollDataType, boolean>>;
  all?: boolean;
}

// History settings of a cluster (backend/history_settings.py): compression, hours kept per resolution
export interface HistorySettings {
  compress: boolean;
  full_hours: number;
  minute_hours: number;
  five_hours: number;
}
// GET /api/history/settings: rows / bytes stored per resolution ('0', '60', '300')
export interface HistoryUsage { rows: number; bytes: number }
export interface HistoryClusterSettings {
  cluster_uuid: string;
  name: string;
  settings: HistorySettings;
  usage: Partial<Record<'0' | '60' | '300', HistoryUsage>>;
}
export interface HistorySettingsInfo {
  defaults: HistorySettings;
  clusters: HistoryClusterSettings[];
  file_bytes: number;
  limits: Record<'full_hours' | 'minute_hours' | 'five_hours', [number, number]>;
}

// LDAP settings (backend/ldap_settings.py); empty text = default; the bind password is never returned
export interface LdapSettings {
  enabled: boolean;
  url: string;
  bind_dn: string;
  user_base: string;
  user_filter: string;
  group_base: string;
  group_filter: string;
  group_name_attr: string;
  admin_groups: string[];
  viewer_groups: string[];
  ca_cert: string;
  verify: boolean;
  timeout: number;
}
export interface LdapSettingsRequest extends LdapSettings {
  bind_password?: string;   // empty: keep the stored one
}
// GET /api/ldap/settings
export interface LdapSettingsInfo {
  settings: LdapSettings & { has_bind_password: boolean };
  env: Partial<Record<keyof LdapSettings | 'bind_password', string | string[] | number | boolean>>;  // set by environment variables
  env_names: Record<string, string>;   // field -> variable name
  env_enabled: boolean;                // ELMO_LDAP_URL set: LDAP is on
  defaults: Record<'user_filter' | 'group_filter' | 'group_name_attr' | 'timeout', string | number>;
  active: boolean;
  error: string | null;
  warnings: string[];
  dev: boolean;
}

// Query params of the history part (a number: only `since`)
function historyParams(q: number | HistoryQuery): Record<string, number> {
  return typeof q === 'number' ? { since: q } : { since: q.since, start: q.start, end: q.end, resolution: q.resolution };
}

export interface TaskFilters {
  limit: number;
  include: string[];      // actions to show (all when empty)
  exclude: string[];      // actions to hide
  node: string;           // node name
  hidePersistent: boolean;
}

// LLM endpoint as returned by GET /api/llm/endpoints (the API key is never returned)
export interface LlmEndpoint {
  id: string;
  name: string;
  provider: 'openai' | 'anthropic';
  base_url: string;
  model: string;
  max_tokens: number | null;
  viewers: boolean;
  verify_certs: boolean;
  has_key: boolean;
}
export interface LlmEndpointRequest {
  name: string;
  provider: 'openai' | 'anthropic';
  base_url: string;
  model: string;
  api_key?: string;
  max_tokens?: number | null;
  viewers: boolean;
  verify_certs: boolean;
  id?: string;   // test only: existing endpoint whose stored key is used
}
// Endpoint the user can ask (GET /api/llm/available)
export interface LlmAvailable {
  id: string;
  name: string;
  provider: string;
  model: string;
}
export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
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

  getClusterStatus(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/status`);
  }

  addCluster(request: ClusterRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/clusters`, request);
  }

  updateCluster(uuid: string, request: ClusterRequest): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/clusters/${uuid}`, request);
  }

  testCluster(request: ClusterRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/clusters/test`, request);
  }

  // --- LLM endpoints ("Ask AI") ---
  getLlmEndpoints(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/llm/endpoints`);
  }

  addLlmEndpoint(request: LlmEndpointRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/llm/endpoints`, request);
  }

  updateLlmEndpoint(id: string, request: LlmEndpointRequest): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/llm/endpoints/${encodeURIComponent(id)}`, request);
  }

  // Remove the endpoint's Max tokens (the model accepts neither max tokens field)
  clearLlmMaxTokens(id: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/llm/endpoints/${encodeURIComponent(id)}/clear_max_tokens`, {});
  }

  testLlmEndpoint(request: LlmEndpointRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/llm/endpoints/test`, request);
  }

  deleteLlmEndpoint(id: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(`${this.baseUrl}/llm/endpoints/${encodeURIComponent(id)}`);
  }

  // Endpoints the current user can ask
  getLlmAvailable(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/llm/available`);
  }

  // One answer, streamed: emits the whole answer so far each time more text arrives
  chatStream(endpointId: string, messages: ChatMessage[]): Observable<string> {
    return this.http.post(`${this.baseUrl}/llm/chat`, { endpoint_id: endpointId, messages }, {
      observe: 'events', reportProgress: true, responseType: 'text'
    }).pipe(
      filter(e => e.type === HttpEventType.DownloadProgress || e.type === HttpEventType.Response),
      map(e => e.type === HttpEventType.Response ? (e.body ?? '') : ((e as HttpDownloadProgressEvent).partialText ?? ''))
    );
  }

  // --- Kubernetes connections / ECK discovery ---
  getK8sConnections(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/k8s/connections`);
  }

  addK8sConnection(request: K8sConnectionRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/k8s/connections`, request);
  }

  updateK8sConnection(id: string, request: K8sConnectionRequest): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/k8s/connections/${encodeURIComponent(id)}`, request);
  }

  testK8sConnection(request: K8sConnectionRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/k8s/connections/test`, request);
  }

  deleteK8sConnection(id: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(`${this.baseUrl}/k8s/connections/${encodeURIComponent(id)}`);
  }

  setK8sInCluster(enabled: boolean): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/k8s/in-cluster`, { enabled });
  }

  getKubeconfigContexts(kubeconfig: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/k8s/kubeconfig/contexts`, { kubeconfig });
  }

  getK8sClusters(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/k8s/elasticsearch`);
  }

  private k8sClusterUrl(ref: K8sClusterRef): string {
    return `${this.baseUrl}/k8s/${encodeURIComponent(ref.connection)}/elasticsearch/${encodeURIComponent(ref.namespace)}/${encodeURIComponent(ref.name)}`;
  }

  getK8sCluster(ref: K8sClusterRef): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(this.k8sClusterUrl(ref));
  }

  addK8sCluster(ref: K8sClusterRef, request: ClusterRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(this.k8sClusterUrl(ref), request);
  }

  testK8sCluster(ref: K8sClusterRef, request: ClusterRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.k8sClusterUrl(ref)}/test`, request);
  }

  getClusterSettings(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/config`);
  }

  deleteCluster(uuid: string): Observable<StandardResponse> {
    return this.http.delete<StandardResponse>(`${this.baseUrl}/clusters/${uuid}`);
  }

  getClusterHealth(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/health`);
  }

  // Collected data: `refresh` (refresh button) asks for a new sample instead of the cached one
  getNodesSummary(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/nodes/summary`, { params: { refresh } });
  }

  // Indexing pressure per node and tier, with the history of `metrics` after `since` (epoch seconds) or of a window
  getNodesPressure(uuid: string, refresh = false, metrics = '', since: number | HistoryQuery = 0): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/nodes/pressure`, { params: { refresh, metrics, ...historyParams(since) } });
  }

  // How far back each resolution of a cluster's history goes, and its history settings
  getHistoryRange(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/history`);
  }

  // History settings of all clusters, their disk use, the defaults for new clusters (admin)
  getHistorySettings(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/history/settings`);
  }

  // LDAP settings (admin)
  getLdapSettings(): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/ldap/settings`);
  }

  setLdapSettings(request: LdapSettingsRequest): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/ldap/settings`, request);
  }

  testLdapConnection(request: LdapSettingsRequest): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/ldap/test`, request);
  }

  testLdapUser(request: LdapSettingsRequest, username: string, password: string): Observable<StandardResponse> {
    return this.http.post<StandardResponse>(`${this.baseUrl}/ldap/test-user`, { ...request, username, password });
  }

  // Change the history settings of a cluster, or of the defaults ('*') (admin)
  setHistorySettings(uuid: string, values: Partial<HistorySettings>): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/history/settings/${encodeURIComponent(uuid)}`, values);
  }

  // SLM status and policies, repositories, running and newest snapshots (collected)
  getSnapshots(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/snapshots`, { params: { refresh } });
  }

  getJobs(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/jobs`, { params: { refresh } });
  }

  // ILM-managed indices (problems first), policies, operation mode (from the advisor sample)
  getIlm(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/ilm`, { params: { refresh } });
  }

  // Cluster settings set through the API, node settings set explicitly (collected)
  getSettings(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/settings`, { params: { refresh } });
  }

  // Cluster state changes waiting for the master: counts per priority / kind, the longest waiting (collected)
  getPendingTasks(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/pending_tasks`, { params: { refresh } });
  }

  // Top-level tasks, longest running first (with their child tasks); counts cover all top-level tasks
  getTasks(uuid: string, refresh: boolean, f: TaskFilters): Observable<StandardResponse> {
    const params: Record<string, string | number | boolean> = {
      refresh, limit: f.limit, hide_persistent: f.hidePersistent, include: f.include.join(','), exclude: f.exclude.join(','),
    };
    if (f.node) params['node'] = f.node;
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/tasks`, { params });
  }

  // Performance metrics per node + history of `metrics` (comma separated keys) after `since` (epoch seconds) or of a
  // window; with `node` (id) only that node
  getPerformance(uuid: string, refresh = false, metrics = '', since: number | HistoryQuery = 0, node = ''): Observable<StandardResponse> {
    const params: Record<string, string | number | boolean> = { refresh, metrics, ...historyParams(since) };
    if (node) params['node'] = node;
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/performance`, { params });
  }

  // Shards of one node (name)
  getNodeShards(uuid: string, node: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/shards`, { params: { refresh, node } });
  }

  // Shard counts, not started shards, unassigned reasons, active recoveries
  getShards(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/shards`, { params: { refresh } });
  }

  // Largest `limit` shards matching the filters (index / node name contains `search`, state, node name)
  getShardList(uuid: string, refresh: boolean, f: { limit: number; search: string; state: string; node: string }): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/shards/list`, { params: { refresh, ...f } });
  }

  // Allocation explain of one shard copy (node: the node holding an assigned copy), on demand
  getAllocationExplain(uuid: string, index: string, shard: number, primary: boolean, node?: string | null): Observable<StandardResponse> {
    const params: Record<string, string | number | boolean> = { index, shard, primary };
    if (node) params['node'] = node;
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/shards/explain`, { params });
  }

  // Indices matching the filters (first `limit` by `sort`), flat or grouped by data stream; rates on request
  getIndices(uuid: string, refresh: boolean, f: IndexFilters): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/indices`, {
      params: { refresh, limit: f.limit, search: f.search, health: f.health, hide_system: f.hideSystem, write_only: f.writeOnly, view: f.view, sort: f.sort, rates: f.rates },
    });
  }

  // Detail of one index (settings, aliases, ILM, shards), on demand
  getIndexDetail(uuid: string, index: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/indices/${encodeURIComponent(index)}/detail`);
  }

  // Health advisor (checks over the collected data + health report); refresh = fetch the advisor data again
  getAdvisor(uuid: string, refresh = false): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/advisor`, { params: refresh ? { refresh: true } : {} });
  }

  // Verbose health report of the indicators that are not green, on demand
  getHealthDetails(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/advisor/health_details`);
  }

  // Ingest pipelines (collected) and the history of `metrics` after `since` (epoch seconds) or of a window
  getIngest(uuid: string, refresh = false, metrics = '', since: number | HistoryQuery = 0): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/ingest`, { params: { refresh, metrics, ...historyParams(since) } });
  }

  // One ingest pipeline: processors (asked on demand) and busiest nodes
  getPipelineDetail(uuid: string, name: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/ingest/pipelines/${encodeURIComponent(name)}`);
  }

  // Hot threads of one node (id), captured on demand
  getHotThreads(uuid: string, nodeId: string, threads: number): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/nodes/${nodeId}/hot_threads`, { params: { threads } });
  }

  // Hot threads of several nodes (ids, empty = all), captured on demand, split per node
  getHotThreadsNodes(uuid: string, nodeIds: string[], threads: number): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/hot_threads`, { params: { nodes: nodeIds.join(','), threads } });
  }

  getPolling(uuid: string): Observable<StandardResponse> {
    return this.http.get<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/polling`);
  }

  // Admin only
  setPolling(uuid: string, update: PollingUpdate): Observable<StandardResponse> {
    return this.http.put<StandardResponse>(`${this.baseUrl}/clusters/${uuid}/polling`, update);
  }
}
