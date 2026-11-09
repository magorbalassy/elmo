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
| ES versions | 9 first, then 8. 7 maybe later. |
| Auth | LDAP + local break-glass admin. Roles: `viewer`, `admin`. |
| Deployment | Standalone Docker and Kubernetes (Helm chart). |
| Data collection | Own collector in the backend: polls ES, transforms/aggregates, pushes to the UI. No external exporter required. |
| History | Not decided yet (see Open questions). |

## Current state

- Backend (FastAPI, async ES 9 client, SQLite): local + LDAP login with `viewer` / `admin` roles, encrypted cluster credentials,
  add/edit/delete/test clusters (basic auth, API key, CA, mTLS), instant clusters list + per-cluster status,
  node summary for the tiles, endpoints for info, health, `_nodes/stats`, `_nodes/jvm`.
- Material UI: login, change password, clusters page (add/edit form), cluster page (health bar, node tiles per tier with filters, auto refresh), indexing pressure page (auto refresh).

## Architecture: the collector

One async loop per cluster in the backend. Each poll group has its own interval, configurable globally and per cluster.

| Poll group | Default | ES calls (trimmed with `filter_path`) |
|---|---|---|
| Node stats | 10s | `_nodes/stats/os,jvm,fs,thread_pool,breaker,indices` |
| Indexing pressure | 10s | `_nodes/stats/indexing_pressure` |
| Cluster health | 30s | `_cluster/health`, `_health_report` |
| Shards / tasks | 30s | `_cat/shards` summary, `_tasks` |
| Node info | on connect + on change | `_nodes` (roles, tier, version, IP, heap max, compressed oops) |
| Cluster settings | on connect + manual refresh | `_cluster/settings` |

Node info is static: it is fetched once, and again only when the set of node IDs in the node stats response changes
(node joined/left/restarted) or on manual refresh.

What the backend prepares, so the UI only renders:
- rates from counter deltas: indexing/s, search/s, rejections/s (indexing pressure + thread pools), GC time
- percentages: heap, disk, CPU, indexing pressure saturation (`all_in_bytes / limit_in_bytes`)
- indexing pressure split: coordinating / primary / replica
- per-tier and per-cluster aggregates
- flags: swap enabled, compressed oops off, disk near watermark, heap > 85%, rejections > 0
- a short in-memory buffer (~30 min) for sparklines

Load control:
- light polling (health, node count) for every cluster → fleet overview
- detailed polling only while someone views that cluster; one poll shared by all viewers
- data pushed to browsers via SSE

Version-specific response parsing lives in a small per-version adapter (9 first, 8/7 later).

## Phases

### Phase 0 — Foundation
- [x] Commit the `elmo-ui-mat` move; point `Dockerfile`, `dev/docker-compose.dev.yml`, `dev/dev-start.sh` to it
- [x] Port node tiles, refresh rate, tiered/list view, swap + compressed oops status from `elmo-ui`; quick timeout (no retries) on the health / indexing pressure pages; name/IP + tier filter
- [ ] Retire `elmo-ui` (PrimeNG) after the node tiles are ported
- [x] Backend: elasticsearch-py 9 client, `AsyncElasticsearch`, drop the `requests` version detection
- [x] Storage: SQLite for users, clusters, sessions (replaces JSON files); keep the storage layer swappable
- [x] Encrypt cluster credentials (key from `ELMO_SECRET_KEY`); bcrypt for local passwords
- [x] LDAP login (simple bind over LDAPS, group search); LDAP groups → `viewer` / `admin`
- [x] Add/edit cluster form: basic auth, API key, CA, mTLS, verify on/off, test connection
- [x] UI: route guard, HTTP interceptor (401 → login), relative `/api` + dev proxy (no hard-coded IPs)
- [x] CORS restricted; config via env vars
- [x] Clusters page: instant list from config, status loaded per cluster (unreachable cluster only delays its own card)
- [ ] Configurable session length (now fixed 24h) — later
- [ ] pytest for backend, CI on push (lint, test, build)

### Phase 1 — Observe (read-only)
- [ ] Collector with configurable intervals + SSE
- [ ] Fleet overview: all clusters, health, version, node count, key alerts
- [ ] Node tiles (default, tiered by data tier, colored per tier) with filter by role/tier and name search
- [ ] Nodes table view (AG Grid) for sorting by heap, disk, CPU, rates
- [ ] Indexing pressure view: saturation, coordinating/primary/replica split, rejection rate, heap context
- [ ] Thread pools (write/search queues, rejections), circuit breakers
- [ ] Shards: unassigned + reasons (allocation explain), relocations/recoveries
- [ ] Tasks view (list, group by action, long-running first) — read-only
- [ ] Health report + health advisor flags (swap, compressed oops, heap > 31 GB, watermarks, shards per node)
- [ ] Ingest pipeline stats

### Phase 2 — ECK (read-only)
- [ ] Discover `Elasticsearch` resources via the Kubernetes API
- [ ] Auto-register clusters from ECK secrets / CA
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
