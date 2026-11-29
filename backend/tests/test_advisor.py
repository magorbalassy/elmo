# advisor.py: settings parsing, watermarks, each check group, ordering and counts (no Elasticsearch)
import time

import advisor as adv
import ilm_summary

GB = adv.GB


def node(name, **kw):
    n = {"name": name, "roles": ["master", "data_hot"], "compressed_oops": True, "heap_max": 8 * GB, "swap_total": 0,
         "mlockall": False, "heap_init": 8 * GB, "heap_max_config": 8 * GB, "max_file_descriptors": 65535,
         "version": "9.1.0", "jvm_version": "24", "disk_total": 1000 * GB, "disk_free": 500 * GB, "disk_percent": 50.0,
         "heap_percent": 40.0, "write_rejected_rate": 0, "search_rejected_rate": 0, "pressure_rejected_rate": None,
         "breaker_tripped_rate": 0}
    n.update(kw)
    return n


SETTINGS = {
    "persistent": {"cluster": {"routing": {"allocation": {"disk": {"watermark": {"low": "80%"}}}}}},
    "transient": {"indices": {"recovery": {"max_bytes_per_sec": "100mb"}}},
    "defaults": {"cluster": {"max_shards_per_node": "1000", "routing": {"allocation": {"disk": {
        "threshold_enabled": "true",
        "watermark": {"low": "85%", "high": "90%", "flood_stage": "95%", "low.max_headroom": "200GB",
                      "high.max_headroom": "150GB", "flood_stage.max_headroom": "100GB"}}}}}},
}
HEALTH = {"active_shards": 10, "initializing_shards": 0, "unassigned_shards": 0, "number_of_pending_tasks": 0,
          "task_max_waiting_in_queue_millis": 0}


def by_id(result):
    return {c["id"]: c for c in result["checks"]}


def test_parsing():
    s = adv.effective_settings(SETTINGS)
    assert s["cluster.routing.allocation.disk.watermark.low"] == "80%"          # persistent wins
    assert s["cluster.routing.allocation.disk.watermark.low.max_headroom"] == "200GB"
    assert adv.parse_bytes("200GB") == 200 * GB and adv.parse_bytes("-1") is None and adv.parse_bytes("x") is None
    assert adv.required_free("90%", "150GB", 100 * GB) == 10 * GB               # small disk: ratio
    assert adv.required_free("90%", "150GB", 10000 * GB) == 150 * GB            # big disk: headroom caps it
    assert adv.required_free("0.9", "-1", 10000 * GB) == 1000 * GB
    assert adv.required_free("500gb", None, 10000 * GB) == 500 * GB


def test_all_pass():
    nodes = {"nodes": [node("a"), node("b"), node("c")]}
    r = adv.evaluate(nodes, HEALTH, {"all": []}, {"settings": {**SETTINGS, "transient": {}}, "ilm": {},
                     "voting": [], "health_report": {"status": "green", "indicators": {"disk": {"status": "green"}}},
                     "certificates": [], "license": {"license": {"type": "basic", "status": "active"}},
                     "legacy_templates": {".monitoring-es": {"index_patterns": [".monitoring-es-7-*"]}}}, {},
                     snapshots={"policies": [], "slm_mode": "RUNNING"}, indices={"indices": []},
                     jobs={"transforms": [], "ml": [], "ccr": [], "errors": {}, "unlicensed": []})
    assert r["failed"] == 0 and r["unknown"] == 0 and r["health_report_status"] == "green"
    assert all(c["status"] == "pass" for c in r["checks"])


NOW = 1_800_000_000_000   # fixed "now" (ms)
DAY = adv.DAY_MS


def cert(subject, days, path="certs/http.p12", serial="1", alias=None):
    from datetime import datetime, timezone
    expiry = datetime.fromtimestamp((NOW + days * DAY + 3600_000) / 1000, timezone.utc).isoformat().replace("+00:00", "Z")
    return {"path": path, "alias": alias, "subject_dn": subject, "serial_number": serial, "expiry": expiry,
            "has_private_key": True, "issuer": "CN=ca"}


def test_certificates_and_license():
    raw = [cert("CN=http", 20, serial="1"), cert("CN=http", 20, path="certs/other.p12", serial="1"),
           cert("CN=transport", 3, path="certs/transport.p12", serial="2"), cert("CN=ca", 900, serial="3")]
    certs = adv.summarize_certificates(raw, NOW)
    assert [c["subject"] for c in certs] == ["CN=transport", "CN=http", "CN=ca"]          # soonest first, deduplicated
    assert certs[1]["days_left"] == 20 and certs[1]["sources"] == ["certs/http.p12", "certs/other.p12"]
    lic = {"license": {"type": "platinum", "status": "active", "expiry_date_in_millis": NOW + 10 * DAY + 1000}}
    c = by_id(adv.evaluate({"nodes": [node("a")]}, HEALTH, {"all": []},
                           {"settings": SETTINGS, "certificates": raw, "license": lic}, {}, now_ms=NOW))
    assert c["cert_expiry"]["status"] == "fail" and c["cert_expiry"]["severity"] == "critical"   # 3 days left
    assert len(c["cert_expiry"]["items"]) == 2
    assert c["license_expiry"]["status"] == "fail" and c["license_expiry"]["severity"] == "warning"
    r = adv.evaluate({"nodes": [node("a")]}, HEALTH, {"all": []}, {"settings": SETTINGS, "errors": {"certificates": "forbidden"}},
                     {}, now_ms=NOW)
    assert by_id(r)["cert_expiry"]["status"] == "unknown" and "forbidden" in by_id(r)["cert_expiry"]["summary"]
    assert r["certificates"] is None


def test_snapshot_checks():
    policies = [
        {"name": "daily", "failing": True, "last_success_at": NOW - 2 * DAY, "last_failure_details": "repo missing"},
        {"name": "hourly", "failing": False, "last_success_at": NOW - 3600_000, "last_failure_details": None},
        {"name": "new", "failing": False, "last_success_at": None, "last_failure_details": None},
    ]
    c = by_id(adv.evaluate(None, None, None, None, {}, snapshots={"policies": policies, "slm_mode": "STOPPED"}, now_ms=NOW))
    assert c["slm_failing"]["items"] == ["daily: repo missing"]
    assert c["slm_stale"]["items"] == ["daily: last success 48h ago"]
    assert c["slm_stopped"]["status"] == "fail"
    c = by_id(adv.evaluate(None, None, None, None, {"snapshots": "Background polling of this data is off"}))
    assert c["slm_failing"]["status"] == "unknown" and "polling" in c["slm_failing"]["summary"]


def test_findings():
    nodes = {"nodes": [
        node("a", compressed_oops=False, swap_total=GB, heap_init=4 * GB, max_file_descriptors=4096, version="9.0.0"),
        node("b", disk_free=150 * GB, heap_percent=90.0, write_rejected_rate=2.5, breaker_tripped_rate=0.1),  # 85% used
        node("c", disk_free=70 * GB, compressed_oops=None, heap_max=32 * GB, jvm_version="21"),
        node("d", disk_free=10 * GB, mlockall=True, swap_total=GB),                # flood stage; memory locked
    ]}
    shards = {"all": [{"index": "big", "shard": 0, "prirep": "p", "store": 60 * GB},
                      {"index": "big", "shard": 0, "prirep": "r", "store": 60 * GB}]}
    old = int(time.time() * 1000) - 30 * 3600_000
    ilm = ilm_summary.summarize({"indices": {
        "x": {"index": "x", "policy": "p", "phase": "hot", "step": "ERROR", "failed_step": "rollover",
              "step_info": {"reason": "no alias"}},
        "y": {"index": "y", "policy": "p", "phase": "warm", "action": "allocate", "step": "check-allocation",
              "step_time_millis": old, "step_info": {"message": "Waiting for all shard copies to be active"}},
        "z": {"index": "z", "policy": "p", "phase": "hot", "action": "rollover", "step": "check-rollover-ready",
              "step_time_millis": old}}}, {}, {"operation_mode": "STOPPING"}, int(time.time() * 1000))
    report = {"status": "yellow", "indicators": {"disk": {"status": "yellow", "symptom": "low disk",
                                                          "impacts": [{"description": "ingest at risk"}]}}}
    health = {**HEALTH, "active_shards": 3500, "task_max_waiting_in_queue_millis": 45_000}
    r = adv.evaluate(nodes, health, shards, {"settings": SETTINGS, "ilm": ilm, "voting": [{"node_name": "old"}],
                                             "health_report": report}, {})
    c = by_id(r)
    assert c["compressed_oops"]["nodes"] == ["a", "c"]
    assert c["swap"]["nodes"] == ["a"]                                           # d has memory locked
    assert c["heap_xms_xmx"]["nodes"] == ["a"] and c["file_descriptors"]["nodes"] == ["a"]
    assert c["es_versions"]["status"] == "fail" and c["jvm_versions"]["severity"] == "info"
    assert c["disk_low"]["nodes"] == ["b"]                                       # persistent low 80%
    assert c["disk_high"]["nodes"] == ["c"] and c["disk_flood"]["nodes"] == ["d"]
    assert c["shard_capacity"]["status"] == "fail" and c["shard_capacity"]["severity"] == "warning"  # 87.5%
    assert c["large_shards"]["items"] == ["big [0]: 60.0 GB"]
    assert c["ilm_errors"]["items"] == ["x: p / hot / rollover: no alias"] and c["ilm_errors"]["link"] == "ilm"
    assert c["ilm_stopped"]["status"] == "fail" and "STOPPING" in c["ilm_stopped"]["summary"]
    assert c["ilm_stuck"]["items"] ==["y: p / warm / allocate / check-allocation for 30h: Waiting for all shard copies to be active"]
    assert c["masters_even"]["status"] == "fail" and c["masters_few"]["status"] == "pass"
    assert c["transient_settings"]["items"] == ["indices.recovery.max_bytes_per_sec = 100mb"]
    assert c["voting_exclusions"]["items"] == ["old"]
    assert c["heap_high"]["nodes"] == ["b"] and c["rejections"]["nodes"] == ["b"] and c["breaker_trips"]["nodes"] == ["b"]
    assert c["pending_tasks"]["status"] == "fail"
    assert c["es_disk"]["severity"] == "warning" and c["es_disk"]["items"] == ["ingest at risk"]
    assert r["checks"][0]["severity"] == "critical" and r["checks"][0]["status"] == "fail"   # most severe first
    assert r["counts"]["critical"] == 2


def test_shard_capacity_and_unknowns():
    nodes = {"nodes": [node("a"), node("b")]}
    health = {**HEALTH, "active_shards": 1950}
    r = adv.evaluate(nodes, health, None, {"settings": SETTINGS, "errors": {"ilm": "forbidden"}}, {"shards": "timeout"})
    c = by_id(r)
    assert c["shard_capacity"]["status"] == "fail" and c["shard_capacity"]["severity"] == "critical"   # 95%+
    assert c["large_shards"]["status"] == "unknown" and "timeout" in c["large_shards"]["summary"]
    assert c["ilm_errors"]["status"] == "unknown" and "forbidden" in c["ilm_errors"]["summary"]
    assert c["masters_few"]["status"] == "fail"                                  # 2 masters
    r = adv.evaluate(None, None, None, None, {"nodes": "down"})
    assert by_id(r)["nodes"]["status"] == "unknown" and by_id(r)["es_health_report"]["status"] == "unknown"


def test_disk_thresholds_disabled():
    s = {"defaults": {"cluster": {"routing": {"allocation": {"disk": {"threshold_enabled": "false"}}}}}}
    c = by_id(adv.evaluate({"nodes": [node("a")]}, HEALTH, {"all": []}, {"settings": s}, {}))
    assert c["disk_thresholds"]["status"] == "fail"


def test_health_details():
    body = {"indicators": {"disk": {"status": "yellow", "symptom": "s", "impacts": [{"severity": 1, "description": "d",
            "impact_areas": ["ingest"]}], "diagnosis": [{"cause": "c", "action": "a", "help_url": "u",
            "affected_resources": {"nodes": [{"node_id": "n1", "name": "node-1"}], "indices": ["i1"]}}]}}}
    d = adv.summarize_health_details({"disk": body, "ilm": RuntimeError("boom")})
    assert d["ilm"] == {"error": "boom"}
    diag = d["disk"]["diagnosis"][0]
    assert diag["cause"] == "c" and {"type": "nodes", "items": ["node-1"]} in diag["resources"]
    assert {"type": "indices", "items": ["i1"]} in diag["resources"]
