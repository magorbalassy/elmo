# API integration tests against a real Elasticsearch 9 or 8 (ES_URL, e.g. http://127.0.0.1:9200; with security enabled
# also ES_USERNAME / ES_PASSWORD).
# Skipped without ES_URL. The tests run in order and share one app / database (a fresh temp dir per run).
# Covers: legacy JSON import, secret key handling, login / password change, clusters, collector, polling, restart.
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time

import httpx
import pytest

from conftest import BACKEND_DIR

ES_URL = os.environ.get("ES_URL")
ES_AUTH = (os.environ["ES_USERNAME"], os.environ["ES_PASSWORD"]) if os.environ.get("ES_USERNAME") else None
# credentials for adding the test cluster (none when security is disabled)
ES_CREDS = {"username": ES_AUTH[0], "password": ES_AUTH[1]} if ES_AUTH else {}


def es_get(path, **params):
    """Direct call to the test Elasticsearch (to compare with what Elmo shows)."""
    return httpx.get(f"{ES_URL}{path}", params=params, auth=ES_AUTH, timeout=30).json()
DEAD_URL = "http://10.255.255.1:9200"  # unroutable -> timeout

pytestmark = pytest.mark.skipif(not ES_URL, reason="ES_URL not set (needs a running Elasticsearch 9 or 8)")


def old_hash(password):
    return hashlib.sha256(f"my-secret-key:{password}".encode()).hexdigest()


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """Fresh working dir with legacy JSON files, then the backend imported with a test secret key."""
    workdir = tmp_path_factory.mktemp("elmo")
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(workdir)
        mp.setenv("ELMO_SECRET_KEY", "test-secret-key-123")
        mp.delenv("ELMO_DEV", raising=False)
        mp.setenv("ELMO_DB_PATH", str(workdir / "elmo.db"))
        with open("users.json", "w") as f:
            json.dump([
                {"username": "admin", "name": "Administrator", "groups": ["admin"], "disabled": False,
                 "password_hash": old_hash("admin")},
                {"username": "bob", "name": "Bob", "groups": ["viewer"], "disabled": False,
                 "password_hash": old_hash("bobpw")},
            ], f)
        with open("cluster_configs.json", "w") as f:
            json.dump([{"cluster_uuid": "dead-uuid", "name": "dead", "url": DEAD_URL, "username": "u",
                        "password": "plainsecret", "verify_certs": False}], f)
        for name in ("config", "database", "elmo"):
            sys.modules.pop(name, None)
        import elmo
        yield elmo


@pytest.fixture(scope="module")
def client(app):
    from fastapi.testclient import TestClient
    t0 = time.time()
    with TestClient(app.app) as c:
        c.startup_seconds = time.time() - t0
        yield c


@pytest.fixture(scope="module")
def state():
    return {}


def db(sql, *args):
    con = sqlite3.connect("elmo.db")
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def test_secret_key_required():
    env = {k: v for k, v in os.environ.items() if k not in ("ELMO_SECRET_KEY", "ELMO_DEV")}
    p = subprocess.run([sys.executable, "-c", "import config"], env=env, cwd=BACKEND_DIR, capture_output=True, text=True)
    assert p.returncode != 0 and "ELMO_SECRET_KEY" in p.stderr
    p = subprocess.run([sys.executable, "-c", "import config"], env={**env, "ELMO_DEV": "1"}, cwd=BACKEND_DIR,
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-200:]


def test_legacy_import_encrypts_cluster_password(app):
    pw = db("SELECT password FROM clusters WHERE cluster_uuid = 'dead-uuid'")[0][0]
    assert pw.startswith("enc:v1:") and "plainsecret" not in pw
    assert app.cluster_store.get("dead-uuid").password == "plainsecret"


def test_startup_does_not_contact_clusters(client):
    assert client.startup_seconds < 2
    assert client.get("/api/clusters").status_code == 401  # no token


def test_legacy_password_hash_upgraded(client):
    assert client.post("/api/login", json={"username": "bob", "password": "bobpw"}).json()["success"]
    assert db("SELECT password_hash FROM users WHERE username='bob'")[0][0].startswith("$2")
    r = client.post("/api/login", json={"username": "bob", "password": "bobpw"}).json()
    assert r["success"] and not r["user"]["must_change_password"]
    assert client.post("/api/login", json={"username": "bob", "password": "wrong"}).json()["success"] is False


def test_default_admin_must_change_password(client, state):
    r = client.post("/api/login", json={"username": "admin", "password": "admin"}).json()
    assert r["success"] and r["user"]["must_change_password"]
    h = state["h"] = {"Authorization": f"Bearer {r['token']}"}
    state["token"] = r["token"]
    assert client.get("/api/clusters", headers=h).status_code == 403
    me = client.get("/api/me", headers=h)
    assert me.status_code == 200 and me.json()["data"]["must_change_password"]

    def change(current, new):
        return client.post("/api/me/password", json={"current_password": current, "new_password": new}, headers=h).json()
    assert change("admin", "short")["success"] is False
    assert change("wrong", "NewAdminPw1")["success"] is False
    r = change("admin", "NewAdminPw1")
    assert r["success"] and not r["data"]["must_change_password"]
    assert client.post("/api/login", json={"username": "admin", "password": "admin"}).json()["success"] is False


def test_session_stored_as_hash(state):
    hashes = [row[0] for row in db("SELECT token_hash FROM sessions")]
    assert state["token"] not in hashes and hashlib.sha256(state["token"].encode()).hexdigest() in hashes


def test_add_cluster(client, state):
    h = state["h"]
    # at least one shard for the per-node shards (fresh test clusters have no indices); created before the cluster
    # is added, so the first shards / indices samples have it
    httpx.put(f"{ES_URL}/elmo-test-shards", params={"wait_for_active_shards": 1},
              json={"settings": {"number_of_replicas": 0}}, auth=ES_AUTH, timeout=60)  # 400 when it exists already
    r = client.post("/api/clusters", json={"name": "bad", "url": "http://127.0.0.1:1", "verify_certs": False}, headers=h)
    assert r.json()["success"] is False
    if ES_AUTH:
        body = client.post("/api/clusters", json={"name": "test9", "url": ES_URL, "verify_certs": False, **ES_CREDS},
                           headers=h).json()
    else:
        body = client.post("/api/clusters", json={"name": "test9", "url": ES_URL, "verify_certs": False,
                                                  "api_key": "dummy-key"}, headers=h).json()
        if not body["success"]:  # ES with security enabled rejects the dummy key: add without credentials
            body = client.post("/api/clusters", json={"name": "test9", "url": ES_URL, "verify_certs": False}, headers=h).json()
    assert body["success"], body
    state["uuid"] = body["data"]["cluster_uuid"]
    r = client.post("/api/clusters", json={"name": "dup", "url": ES_URL, "verify_certs": False, **ES_CREDS}, headers=h)
    assert r.json()["success"] is False


def test_secrets_stored_encrypted(state):
    (key,) = db("SELECT api_key FROM clusters WHERE cluster_uuid = ?", state["uuid"])[0]
    assert not key or key.startswith("enc:v1:")


def test_clusters_list_is_instant(client, state):
    t = time.time()
    r = client.get("/api/clusters", headers=state["h"])
    names = {x["name"] for x in r.json()["data"]["clusters"]}
    assert {"test9", "dead"} <= names and time.time() - t < 1


def test_cluster_status(client, state):
    st = client.get(f"/api/clusters/{state['uuid']}/status", headers=state["h"]).json()["data"]
    assert st["status"] == "connected" and st["version"] == es_get("/")["version"]["number"] and st["health"] in ("green", "yellow")
    t = time.time()
    st = client.get("/api/clusters/dead-uuid/status", headers=state["h"]).json()["data"]
    assert st["status"] == "error" and time.time() - t < 7  # single attempt, 5s
    assert client.get("/api/clusters/nope/status", headers=state["h"]).json()["success"] is False


def test_info_health_raw_stats(client, state):
    h, uuid = state["h"], state["uuid"]
    assert "health" in client.get(f"/api/clusters/{uuid}/info", headers=h).json()["data"]
    assert client.get(f"/api/clusters/{uuid}/health", headers=h).json()["data"]["status"] in ("green", "yellow")
    nodes = client.get(f"/api/clusters/{uuid}/nodes/stats?metric=indexing_pressure,jvm", headers=h).json()["data"]["nodes"]
    n = next(iter(nodes.values()))
    assert "indexing_pressure" in n and "jvm" in n
    assert client.get(f"/api/clusters/{uuid}/nodes/jvm", headers=h).json()["data"]["nodes"]


def test_nodes_summary(client, state):
    r = client.get(f"/api/clusters/{state['uuid']}/nodes/summary", headers=state["h"])
    d = r.json()["data"]
    n = d["nodes"][0]
    assert len(d["nodes"]) == 1 and d["health"]["status"] in ("green", "yellow")
    assert n["group"] == "hot" and n["master"] is True and "m" in n["role_letters"] and "h" in n["role_letters"]
    assert n["ip"] and ":" not in n["ip"]
    assert all(0 <= n[k] <= 100 for k in ("heap_percent", "disk_percent", "mem_percent"))
    assert n["compressed_oops"] in (True, False)
    assert n["mem_source"] in ("host", "container") and n["mem_total"] > 0
    assert set(d["flags"]) == {"swap_on", "compressed_oops_off", "compressed_oops_unknown"}
    assert len(r.text) < 5000  # filter_path keeps it compact
    assert d["poll_interval"] == 10 and d["collected_at"]
    assert n["version"] == es_get("/")["version"]["number"] and isinstance(n["cpu_cores"], int) and isinstance(n["uptime_ms"], int)
    assert isinstance(n["write_queue"], int) and isinstance(n["pressure_percent"], (int, float))
    assert n["index_rate"] is None  # first sample
    assert isinstance(d["totals"]["heap_percent"], (int, float)) and isinstance(d["totals"]["disk_total"], int)
    state["collected_at"] = d["collected_at"]


def test_nodes_summary_cache_refresh_and_rates(client, state):
    h, uuid = state["h"], state["uuid"]
    assert client.get(f"/api/clusters/{uuid}/nodes/summary", headers=h).json()["data"]["collected_at"] == state["collected_at"]
    time.sleep(5.2)  # manual refresh: at most every 5s
    d = client.get(f"/api/clusters/{uuid}/nodes/summary?refresh=true", headers=h).json()["data"]
    assert d["collected_at"] > state["collected_at"]
    n = d["nodes"][0]
    for key in ("index_rate", "search_rate", "write_rejected_rate", "search_rejected_rate", "pressure_rejected_rate",
                "gc_old_rate", "gc_old_time_rate"):
        assert isinstance(n[key], (int, float)), key
    assert isinstance(d["totals"]["index_rate"], (int, float))


def test_polling_intervals(client, state):
    h, uuid = state["h"], state["uuid"]
    url = f"/api/clusters/{uuid}/polling"
    d = client.get(url, headers=h).json()["data"]
    assert d["intervals"] == {"nodes": 10, "pressure": 10, "performance": 10, "health": 30, "shards": 30,
                              "indices": 30, "index_stats": 30, "tasks": 30, "pending_tasks": 30, "settings": 300,
                              "advisor": 300, "ingest": 30, "snapshots": 1800}
    assert d["auto"] == d["auto_types"] == ["index_stats", "indices", "shards"] and d["shard_count"] < 2000
    assert d["all"] is True and all(d["enabled"].values()) and d["status"]["health"]["polled"] is True
    r = client.put(url, json={"intervals": {"nodes": 5, "tasks": 120}}, headers=h).json()
    assert r["success"] and r["data"]["intervals"]["nodes"] == 5 and r["data"]["intervals"]["health"] == 30
    nodes = client.get(f"/api/clusters/{uuid}/nodes/summary", headers=h).json()["data"]
    assert nodes["poll_interval"] == 5 and nodes["polled"] is True and nodes["next_in"] >= 2
    r = client.put(url, json={"intervals": {"shards": 300}}, headers=h).json()["data"]
    assert r["intervals"]["shards"] == 300 and "shards" not in r["auto"]
    r = client.put(url, json={"intervals": {"shards": None}}, headers=h).json()["data"]
    assert r["intervals"]["shards"] == 30 and "shards" in r["auto"]
    for bad in ({"intervals": {"bogus": 5}}, {"intervals": {"nodes": 99999}}, {"intervals": {"nodes": 0}},
                {"intervals": {"nodes": None}}, {"enabled": {"bogus": False}}, {"enabled": {"bogus": False}, "intervals": {"nodes": 7}}):
        assert client.put(url, json=bad, headers=h).json()["success"] is False
    assert client.get(url, headers=h).json()["data"]["intervals"]["nodes"] == 5   # nothing stored from a bad request
    assert client.get("/api/clusters/nope/polling", headers=h).json()["success"] is False


def test_polling_off(client, state):
    h, uuid = state["h"], state["uuid"]
    url = f"/api/clusters/{uuid}/polling"
    r = client.put(url, json={"enabled": {"settings": False}}, headers=h).json()["data"]
    assert r["enabled"]["settings"] is False and r["status"]["settings"]["polled"] is False
    sd = client.get(f"/api/clusters/{uuid}/settings", headers=h).json()
    if sd["success"]:   # cached from before it was turned off
        assert sd["data"]["polled"] is False and sd["data"]["next_in"] == 30
    else:
        assert "off" in sd["error"]
    time.sleep(5.2)  # manual refresh: at most every 5s
    sd = client.get(f"/api/clusters/{uuid}/settings?refresh=true", headers=h).json()["data"]
    assert "persistent" in sd and sd["polled"] is False
    r = client.put(url, json={"all": False, "enabled": {"settings": True}}, headers=h).json()["data"]
    assert r["all"] is False and r["status"]["health"]["polled"] is False and r["enabled"]["settings"] is True
    r = client.put(url, json={"all": True}, headers=h).json()["data"]
    assert r["all"] is True and r["status"]["settings"]["polled"] is True
    bob = client.post("/api/login", json={"username": "bob", "password": "bobpw"}).json()["token"]
    hb = {"Authorization": f"Bearer {bob}"}
    assert client.get(url, headers=hb).json()["success"]                       # viewers see it
    assert client.put(url, json={"all": False}, headers=hb).status_code == 403  # admins change it


def test_collected_data_types(client, state):
    h, uuid = state["h"], state["uuid"]
    pd = client.get(f"/api/clusters/{uuid}/nodes/pressure", params={"metrics": "percent,bogus"}, headers=h).json()["data"]
    pn = pd["nodes"][0]
    assert pd["tiers_all"] and pd["tiers_all"][0]["nodes"] >= 1 and set(pd["history"]["series"]) == {"percent"}
    assert pn["can_index"] is True and pn["limit"] > 0 and pn["percent"] is not None and pn["heap_percent"] > 0
    # background polling: a rate once a second sample exists
    assert pn["rejections_rate"] in (None, 0) and pn["rejections_total"] == 0
    sd = client.get(f"/api/clusters/{uuid}/shards", headers=h).json()["data"]
    assert isinstance(sd["total"], int) and "problems" in sd and isinstance(sd["recoveries"], list)
    assert "by_node" not in sd and "all" not in sd
    node = next(iter(sd["per_node"]))
    ns = client.get(f"/api/clusters/{uuid}/shards", params={"node": node}, headers=h).json()["data"]
    assert ns["node"] == node and ns["total"] == len(ns["shards"]) > 0 and isinstance(ns["shards"][0]["store"], int)
    sl = client.get(f"/api/clusters/{uuid}/shards/list", params={"search": "elmo-test-sh", "limit": 5}, headers=h).json()["data"]
    assert sl["matching"] == 1 and sl["shards"][0]["index"] == "elmo-test-shards" and sl["nodes"] == [node]
    ex = client.get(f"/api/clusters/{uuid}/shards/explain",
                    params={"index": "elmo-test-shards", "shard": 0, "primary": True, "node": node}, headers=h).json()
    assert ex["success"] and ex["data"]["current_state"] == "started" and ex["data"]["current_node"] == node
    bad = client.get(f"/api/clusters/{uuid}/shards/explain", params={"index": "nope", "shard": 0}, headers=h).json()
    assert bad["success"] is False and bad["error"]

    ix = client.get(f"/api/clusters/{uuid}/indices", params={"search": "elmo-test-sh", "rates": True}, headers=h).json()["data"]
    row = ix["rows"][0]
    assert ix["matching"] == 1 and ix["rates"] and row["index"] == "elmo-test-shards" and row["kind"] == "index"
    assert row["pri"] == 1 and isinstance(row["store"], int) and "index_rate" in row and ix["poll_interval"] == 30
    assert client.get(f"/api/clusters/{uuid}/indices", params={"view": "bogus"}, headers=h).status_code == 422
    dt = client.get(f"/api/clusters/{uuid}/indices/elmo-test-shards/detail", headers=h).json()["data"]
    assert dt["key_settings"]["index.number_of_replicas"] == "0" and dt["row"]["index"] == "elmo-test-shards"
    assert dt["ilm"].get("managed") is False and dt["shards"][0]["prirep"] == "p"
    assert client.get(f"/api/clusters/{uuid}/indices/nope/detail", headers=h).json()["data"]["errors"]


def test_advisor(client, state):
    h, uuid = state["h"], state["uuid"]
    d = client.get(f"/api/clusters/{uuid}/advisor", headers=h).json()["data"]
    checks = {c["id"]: c for c in d["checks"]}
    assert d["total"] == len(d["checks"]) > 20 and d["poll_interval"] == 300 and d["health_report_status"]
    settings = es_get("/_cluster/settings", include_defaults="true", flat_settings="true")
    disk_off = any(part.get("cluster.routing.allocation.disk.threshold_enabled") == "false" for part in settings.values())
    assert checks["disk_thresholds"]["status"] == ("fail" if disk_off else "pass")  # fails with thresholds disabled
    assert checks["masters_few"]["status"] == "fail" and checks["es_master_is_stable"]["status"] == "pass"
    assert checks["ilm_errors"]["status"] == "pass" and checks["voting_exclusions"]["status"] == "pass"
    assert d["checks"][0]["status"] != "pass"                       # problems first
    det = client.get(f"/api/clusters/{uuid}/advisor/health_details", headers=h).json()
    assert det["success"] and isinstance(det["data"]["indicators"], dict)
    ilm = client.get(f"/api/clusters/{uuid}/ilm", headers=h).json()["data"]
    assert ilm["operation_mode"] == "RUNNING" and ilm["managed"] == len(ilm["indices"]) and ilm["poll_interval"] == 300
    assert any(p["name"] for p in ilm["policies"]) and checks["ilm_stuck"]["link"] == "ilm"


def test_ingest(client, state):
    h, uuid = state["h"], state["uuid"]
    d = client.get(f"/api/clusters/{uuid}/ingest", params={"metrics": "docs_rate,latency_ms,bogus"}, headers=h).json()
    assert d["success"], d
    d = d["data"]
    assert d["poll_interval"] == 30 and d["node_count"] >= 1 and "by_pipeline" not in d and d["pipelines"]
    assert set(d["history"]["series"]) == {"docs_rate", "latency_ms"} and isinstance(d["total"]["count"], int)
    name = d["pipelines"][0]["name"]
    det = client.get(f"/api/clusters/{uuid}/ingest/pipelines/{name}", headers=h).json()
    assert det["success"] and det["data"]["name"] == name and det["data"]["pipeline"]["name"] == name
    assert det["data"]["processors"] and det["data"]["processors"][0]["position"] == 1
    missing = client.get(f"/api/clusters/{uuid}/ingest/pipelines/no-such-pipeline", headers=h).json()
    assert missing["success"] and missing["data"]["processors"] == [] and missing["data"]["pipeline"] is None


def test_hot_threads(client, state):
    h, uuid = state["h"], state["uuid"]
    node_id = next(iter(client.get(f"/api/clusters/{uuid}/performance", headers=h).json()["data"]["nodes"]))
    d = client.get(f"/api/clusters/{uuid}/nodes/{node_id}/hot_threads", headers=h).json()
    assert d["success"] and "Hot threads" in d["data"]["text"]
    assert client.get(f"/api/clusters/{uuid}/nodes/{node_id}/hot_threads", params={"threads": 0}, headers=h).status_code == 422
    d = client.get(f"/api/clusters/{uuid}/hot_threads", headers=h).json()
    assert d["success"] and node_id in [n["id"] for n in d["data"]["nodes"]]
    d = client.get(f"/api/clusters/{uuid}/hot_threads", params={"nodes": node_id}, headers=h).json()
    assert d["success"] and [n["id"] for n in d["data"]["nodes"]] == [node_id]


def test_performance(client, state):
    h, uuid = state["h"], state["uuid"]
    url = f"/api/clusters/{uuid}/performance"
    d = client.get(url, params={"metrics": "index_rate,tp.write.queue"}, headers=h).json()["data"]
    m = next(iter(d["nodes"].values()))["metrics"]
    assert "tp.write.queue" in d["keys"] and m["heap_percent"] > 0 and d["poll_interval"] == 10
    first = d["history"]["timestamps"]   # polled in the background: one or more samples already
    assert len(first) >= 1 and set(next(iter(d["history"]["series"]["tp.write.queue"].values()))) == {0}
    time.sleep(5.2)  # manual refresh: at most every 5s
    d = client.get(url, params={"refresh": True, "metrics": "index_rate", "since": first[-1]}, headers=h).json()["data"]
    m = next(iter(d["nodes"].values()))["metrics"]
    assert isinstance(m["index_rate"], (int, float)) and isinstance(m["query_rate"], (int, float))
    assert 1 <= len(d["history"]["timestamps"]) <= 2  # only new samples (refresh + maybe one background)
    assert client.get(url, headers=h).json()["data"]["history"] is None  # no metrics requested
    node_id = next(iter(d["nodes"]))
    d = client.get(url, params={"node": node_id, "metrics": "heap_percent"}, headers=h).json()["data"]
    assert list(d["nodes"]) == [node_id] and list(d["history"]["series"]["heap_percent"]) == [node_id]
    assert client.get(url, params={"node": "nope"}, headers=h).json()["data"]["nodes"] == {}


def test_tasks(client, state):
    h, uuid = state["h"], state["uuid"]
    td = client.get(f"/api/clusters/{uuid}/tasks", headers=h).json()["data"]
    assert td["top_level"] >= 1 and td["tasks"] and td["poll_interval"] == 120 and td["limit"] == 100
    t = td["tasks"][0]
    assert t["node_name"] and t["action"] and "description" in t and "child_count" in t
    action = t["action"]
    td = client.get(f"/api/clusters/{uuid}/tasks", params={"limit": 1, "include": action}, headers=h).json()["data"]
    assert len(td["tasks"]) == 1 and all(x["action"] == action for x in td["tasks"])
    td = client.get(f"/api/clusters/{uuid}/tasks", params={"exclude": action, "hide_persistent": True}, headers=h).json()["data"]
    assert all(x["action"] != action and not x["action"].endswith("[c]") for x in td["tasks"]) and "persistent" in td
    assert client.get(f"/api/clusters/{uuid}/tasks", params={"limit": 0}, headers=h).status_code == 422


def test_dead_cluster_errors_are_cached(client, state):
    h = state["h"]
    t = time.time()
    assert client.get("/api/clusters/dead-uuid/nodes/summary", headers=h).json()["success"] is False
    assert time.time() - t < 12  # single attempt, 10s
    t = time.time()
    assert client.get("/api/clusters/dead-uuid/nodes/summary", headers=h).json()["success"] is False
    assert client.get("/api/clusters/dead-uuid/health", headers=h).json()["success"] is False
    assert time.time() - t < 1  # no new attempt within the interval


def test_delete_cluster_removes_polling(client, state):
    h = state["h"]
    client.put("/api/clusters/dead-uuid/polling", json={"intervals": {"nodes": 60}, "enabled": {"tasks": False}}, headers=h)
    assert db("SELECT 1 FROM poll_enabled WHERE cluster_uuid = 'dead-uuid'")
    assert client.delete("/api/clusters/dead-uuid", headers=h).json()["success"]
    assert not db("SELECT 1 FROM poll_intervals WHERE cluster_uuid = 'dead-uuid'")
    assert not db("SELECT 1 FROM poll_enabled WHERE cluster_uuid = 'dead-uuid'")


def test_history_settings_admin_only(client, state):
    h_admin = state["h"]

    # Admin can get history settings
    r = client.get("/api/history/settings", headers=h_admin)
    assert r.status_code == 200
    data = r.json()["data"]
    assert "defaults" in data and "clusters" in data and "limits" in data
    assert data["defaults"]["full_hours"] == 24

    # Non-admin cannot
    viewer_token = client.post("/api/login", json={"username": "bob", "password": "bobpw"}).json()["token"]
    r = client.get("/api/history/settings", headers={"Authorization": f"Bearer {viewer_token}"})
    assert r.status_code == 403


def test_history_settings_put_admin_only(client, state):
    h = state["h"]
    uuid = state["uuid"]

    # Admin can set
    r = client.put(f"/api/history/settings/{uuid}", json={"compress": False}, headers=h)
    assert r.status_code == 200
    assert r.json()["data"]["compress"] is False

    # Non-admin cannot
    viewer_token = client.post("/api/login", json={"username": "bob", "password": "bobpw"}).json()["token"]
    r = client.put(f"/api/history/settings/{uuid}", json={"compress": True},
                   headers={"Authorization": f"Bearer {viewer_token}"})
    assert r.status_code == 403


def test_history_settings_validates_values(client, state):
    h = state["h"]
    uuid = state["uuid"]

    # Valid values
    r = client.put(f"/api/history/settings/{uuid}",
                   json={"full_hours": 2, "minute_hours": 10}, headers=h)
    assert r.json()["success"]

    # Invalid: full_hours too low
    r = client.put(f"/api/history/settings/{uuid}", json={"full_hours": 0}, headers=h)
    assert r.json()["success"] is False and "full_hours" in r.json()["error"]

    # Invalid: compress not boolean
    r = client.put(f"/api/history/settings/{uuid}", json={"compress": "yes"}, headers=h)
    assert r.json()["success"] is False and "compress" in r.json()["error"]

    # Invalid: minute_hours too high
    r = client.put(f"/api/history/settings/{uuid}", json={"minute_hours": 999999}, headers=h)
    assert r.json()["success"] is False and "minute_hours" in r.json()["error"]


def test_history_settings_nonexistent_cluster(client, state):
    h = state["h"]

    # Cluster not found
    r = client.put("/api/history/settings/nonexistent-uuid", json={"compress": False}, headers=h)
    assert r.json()["success"] is False and "not found" in r.json()["error"].lower()


def test_history_range_includes_retention(client, state):
    h = state["h"]
    uuid = state["uuid"]

    r = client.get(f"/api/clusters/{uuid}/history", headers=h)
    assert r.status_code == 200
    data = r.json()["data"]
    assert "retention" in data and "settings" in data
    assert isinstance(data["retention"][0], int)  # resolution 0: seconds
    assert isinstance(data["retention"][60], int)  # resolution 60: seconds
    assert isinstance(data["retention"][300], int)  # resolution 300: seconds


def test_no_cors_headers_by_default(client):
    r = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_restart_keeps_data(app, client, state):
    from fastapi.testclient import TestClient
    import database
    database.init_db()
    with TestClient(app.app) as c:
        h = state["h"]
        r = c.get("/api/clusters", headers=h)
        names = [x["name"] for x in r.json()["data"]["clusters"]]
        assert r.status_code == 200 and "test9" in names and "dead" not in names  # not re-imported
        assert c.delete(f"/api/clusters/{state['uuid']}", headers=h).json()["success"]
        assert c.post("/api/logout", headers=h).json()["success"]
        assert c.get("/api/me", headers=h).status_code == 401
