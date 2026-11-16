import pytest

from k8s_discovery import (api_key_id, check_context, kubeconfig_contexts, parse_kubeconfig, service_url, summarize,
                           token_kubeconfig)

KUBECONFIG = """
apiVersion: v1
kind: Config
current-context: k3s
clusters:
- name: k3s
  cluster: {server: "https://192.0.2.5:6443", certificate-authority-data: Q0E=}
- name: eks
  cluster: {server: "https://eks.example.com"}
users:
- name: admin
  user: {client-certificate-data: Q0VSVA==, client-key-data: S0VZ}
- name: reader
  user: {token: abc}
- name: aws
  user: {exec: {command: aws, args: [eks, get-token]}}
contexts:
- name: k3s
  context: {cluster: k3s, user: admin}
- name: k3s-reader
  context: {cluster: k3s, user: reader}
- name: eks
  context: {cluster: eks, user: aws}
"""


def test_kubeconfig_contexts():
    cfg = parse_kubeconfig(KUBECONFIG)
    ctx = {c["name"]: c for c in kubeconfig_contexts(cfg)}
    assert ctx["k3s"]["server"] == "https://192.0.2.5:6443" and ctx["k3s"]["supported"]
    assert ctx["k3s-reader"]["supported"] and not ctx["eks"]["supported"]  # exec plugins would run programs
    assert check_context(cfg, None) == "k3s" and check_context(cfg, "k3s-reader") == "k3s-reader"
    with pytest.raises(ValueError, match="only token"):
        check_context(cfg, "eks")
    with pytest.raises(ValueError, match="not found"):
        check_context(cfg, "nope")
    with pytest.raises(ValueError):
        parse_kubeconfig("just: text")
    with pytest.raises(ValueError):
        parse_kubeconfig("a: [unclosed")


def test_token_kubeconfig():
    cfg = token_kubeconfig("https://k8s:6443", "tok", "-----BEGIN CERTIFICATE-----", True)
    assert check_context(cfg, None) == "elmo"
    assert cfg["clusters"][0]["cluster"]["certificate-authority-data"] and cfg["users"][0]["user"] == {"token": "tok"}
    assert token_kubeconfig("https://k8s:6443", "tok", "CA", False)["clusters"][0]["cluster"] == {
        "server": "https://k8s:6443", "insecure-skip-tls-verify": True}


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
