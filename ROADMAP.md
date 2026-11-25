# Elmo Roadmap

Living document — adjust as we go.

## Vision

A team tool to monitor many Elasticsearch clusters (some large, 150+ nodes) from one UI, similar to the ECE admin UI:
live node tiles, performance metrics, ingest stats, indexing pressure, tasks, shards. Later: actions and ECK management.

## Decisions

| Topic | Decision |
|---|---|
| UI | Angular Material (`elmo-ui-mat`). Old PrimeNG `elmo-ui` gets retired. |
| UI libraries | AG Grid Community for large tables, ECharts (`ngx-echarts`) for charts/gauges/sparklines |
| Scope | Read-only for now. Write actions (cancel task, reroute, ...) come later. |
| ES versions | 9 and 8 (one client class per major version). 7 maybe later. |
| Auth | LDAP + local break-glass admin. Roles: `viewer`, `admin`. |
| Deployment | Standalone Docker and Kubernetes (Helm chart). |
| Data collection | Own collector in the backend: polls ES in the background per cluster and data type (each can be turned off), one shared sample, transforms/aggregates. The UI reads the backend's cache. No external exporter required. |
| History | Not decided yet (see Open questions). |

## Current state

- Backend (FastAPI, async ES 9 client, SQLite): local + LDAP login with `viewer` / `admin` roles, encrypted cluster credentials,
  add/edit/delete/test clusters (basic auth, API key, CA, mTLS), instant clusters list + per-cluster status,
  collector (UI-driven, shared samples, rates from counter deltas, polling interval per cluster and data type in the DB),
  endpoints for node summary, indexing pressure, health, shards, tasks, settings, polling. pytest + GitHub Actions CI.
- Material UI: login, change password, clusters page (add/edit form with polling intervals), cluster page (health bar with totals, node tiles per tier,
  nodes table with AG Grid, filters, auto refresh), indexing pressure page, tasks page (auto refresh).

## Architecture: the collector

The collector polls every cluster in the background, each data type at its interval; the pages only read the cached
samples (refresh = fetch now). All viewers share one sample. On / off per cluster and per data type and the intervals are
stored in the DB and set by admins in the cluster page's polling panel (applies to everyone).

| Data type | Default | ES calls (trimmed with `filter_path`) |
|---|---|---|
| Node stats | 10s | `_nodes/stats/os,jvm,fs,indices,thread_pool,indexing_pressure`, `_cat/master` |
| Indexing pressure | 10s | `_nodes/stats/indexing_pressure,jvm` |
| Performance | 10s | `_nodes/stats/indices,thread_pool,jvm,breaker,fs,transport,http` (+ 2 h history) |
| Cluster health | 30s | `_cluster/health` |
| Shards | auto | `_cat/shards` summary, `_cat/recovery?active_only` |
| Indices | auto | `_cat/indices`, `_data_stream` |
| Index rates | auto | `_stats/indexing,search` per index |
| Tasks | 30s | `_tasks` summary |
| Cluster settings | 5m | `_cluster/settings` |
| Health advisor | 5m | `_health_report?verbose=false`, `_cluster/settings` (with the needed defaults), `_ilm/explain?only_managed`, `_ilm/policy`, `_ilm/status` (also the ILM page); voting exclusions (`_cluster/state/metadata?local`) at most every 10 min |
| Ingest pipelines | 30s | `_nodes/stats/ingest` (no processors; one pipeline's processors on click) |
| Node info | on change | `_nodes/os,jvm` (version, cores, compressed oops) |

Auto = by shard count (from cluster health / shards): 30s under 2,000 shards, 60s up to 10,000, 120s above; an interval set by hand wins, "Auto" in the polling panel goes back to it.

Node info is static: it is fetched once, and again only when the set of node IDs in the node stats response changes.

What the backend prepares, so the UI only renders:
- [x] rates from counter deltas: indexing/s, search/s, rejections/s (indexing pressure + thread pools), old GC count and time
- [x] percentages: heap, disk, CPU, indexing pressure saturation (`all_in_bytes / limit_in_bytes`)
- [x] indexing pressure split: coordinating / primary / replica shares and bottleneck
- [x] per-cluster aggregates; [x] per-tier aggregates (indexing pressure)
- [x] flags: swap enabled, compressed oops off; [ ] disk near watermark, heap > 85%, rejections > 0
- [x] in-memory history (2 hours) of the performance metrics
- [ ] `_health_report`, breakers

SSE (server push) was dropped: with shared samples in the backend, UI polling costs Elasticsearch nothing extra.

One client class per major version: 9 = `ElasticCluster` (official 9.x client), 8 = `ElasticCluster8` on the version-independent `HttpCluster` (`elastic_transport`); 7 later = one more subclass.

## Phases

### Phase 0 — Foundation
- [x] Commit the `elmo-ui-mat` move; point `Dockerfile`, `dev/docker-compose.dev.yml`, `dev/dev-start.sh` to it
- [x] Port node tiles, refresh rate, tiered/list view, swap + compressed oops status from `elmo-ui`; quick timeout (no retries) on the health / indexing pressure pages; name/IP + tier filter
- [x] Retire `elmo-ui` (PrimeNG) after the node tiles are ported
- [x] Backend: elasticsearch-py 9 client, `AsyncElasticsearch`, drop the `requests` version detection
- [x] Storage: SQLite for users, clusters, sessions (replaces JSON files); keep the storage layer swappable
- [x] Encrypt cluster credentials (key from `ELMO_SECRET_KEY`); bcrypt for local passwords
- [x] LDAP login (simple bind over LDAPS, group search); LDAP groups → `viewer` / `admin`
- [x] Settings > LDAP: all LDAP settings in the UI (environment variables win), Test connection / Test user, applied without restart
- [x] Add/edit cluster form: basic auth, API key, CA, mTLS, verify on/off, test connection
- [x] UI: route guard, HTTP interceptor (401 → login), relative `/api` + dev proxy (no hard-coded IPs)
- [x] CORS restricted; config via env vars
- [x] Clusters page: instant list from config, status loaded per cluster (unreachable cluster only delays its own card)
- [ ] Configurable session length (now fixed 24h) — later
- [x] pytest for backend (run locally with an ES before commit / merge), CI on push (lint, UI build)
- [ ] CI: TLS / mTLS and LDAP tests (need generated certs / an OpenLDAP container)

### Phase 1 — Observe (read-only)
- [x] Collector with configurable intervals (per cluster and data type)
- [ ] Node tiles (default, tiered by data tier, colored per tier) with filter by role/tier and name search
- [x] Nodes table view (AG Grid) for sorting by heap, disk, CPU, rates
- [ ] Nodes table: choose / reorder columns (remembered)
- [x] Indexing pressure view: saturation, coordinating/primary/replica split and bottleneck, rejection rate, heap context, tier table, history charts (nodes / tiers)
- [x] Performance page (ECharts): indexing / search rates and latencies, thread pools, JVM / GC, merges, caches, circuit breakers, disk / network
- [x] Node drawer (click a node tile / table row on the Health, Performance and Indexing Pressure pages): overview, performance charts, thread pools & breakers, tasks, shards, hot threads (on demand)
- [x] Shards page: not started shards with unassigned reasons, allocation explain (on click), active recoveries, all shards (search / filters)
- [x] Indices page: flat or grouped by data stream, write indices only, hide system / hidden, indexing / search rates (toggle), detail panel (settings, aliases, ILM, shards)
- [x] ILM page: indices in ERROR or longer than 24h in one step (with the reason), filters, policies with phases, ILM mode; advisor checks; Ask AI
- [x] Tasks view (list, group by action, long-running first) — read-only
- [x] Background polling per cluster and data type: on / off (cluster toggle, polling panel), intervals, last fetch / duration / error per data type; pages read the cache
- [x] Health advisor card on the cluster page: own checks (node setup, disk & shards, masters & settings, load) + Elasticsearch health report, details on demand
- [x] Ingest pipeline stats: ingest page (totals, history charts of the busiest pipelines, pipelines table), processors and busiest nodes per pipeline on click
- [x] Elasticsearch 8 support (`ElasticCluster8`, tested on 8.19); clusters of different versions side by side

### Phase 2 — ECK (read-only)
- [x] Discover `Elasticsearch` resources via the Kubernetes API (all namespaces)
- [x] Kubernetes connections managed in the UI (token + CA or kubeconfig, several); in-cluster automatic; env kubeconfig as extra
- [x] Add discovered clusters (admin clicks Add): URL + CA from ECK; read-only API key created with the ECK `elastic` secret, or entered credentials
- [ ] Helm chart with ServiceAccount + RBAC; feature off in plain Docker

### Phase 3 — Act (admin only)
- [ ] Audit log
- [ ] Cancel task, retry failed allocation, ILM retry, ...
- [ ] ECK actions (scale node sets, upgrade)

### Phase 4 — History & alerts
- [ ] History storage (see Open questions)
- [ ] Notifications

## Open questions

- History storage, one of:
  1. Elmo exposes `/metrics` for Prometheus and reads history back via PromQL
  2. Read existing Stack Monitoring data from a monitoring cluster (ECE usually has one)
  3. Elmo stores downsampled rollups itself (SQLite)
- Exporter (`prometheus-community/elasticsearch_exporter`): not needed for now, keep as an option.
