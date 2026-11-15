import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch.exceptions import AuthenticationException, NotFoundError

from es_http import ElasticCluster8, HttpCluster, _error, _path, _query


def test_query_and_path():
    assert _query(None) == "" and _query({"a": None}) == ""
    assert _query({"format": "json", "local": True, "verbose": False}) == "?format=json&local=true&verbose=false"
    assert _query({"filter_path": ["nodes.*.name", r"a\.b"]}) == "?filter_path=nodes.*.name,a%5C.b"
    assert _query({"h": "index,shard"}) == "?h=index,shard"
    assert _path("*,.*") == "*,.*" and _path("my index/x") == "my%20index%2Fx"


def test_errors_like_official_client():
    meta = lambda status: ApiResponseMeta(status, "1.1", HttpHeaders(), 0.0, NodeConfig("http", "h", 9200))  # noqa: E731
    e = _error(meta(404), {"error": {"type": "index_not_found_exception", "root_cause": [{"reason": "no such index"}]}})
    assert isinstance(e, NotFoundError) and e.message == "index_not_found_exception"
    assert isinstance(_error(meta(401), {"error": "x"}), AuthenticationException)


def test_client_config():
    c = ElasticCluster8("https://es:9243/", api_key=("id", "key"), verify_certs=False)
    node = c.transport.node_pool.all()[0].config
    assert c.url == "https://es:9243" and node.port == 9243 and node.ssl_context is not None
    assert node.headers["authorization"] == "ApiKey aWQ6a2V5"
    node = HttpCluster("http://es:9200", username="u", password="p").transport.node_pool.all()[0].config
    assert node.port == 9200 and node.headers["authorization"] == "Basic dTpw" and node.ssl_context is None
    with pytest.raises(ValueError):  # like the official client: http needs a port
        HttpCluster("http://es")
