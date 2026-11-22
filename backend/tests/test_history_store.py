# History store tests: encode/decode, rollup, resolution, retention, store operations, PerfHistory
import math
import tempfile
import time
from array import array

import pytest

from history_store import (
    HistoryStore, encode, decode, rollup, choose_resolution, retention,
    COMPRESSED, HAS_MAX
)
from perf_stats import PerfHistory


def simple_settings(cluster: str) -> dict:
    """Simple settings dict for testing."""
    return {"compress": False, "full_hours": 1, "minute_hours": 24, "five_hours": 120}


def compressed_settings(cluster: str) -> dict:
    """Settings with compression enabled."""
    return {"compress": True, "full_hours": 1, "minute_hours": 24, "five_hours": 120}


class TestEncodeDecode:
    """Test encode/decode roundtrip with various combinations."""

    def test_encode_decode_values_only_uncompressed(self):
        """Encode and decode values without maximums, uncompressed."""
        values = array("f", [1.5, 2.0, 3.5, math.nan, 5.0])
        blob = encode(values, None, False)
        decoded_vals, decoded_max = decode(blob)

        assert len(decoded_vals) == len(values)
        assert decoded_max is None
        for i in range(len(values)):
            if math.isnan(values[i]):
                assert math.isnan(decoded_vals[i])
            else:
                assert decoded_vals[i] == values[i]

    def test_encode_decode_with_maximums_uncompressed(self):
        """Encode and decode values with maximums, uncompressed."""
        values = array("f", [1.5, 2.0, 3.5])
        maximums = array("f", [2.0, 3.5, 4.0])
        blob = encode(values, maximums, False)
        decoded_vals, decoded_max = decode(blob)

        assert len(decoded_vals) == len(values)
        assert decoded_max is not None and len(decoded_max) == len(maximums)
        for i in range(len(values)):
            assert decoded_vals[i] == values[i]
            assert decoded_max[i] == maximums[i]

    def test_encode_decode_values_only_compressed(self):
        """Encode and decode values without maximums, compressed."""
        values = array("f", [1.5] * 100 + [2.0] * 100)  # repetitive for good compression
        blob = encode(values, None, True)
        decoded_vals, decoded_max = decode(blob)

        assert len(decoded_vals) == len(values)
        assert decoded_max is None
        assert len(blob) < len(values) * 4  # should compress
        for i in range(len(values)):
            assert decoded_vals[i] == values[i]

    def test_encode_decode_with_maximums_compressed(self):
        """Encode and decode values with maximums, compressed."""
        values = array("f", [1.0] * 50)
        maximums = array("f", [2.0] * 50)
        blob = encode(values, maximums, True)
        decoded_vals, decoded_max = decode(blob)

        assert len(decoded_vals) == len(values)
        assert decoded_max is not None and len(decoded_max) == len(maximums)
        for i in range(len(values)):
            assert decoded_vals[i] == values[i]
            assert decoded_max[i] == maximums[i]

    def test_encode_flags(self):
        """Test that flags are set correctly."""
        values = array("f", [1.0, 2.0])

        # No max, no compress
        blob = encode(values, None, False)
        assert blob[0] == 0

        # With max, no compress
        blob = encode(values, array("f", [3.0, 4.0]), False)
        assert blob[0] & HAS_MAX
        assert not (blob[0] & COMPRESSED)

        # No max, with compress
        blob = encode(values, None, True)
        assert blob[0] & COMPRESSED
        assert not (blob[0] & HAS_MAX)

        # With max and compress
        blob = encode(values, array("f", [3.0, 4.0]), True)
        assert blob[0] & HAS_MAX
        assert blob[0] & COMPRESSED


class TestRollup:
    """Test rollup averaging and maximum selection."""

    def test_rollup_averages(self):
        """Rollup computes correct averages."""
        rows = [
            (array("f", [1.0, 2.0, 3.0]), None),
            (array("f", [3.0, 2.0, 1.0]), None),
        ]
        avg, top = rollup(rows)

        assert avg[0] == 2.0 and avg[1] == 2.0 and avg[2] == 2.0
        assert top[0] == 3.0 and top[1] == 2.0 and top[2] == 3.0

    def test_rollup_ignores_nan(self):
        """Rollup ignores NaN values."""
        rows = [
            (array("f", [1.0, math.nan, 3.0]), None),
            (array("f", [3.0, 2.0, math.nan]), None),
        ]
        avg, top = rollup(rows)

        # Index 0: 1.0 and 3.0 -> avg 2.0, max 3.0
        assert avg[0] == 2.0 and top[0] == 3.0
        # Index 1: NaN and 2.0 -> only 2.0 -> avg 2.0, max 2.0
        assert avg[1] == 2.0 and top[1] == 2.0
        # Index 2: 3.0 and NaN -> only 3.0 -> avg 3.0, max 3.0
        assert avg[2] == 3.0 and top[2] == 3.0

    def test_rollup_pads_shorter_rows(self):
        """Rollup handles rows of different lengths."""
        rows = [
            (array("f", [1.0, 2.0]), None),
            (array("f", [3.0, 2.0, 5.0, 4.0]), None),
        ]
        avg, top = rollup(rows)

        assert len(avg) == 4
        # Indices 0-1: both rows have values -> averages
        assert avg[0] == 2.0 and avg[1] == 2.0
        # Indices 2-3: only second row has values -> those values
        assert avg[2] == 5.0 and avg[3] == 4.0

    def test_rollup_uses_maximums_when_present(self):
        """Rollup uses provided maximums instead of values."""
        rows = [
            (array("f", [1.0, 2.0]), array("f", [5.0, 6.0])),
            (array("f", [2.0, 3.0]), array("f", [7.0, 4.0])),
        ]
        avg, top = rollup(rows)

        assert avg[0] == 1.5 and avg[1] == 2.5
        assert top[0] == 7.0 and top[1] == 6.0

    def test_rollup_all_nan(self):
        """Rollup produces NaN when all values are NaN."""
        rows = [
            (array("f", [math.nan, math.nan]), None),
            (array("f", [math.nan, math.nan]), None),
        ]
        avg, top = rollup(rows)

        assert math.isnan(avg[0]) and math.isnan(avg[1])
        assert math.isnan(top[0]) and math.isnan(top[1])


class TestChooseResolution:
    """Test resolution selection logic."""

    def test_resolution_30min_live(self):
        """30 minutes live should use resolution 0 (full detail) when within full_hours."""
        now = time.time()
        settings = simple_settings("test")  # full_hours=1
        res = choose_resolution(now - 30 * 60, now, now, settings)
        assert res == 0

    def test_resolution_6h_live(self):
        """6 hours live should use resolution 60 (1-minute)."""
        now = time.time()
        settings = simple_settings("test")
        res = choose_resolution(now - 6 * 3600, now, now, settings)
        assert res == 60

    def test_resolution_3h_window_49h_ago(self):
        """3-hour window 49 hours ago should use resolution 300 (5-minute)."""
        now = time.time()
        settings = simple_settings("test")  # full_hours=1
        start = now - 49 * 3600
        end = start + 3 * 3600
        res = choose_resolution(start, end, now, settings)
        assert res == 300

    def test_resolution_7d(self):
        """7-day span should use resolution 300."""
        now = time.time()
        settings = simple_settings("test")
        res = choose_resolution(now - 7 * 86400, now, now, settings)
        assert res == 300


class TestRetention:
    """Test retention calculation."""

    def test_retention_times(self):
        """Retention computes correct seconds for each resolution."""
        settings = simple_settings("test")  # full_hours=1, minute_hours=24, five_hours=120
        ret = retention(settings)

        assert ret[0] == 1 * 3600  # full detail: 1 hour
        assert ret[60] == (1 + 24) * 3600  # 1-minute: 25 hours
        assert ret[300] == (1 + 24 + 120) * 3600  # 5-minute: 145 hours

    def test_retention_custom_settings(self):
        """Retention with custom settings."""
        settings = {"compress": False, "full_hours": 2, "minute_hours": 10, "five_hours": 50}
        ret = retention(settings)

        assert ret[0] == 2 * 3600
        assert ret[60] == (2 + 10) * 3600
        assert ret[300] == (2 + 10 + 50) * 3600


class TestHistoryStore:
    """Test HistoryStore operations."""

    @pytest.fixture
    def tmp_store(self):
        """Create a temporary HistoryStore."""
        tmpdir = tempfile.mkdtemp()
        db_path = f"{tmpdir}/test-history.db"
        store = HistoryStore(simple_settings, path=db_path)
        yield store
        store.close()

    def test_add_flush_series(self, tmp_store):
        """Test add, flush, and series retrieval at resolution 0."""
        now = int(time.time())

        # Add sample
        tmp_store.add("cluster1", "performance", float(now), {
            "node1": {"name": "Node 1", "metrics": {"cpu": 50.0, "heap": 60.0}},
            "node2": {"name": "Node 2", "metrics": {"cpu": 70.0, "heap": None}},
        })
        tmp_store.flush()

        # Read back
        result = tmp_store.series("cluster1", "performance", ["cpu", "heap"], 0, now - 1, now + 1)

        assert len(result["timestamps"]) == 1
        assert result["timestamps"][0] == now
        assert set(result["nodes"].keys()) == {"node1", "node2"}
        assert "node1" in result["series"]["cpu"]
        assert "node2" in result["series"]["cpu"]
        assert result["series"]["cpu"]["node1"][0] == 50.0
        assert result["series"]["cpu"]["node2"][0] == 70.0
        assert result["series"]["heap"]["node1"][0] == 60.0
        assert "node2" not in result["series"]["heap"]  # None values excluded

    def test_maintain_creates_rollups(self, tmp_store):
        """Test that maintain creates 60 and 300 resolution rows."""
        now = int(time.time()) // 300 * 300  # align to 5-min boundary
        t0 = now - 10 * 60  # 10 minutes ago

        # Add samples every 10 seconds
        for i in range(0, 10 * 60, 10):
            ts = t0 + i
            tmp_store.add("c1", "perf", float(ts), {
                "n1": {"name": "node-1", "metrics": {"metric": float(i)}},
            })
        tmp_store.flush()

        # Maintain (creates rollups)
        tmp_store.maintain(float(now))
        tmp_store.flush()

        # Check resolution 60 (1-minute)
        s60 = tmp_store.series("c1", "perf", ["metric"], 60, t0, now)
        assert len(s60["timestamps"]) > 0
        assert s60["resolution"] == 60
        assert s60["maximums"] is not None  # 1-minute points have maximums

        # Check resolution 300 (5-minute)
        s300 = tmp_store.series("c1", "perf", ["metric"], 300, t0, now)
        assert len(s300["timestamps"]) > 0
        assert s300["resolution"] == 300
        assert s300["maximums"] is not None

    def test_after_excludes_start(self, tmp_store):
        """Test that after=True excludes the start timestamp."""
        now = int(time.time())
        t1, t2, t3 = now - 20, now - 10, now

        for ts in [t1, t2, t3]:
            tmp_store.add("c1", "perf", float(ts), {
                "n1": {"name": "node", "metrics": {"m": 1.0}},
            })
        tmp_store.flush()

        # With after=False (default)
        result = tmp_store.series("c1", "perf", ["m"], 0, t1, t3, after=False)
        assert result["timestamps"] == [t1, t2, t3]

        # With after=True
        result = tmp_store.series("c1", "perf", ["m"], 0, t1, t3, after=True)
        assert result["timestamps"] == [t2, t3]

    def test_node_filter(self, tmp_store):
        """Test node filter returns only specified node."""
        now = int(time.time())

        tmp_store.add("c1", "perf", float(now), {
            "n1": {"name": "Node 1", "metrics": {"m": 1.0}},
            "n2": {"name": "Node 2", "metrics": {"m": 2.0}},
            "n3": {"name": "Node 3", "metrics": {"m": 3.0}},
        })
        tmp_store.flush()

        # With node filter
        result = tmp_store.series("c1", "perf", ["m"], 0, now - 1, now + 1, node="n2")
        assert set(result["nodes"].keys()) == {"n2"}
        assert result["series"]["m"] == {"n2": [2.0]}

    def test_only_filter(self, tmp_store):
        """Test only filter returns only specified nodes."""
        now = int(time.time())

        tmp_store.add("c1", "perf", float(now), {
            "n1": {"name": "Node 1", "metrics": {"m": 1.0}},
            "n2": {"name": "Node 2", "metrics": {"m": 2.0}},
            "n3": {"name": "Node 3", "metrics": {"m": 3.0}},
        })
        tmp_store.flush()

        # With only filter
        result = tmp_store.series("c1", "perf", ["m"], 0, now - 1, now + 1, only={"n1", "n3"})
        assert set(result["nodes"].keys()) == {"n1", "n3"}
        assert set(result["series"]["m"].keys()) == {"n1", "n3"}

    def test_compression_flag_stored(self):
        """Test that compression flag is correctly stored and retrieved."""
        tmpdir = tempfile.mkdtemp()
        store = HistoryStore(compressed_settings, path=f"{tmpdir}/compressed.db")

        try:
            now = int(time.time())

            # Add data with compression enabled
            store.add("c1", "perf", float(now), {
                "n1": {"name": "node", "metrics": {"m": 1.0}},
            })
            store.flush()

            # Retrieve the blob and verify it was compressed
            import sqlite3
            conn = sqlite3.connect(store.path)
            blob = conn.execute("SELECT data FROM samples LIMIT 1").fetchone()[0]
            conn.close()

            # First byte should have COMPRESSED flag set
            flags = blob[0]
            assert flags & COMPRESSED, "Compression flag should be set"
        finally:
            store.close()

    def test_prune_deletes_old_rows(self, tmp_store):
        """Test that maintain prunes rows older than retention."""
        now = int(time.time())
        t0 = now - 3 * 3600  # 3 hours ago

        # Add samples over 3 hours
        for i in range(0, 3 * 3600, 60):
            tmp_store.add("c1", "perf", float(t0 + i), {
                "n1": {"name": "node", "metrics": {"m": 1.0}},
            })
        tmp_store.flush()

        # At this point, we have ~180 samples (3 hours at 60-second intervals)
        # With full_hours=1, only the last 1 hour should be kept after pruning

        # Maintain will prune rows older than the retention time
        tmp_store.maintain(float(now))
        tmp_store.flush()

        # After pruning, only ~60 rows should remain at resolution 0
        # (last 1 hour at 60-second intervals)
        u = tmp_store.usage()["clusters"].get("c1", {})
        rows_at_res0 = u.get("0", {}).get("rows", 0)

        # Should have kept roughly the last hour (60 samples at 60-second intervals)
        # Allow some tolerance for rounding
        assert 50 <= rows_at_res0 <= 70, f"Expected ~60 rows, got {rows_at_res0}"

        # Also verify we can read back the recent data
        result = tmp_store.series("c1", "perf", ["m"], 0, now - 60 * 60, now)
        assert len(result["timestamps"]) > 0

    def test_delete_cluster(self, tmp_store):
        """Test delete_cluster removes all cluster history."""
        now = int(time.time())

        tmp_store.add("c1", "perf", float(now), {
            "n1": {"name": "node", "metrics": {"m": 1.0}},
        })
        tmp_store.add("c2", "perf", float(now), {
            "n1": {"name": "node", "metrics": {"m": 2.0}},
        })
        tmp_store.flush()

        # Verify data exists
        s1 = tmp_store.series("c1", "perf", ["m"], 0, now - 1, now + 1)
        assert len(s1["timestamps"]) == 1

        # Delete cluster 1
        tmp_store.delete_cluster("c1")
        tmp_store.flush()

        # Cluster 1 should be empty
        s1 = tmp_store.series("c1", "perf", ["m"], 0, now - 1, now + 1)
        assert len(s1["timestamps"]) == 0

        # Cluster 2 should still have data
        s2 = tmp_store.series("c2", "perf", ["m"], 0, now - 1, now + 1)
        assert len(s2["timestamps"]) == 1

    def test_recent(self, tmp_store):
        """Test recent() retrieves samples in correct order."""
        now = int(time.time())
        t1, t2, t3 = now - 30, now - 20, now - 10

        # Add in reverse order to test ordering
        tmp_store.add("c1", "perf", float(t3), {
            "n1": {"name": "node", "metrics": {"m": 3.0}},
        })
        tmp_store.add("c1", "perf", float(t1), {
            "n1": {"name": "node", "metrics": {"m": 1.0}},
        })
        tmp_store.add("c1", "perf", float(t2), {
            "n1": {"name": "node", "metrics": {"m": 2.0}},
        })
        tmp_store.flush()

        # Get recent samples
        samples = tmp_store.recent("c1", "perf", now - 60)

        # Should be sorted by timestamp
        assert len(samples) == 3
        assert samples[0][0] == t1
        assert samples[1][0] == t2
        assert samples[2][0] == t3

        # Check data shape
        assert samples[0][1]["n1"]["metrics"]["m"] == 1.0
        assert samples[1][1]["n1"]["metrics"]["m"] == 2.0
        assert samples[2][1]["n1"]["metrics"]["m"] == 3.0


class TestPerfHistory:
    """Test PerfHistory with disk store."""

    @pytest.fixture
    def tmp_store(self):
        """Create a temporary HistoryStore for PerfHistory."""
        tmpdir = tempfile.mkdtemp()
        db_path = f"{tmpdir}/test-history.db"
        store = HistoryStore(simple_settings, path=db_path)
        yield store
        store.close()

    def test_perf_history_preload_ordering(self, tmp_store):
        """Test PerfHistory.preload maintains correct ordering."""
        now = time.time()

        # Create history with store
        h = PerfHistory(store=tmp_store, cluster="c1", kind="perf")

        # Add recent samples
        h.add(now - 10, {"n1": {"name": "node", "metrics": {"m": 1.0}}})
        h.add(now, {"n1": {"name": "node", "metrics": {"m": 2.0}}})

        # Preload older samples (simulating restart)
        samples = [
            (now - 50, {"n1": {"name": "node", "metrics": {"m": 0.0}}}),
            (now - 30, {"n1": {"name": "node", "metrics": {"m": 0.5}}}),
        ]
        h.preload(samples)

        # Should be ordered: older preloaded + newer current
        assert len(h._samples) == 4
        assert h._samples[0][0] == now - 50
        assert h._samples[1][0] == now - 30
        assert h._samples[2][0] == now - 10
        assert h._samples[3][0] == now

    def test_perf_history_store_write_through(self, tmp_store):
        """Test that PerfHistory.add writes to store."""
        now = int(time.time())

        h = PerfHistory(store=tmp_store, cluster="c1", kind="perf")
        h.add(float(now), {"n1": {"name": "node", "metrics": {"m": 42.0}}})
        tmp_store.flush()

        # Read from store directly
        result = tmp_store.series("c1", "perf", ["m"], 0, now - 1, now + 1)
        assert len(result["timestamps"]) == 1
        assert result["series"]["m"]["n1"][0] == 42.0

    def test_perf_history_oldest(self, tmp_store):
        """Test PerfHistory.oldest() returns correct timestamp."""
        now = time.time()

        h = PerfHistory(store=tmp_store, cluster="c1", kind="perf")
        assert h.oldest() is None

        h.add(now - 20, {"n1": {"name": "node", "metrics": {"m": 1.0}}})
        h.add(now - 10, {"n1": {"name": "node", "metrics": {"m": 2.0}}})
        h.add(now, {"n1": {"name": "node", "metrics": {"m": 3.0}}})

        assert h.oldest() == now - 20
