from k8s_discovery import api_key_id, service_url, summarize


def test_api_key_id():
    assert api_key_id("aWQ6a2V5") == "id"  # base64 of "id:key"
    assert api_key_id("not base64!") is None and api_key_id("aWQ=") is None  # "id" without a secret


def resource(**spec):
    return {
        "metadata": {"name": "logs", "namespace": "prod", "creationTimestamp": "2026-11-01T10:00:00Z"},
        "spec": {"version": "9.1.0", "nodeSets": [{"name": "hot", "count": 3}, {"name": "cold", "count": 2}], **spec},
        "status": {"health": "green", "phase": "Ready", "version": "9.1.0", "availableNodes": 5},
    }


def test_service_url():
    assert service_url(resource()) == "https://logs-es-http.prod.svc:9200"
    no_tls = resource(http={"tls": {"selfSignedCertificate": {"disabled": True}}})
    assert service_url(no_tls) == "http://logs-es-http.prod.svc:9200"


def test_summarize():
    c = summarize(resource())
    assert (c["namespace"], c["name"], c["version"], c["health"], c["phase"]) == ("prod", "logs", "9.1.0", "green", "Ready")
    assert c["nodes"] == 5 and c["available_nodes"] == 5 and [n["name"] for n in c["node_sets"]] == ["hot", "cold"]
    # Just created: no status yet
    new = resource()
    del new["status"]
    c = summarize(new)
    assert c["health"] == "unknown" and c["version"] == "9.1.0" and c["available_nodes"] == 0
