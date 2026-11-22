import pytest
import settings_summary as ss


def test_api_settings():
    """Extract cluster settings with their fallback values."""
    cluster = {
        "persistent": {"a.b": "1", "c": ["x", "y"]},
        "transient": {"a.b": "2"},
        "defaults": {"a.b": "0"}
    }
    result = ss.api_settings(cluster)

    assert len(result) == 2
    # Check sorting by key
    assert result[0]["key"] == "a.b"
    assert result[1]["key"] == "c"

    # Check a.b row
    row_ab = result[0]
    assert row_ab["persistent"] == "1"
    assert row_ab["transient"] == "2"
    assert row_ab["default"] == "0"

    # Check c row
    row_c = result[1]
    assert row_c["persistent"] == "x, y"
    assert row_c["transient"] is None
    assert row_c["default"] is None


def test_text_empty_list():
    """Empty lists become '[]'."""
    assert ss._text([]) == "[]"


def test_text_none():
    """None remains None."""
    assert ss._text(None) is None


def test_text_truncation():
    """Strings longer than MAX_VALUE are truncated."""
    long_value = "x" * (ss.MAX_VALUE + 100)
    result = ss._text(long_value)

    assert len(result) == ss.MAX_VALUE + 3  # +3 for "..."
    assert result.endswith("...")
    assert result == "x" * ss.MAX_VALUE + "..."


def test_node_settings():
    """Extract node settings with per-node and auto classification."""
    nodes = {
        "nodes": {
            "id1": {
                "name": "n1",
                "settings": {
                    "node.name": "n1",
                    "path.data": "/a",
                    "x.y": "1",
                    "node.attr.ml.machine_memory": "5",
                    "path.home": "/h"
                }
            },
            "id2": {
                "name": "n2",
                "settings": {
                    "node.name": "n2",
                    "path.data": "/a",
                    "x.y": "2",
                    "node.attr.ml.machine_memory": "6",
                    "path.home": "/h"
                }
            },
            "id3": {
                "name": "n3",
                "settings": {
                    "node.name": "n3",
                    "path.data": "/a",
                    "path.home": "/h"
                }
            }
        }
    }
    result = ss.node_settings(nodes)

    # Check total nodes
    assert result["nodes_total"] == 3

    # Check auto_settings contains the ML key
    auto_keys = {r["key"] for r in result["auto_settings"]}
    assert "node.attr.ml.machine_memory" in auto_keys
    assert "path.home" in auto_keys

    # Check node_settings does not contain auto keys
    node_keys = {r["key"] for r in result["node_settings"]}
    assert "node.attr.ml.machine_memory" not in node_keys
    assert "path.home" not in node_keys

    # Check path.data: same, value "/a", no values
    path_data_row = next(r for r in result["node_settings"] if r["key"] == "path.data")
    assert path_data_row["same"] is True
    assert path_data_row["value"] == "/a"
    assert path_data_row["values"] == []

    # Check x.y: different, not per_node, has values
    xy_row = next(r for r in result["node_settings"] if r["key"] == "x.y")
    assert xy_row["same"] is False
    assert xy_row["per_node"] is False
    assert len(xy_row["values"]) == 3  # "1", "2", None
    value_counts = {v["value"]: v["count"] for v in xy_row["values"]}
    assert value_counts.get("1") == 1
    assert value_counts.get("2") == 1
    assert value_counts.get(None) == 1
    # Check that values are sorted by count desc
    assert xy_row["values"][0]["count"] >= xy_row["values"][1]["count"]

    # Check node.name: per_node, same=False
    node_name_row = next(r for r in result["node_settings"] if r["key"] == "node.name")
    assert node_name_row["per_node"] is True
    assert node_name_row["same"] is False

    # Check first row is x.y (differing, not per_node)
    assert result["node_settings"][0]["key"] == "x.y"


def test_is_per_node():
    """Identify per-node settings."""
    assert ss.is_per_node("node.name") is True
    assert ss.is_per_node("network.host") is True
    assert ss.is_per_node("node.attr.zone") is True
    assert ss.is_per_node("http.publish_host") is True
    assert ss.is_per_node("transport.bind_host") is True

    assert ss.is_per_node("path.data") is False


def test_is_auto():
    """Identify automatically set settings."""
    assert ss.is_auto("node.attr.ml.machine_memory") is True
    assert ss.is_auto("http.type") is True

    assert ss.is_auto("path.data") is False


def test_summarize_settings_with_node_error():
    """When nodes part fails, return api settings with error."""
    parts = {
        "cluster": {
            "persistent": {"a.b": "1"},
            "transient": {},
            "defaults": {"a.b": "0"}
        },
        "nodes": RuntimeError("forbidden")
    }
    result = ss.summarize_settings(parts)

    assert len(result["api"]) == 1
    assert result["api"][0]["key"] == "a.b"
    assert result["node_settings"] is None
    assert result["errors"] == {"nodes": "forbidden"}


def test_summarize_settings_both_errors():
    """When both parts fail, raise RuntimeError."""
    parts = {
        "cluster": RuntimeError("cluster error"),
        "nodes": RuntimeError("nodes error")
    }
    with pytest.raises(RuntimeError):
        ss.summarize_settings(parts)
