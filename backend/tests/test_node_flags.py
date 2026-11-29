from advisor import GB, disk_level, effective_settings, node_flags


def node(**kw):
    return {"id": "n1", "name": "n1", "roles": ["data_hot"], "heap_percent": 50, "disk_total": 100 * GB,
            "disk_free": 50 * GB, **kw}


def test_no_flags():
    assert node_flags([node()], None) == {}


def test_heap_over_85():
    flags = node_flags([node(heap_percent=86)], None)["n1"]
    assert flags == [{"kind": "heap", "level": "warn", "text": "Heap 86% (over 85%)"}]


def test_disk_default_watermarks():
    assert disk_level(node(disk_free=14 * GB), {}) == "low"
    assert disk_level(node(disk_free=9 * GB), {}) == "high"
    assert disk_level(node(disk_free=4 * GB), {}) == "flood_stage"
    flags = node_flags([node(disk_free=9 * GB)], None)["n1"]
    assert flags == [{"kind": "disk", "level": "danger", "text": "Disk over the high watermark"}]
    assert node_flags([node(disk_free=14 * GB)], None)["n1"][0]["level"] == "warn"


def test_disk_cluster_watermarks():
    settings = {"persistent": {"cluster": {"routing": {"allocation": {"disk": {"watermark": {"low": "70%"}}}}}}}
    assert disk_level(node(disk_free=25 * GB), effective_settings(settings)) == "low"
    assert node_flags([node(disk_free=25 * GB)], settings)["n1"][0]["kind"] == "disk"


def test_disk_only_data_nodes():
    assert disk_level(node(roles=["master"], disk_free=1 * GB), {}) is None
    assert disk_level(node(roles=["data_frozen"], disk_free=1 * GB), {}) is None


def test_rejections_and_breakers():
    flags = node_flags([node(write_rejected_rate=2, pressure_rejected_rate=0.5, breaker_tripped_rate=0.1)], None)["n1"]
    assert [f["kind"] for f in flags] == ["rejections", "breaker"]
    assert flags[0]["text"] == "Rejections: write 2/s, indexing pressure 0.5/s"
    assert flags[1]["text"] == "Circuit breaker trips 0.1/s"
