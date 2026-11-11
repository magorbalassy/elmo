# index_summary.py: data streams / system flags, rates, filters, grouping, detail (no Elasticsearch)
import index_summary as ix


def cat(name, health="green", store="100", docs="10", created="1"):
    return {"index": name, "health": health, "status": "open", "pri": "1", "rep": "1", "docs.count": docs,
            "docs.deleted": "0", "store.size": store, "pri.store.size": store, "creation.date": created}


CAT = [
    cat(".ds-logs-a-000001", store="500", created="1"),
    cat(".ds-logs-a-000002", health="yellow", store="200", created="2"),
    cat(".ds-ilm-history-000001", store="50"),
    cat(".kibana_1", store="80"),
    cat("plain", health="red", store="300", docs=None),
]
STREAMS = {"data_streams": [
    {"name": "logs-a", "indices": [{"index_name": ".ds-logs-a-000001"}, {"index_name": ".ds-logs-a-000002"}],
     "hidden": False, "system": False, "status": "YELLOW", "template": "logs", "ilm_policy": "logs"},
    {"name": "ilm-history", "indices": [{"index_name": ".ds-ilm-history-000001"}], "hidden": True, "system": False},
]}


def test_summarize_indices():
    s = ix.summarize_indices(CAT, STREAMS)
    rows = {i["index"]: i for i in s["indices"]}
    assert rows[".ds-logs-a-000002"]["is_write"] and not rows[".ds-logs-a-000001"]["is_write"]
    assert rows[".ds-logs-a-000001"]["data_stream"] == "logs-a" and not rows[".ds-logs-a-000001"]["system"]
    assert rows[".ds-ilm-history-000001"]["system"] and rows[".kibana_1"]["system"] and not rows["plain"]["system"]
    assert rows["plain"]["docs"] is None and rows["plain"]["store"] == 300
    assert (s["total"], s["data_streams"], s["system"]) == (5, 2, 2)
    assert s["health"] == {"green": 3, "red": 1, "yellow": 1} and s["streams"]["logs-a"]["status"] == "yellow"


def test_index_rates():
    one = {"indices": {"a": {"primaries": {"indexing": {"index_total": 100}}, "total": {"search": {"query_total": 10}}}}}
    first = ix.summarize_index_stats(one, 1000.0, None)
    assert first["rates"]["a"] == {"index_rate": None, "search_rate": None}
    two = {"indices": {
        "a": {"primaries": {"indexing": {"index_total": 300}}, "total": {"search": {"query_total": 5}}},
        "b": {"primaries": {"indexing": {"index_total": 1}}, "total": {"search": {"query_total": 1}}}}}
    r = ix.summarize_index_stats(two, 1010.0, first["counters"])["rates"]
    assert r["a"] == {"index_rate": 20.0, "search_rate": None}   # search counter went down: no rate
    assert r["b"] == {"index_rate": None, "search_rate": None}   # new index


def test_index_list_filters_and_views():
    s = ix.summarize_indices(CAT, STREAMS)
    flat = ix.index_list(s, None, 10)
    assert [r["index"] for r in flat["rows"]] == [".ds-logs-a-000001", "plain", ".ds-logs-a-000002"]  # system hidden
    assert flat["rates"] is False and "index_rate" not in flat["rows"][0]
    assert ix.index_list(s, None, 10, hide_system=False)["matching"] == 5
    assert [r["index"] for r in ix.index_list(s, None, 10, write_only=True)["rows"]] == ["plain", ".ds-logs-a-000002"]
    assert ix.index_list(s, None, 10, health="red")["rows"][0]["index"] == "plain"
    assert ix.index_list(s, None, 10, search="LOGS-A")["matching"] == 2     # data stream name matches
    assert ix.index_list(s, None, 1)["rows"][0]["index"] == ".ds-logs-a-000001" and ix.index_list(s, None, 1)["matching"] == 3

    rates = {".ds-logs-a-000001": {"index_rate": None, "search_rate": 1.0},
             ".ds-logs-a-000002": {"index_rate": 50.0, "search_rate": 2.0}, "plain": {"index_rate": 5.0}}
    g = ix.index_list(s, rates, 10, view="streams", sort="index_rate")
    assert [r["index"] for r in g["rows"]] == ["logs-a", "plain"]
    ds = g["rows"][0]
    assert (ds["kind"], ds["backing"], ds["store"], ds["health"], ds["index_rate"], ds["search_rate"]) == \
        ("stream", 2, 700, "yellow", 50.0, 3.0)
    assert [c["index"] for c in ds["children"]] == [".ds-logs-a-000002", ".ds-logs-a-000001"]  # newest first
    assert ix.index_list(s, rates, 10, view="streams", write_only=True)["rows"][1]["backing"] == 1


def test_index_detail():
    s = ix.summarize_indices(CAT, STREAMS)
    shards = {"all": [{"index": "plain", "shard": 0, "prirep": "r"}, {"index": "plain", "shard": 0, "prirep": "p"},
                      {"index": "other", "shard": 0, "prirep": "p"}]}
    raw = {
        "settings": {"plain": {"settings": {"index.number_of_shards": "1", "index.uuid": "x"}}},
        "aliases": {"plain": {"aliases": {"al": {"is_write_index": True, "other": 1}}}},
        "ilm": {"error": "security_exception"},
    }
    d = ix.index_detail(raw, "plain", s, shards)
    assert d["key_settings"] == {"index.number_of_shards": "1"} and d["settings"]["index.uuid"] == "x"
    assert d["aliases"] == [{"name": "al", "is_write_index": True}]
    assert d["ilm"] == {} and d["errors"] == {"ilm": "security_exception"}
    assert [x["prirep"] for x in d["shards"]] == ["p", "r"] and d["row"]["index"] == "plain" and d["data_stream"] is None
