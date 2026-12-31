"""Platform tests: pipeline, HTTP service and supporting modules.

These tests run offline. Database and cache stores are exercised in
their disabled or in-process modes here; the live integration suite
covers the same surfaces against real Postgres and Redis when the
compose environment provides them."""

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout


def _bootstrap():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.environ.get("TELEMETRY_SRC_DIR", ""),
                  os.path.join(here, "..", "src"), "/app/src",
                  os.path.join(os.getcwd(), "src"),
                  os.path.join(here, "..", "fixtures"), "/app/fixtures",
                  os.path.join(os.getcwd(), "fixtures")]
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            path = os.path.abspath(candidate)
            if path not in sys.path:
                sys.path.insert(0, path)


_bootstrap()

import cli  # noqa: E402
from aggregates import AggregateBook  # noqa: E402
from alarm_index import AlarmIndex  # noqa: E402
from audit_log import AuditLog  # noqa: E402
from cache_store import CacheStore  # noqa: E402
from config import GatewayConfig  # noqa: E402
from crc_util import crc_matches, describe_crc  # noqa: E402
from db_store import DbStore  # noqa: E402
from dead_letter import DeadLetterCollector  # noqa: E402
from errors import ConfigError, FrameError, StoreError, error_payload  # noqa: E402
from fixture_loader import describe_log, load_jsonl_frames  # noqa: E402
from frame_parser import compute_crc, parse_frame, try_parse_frame  # noqa: E402
from health import health_status, is_healthy  # noqa: E402
from http_service import make_server  # noqa: E402
from metrics import MetricsRegistry  # noqa: E402
from pipeline import TelemetryPipeline  # noqa: E402
from retry import RetryPolicy, backoff_delays, retry_call  # noqa: E402
from seed_stream import stream_summary, synthetic_frames  # noqa: E402
from serialization import canonical_dumps, canonical_loads, round_floats  # noqa: E402
from shard_map import ShardMap, shard_for  # noqa: E402
from validation import bounds_summary  # noqa: E402
from watermark import WatermarkTracker  # noqa: E402


def make_frame(plc_id="PLC-00", seq_no=0, ts=1000.0, register=100, value=10.0):
    return {"plc_id": plc_id, "seq_no": seq_no, "ts": ts, "register": register,
            "value": value, "crc": compute_crc(plc_id, seq_no, register, value)}


def offline_pipeline():
    return TelemetryPipeline(GatewayConfig.from_env({}))


class TestConfig(unittest.TestCase):
    def test_defaults_offline(self):
        config = GatewayConfig.from_env({})
        self.assertFalse(config.db_enabled)
        self.assertFalse(config.cache_enabled)
        self.assertEqual(config.watermark_seconds, 5.0)
        self.assertEqual(config.api_port, 8080)

    def test_env_endpoints_enable_stores(self):
        config = GatewayConfig.from_env(
            {"PGHOST": "db", "REDIS_HOST": "cache", "REQUIRE_LIVE_INFRA": "1"})
        self.assertTrue(config.db_enabled)
        self.assertTrue(config.cache_enabled)
        self.assertTrue(config.require_live_infra)

    def test_summary_never_contains_password(self):
        config = GatewayConfig.from_env(
            {"PGHOST": "db", "PGPASSWORD": "do-not-print-me"})
        self.assertNotIn("do-not-print-me", canonical_dumps(config.summary()))

    def test_invalid_watermark_env_rejected(self):
        with self.assertRaises(ConfigError):
            GatewayConfig.from_env({"WATERMARK_SECONDS": "soon"})

    def test_live_infra_requires_endpoints(self):
        with self.assertRaises(ConfigError):
            GatewayConfig.from_env({"REQUIRE_LIVE_INFRA": "1"})

    def test_negative_shard_count_rejected(self):
        with self.assertRaises(ConfigError):
            GatewayConfig.from_env({"SHARD_COUNT": "0"})


class TestSupportModules(unittest.TestCase):
    def test_crc_helpers(self):
        crc = compute_crc("PLC-00", 1, 100, 10.0)
        self.assertTrue(crc_matches("PLC-00", 1, 100, 10.0, crc))
        self.assertFalse(crc_matches("PLC-00", 1, 100, 10.0, crc ^ 1))
        self.assertEqual(describe_crc("PLC-00", 1, 100, 10.0)["crc"], crc)

    def test_bounds_summary(self):
        bounds = bounds_summary()
        self.assertEqual(bounds["register_max"], 9999)
        self.assertEqual(bounds["value_min"], -1000.0)
        self.assertIn("crc", bounds["required_fields"])

    def test_try_parse_frame_pair(self):
        frame, error = try_parse_frame(make_frame())
        self.assertIsNotNone(frame)
        self.assertIsNone(error)
        frame, error = try_parse_frame({"plc_id": "PLC-00"})
        self.assertIsNone(frame)
        self.assertEqual(error.code, "MISSING_FIELD")

    def test_error_payload_shapes(self):
        payload = error_payload(FrameError("CRC_MISMATCH", "bad crc"))
        self.assertEqual(payload, {"code": "CRC_MISMATCH", "detail": "bad crc"})
        self.assertEqual(error_payload(ValueError("x"))["code"], "VALUEERROR")

    def test_watermark_tracker_edges(self):
        tracker = WatermarkTracker(5.0)
        self.assertFalse(tracker.observe(100.0))
        self.assertFalse(tracker.is_late(95.0))
        self.assertTrue(tracker.is_late(94.999))
        self.assertEqual(tracker.snapshot()["max_ts"], 100.0)
        tracker.reset()
        self.assertIsNone(tracker.max_ts)

    def test_dead_letter_collector(self):
        collector = DeadLetterCollector()
        collector.add({"plc_id": "PLC-00"}, "CRC_MISMATCH", "bad")
        collector.add({"plc_id": "PLC-01"}, "BAD_VALUE", "range")
        collector.add({"plc_id": "PLC-00"}, "CRC_MISMATCH", "bad again")
        self.assertEqual(len(collector), 3)
        self.assertEqual(collector.by_code(),
                         {"CRC_MISMATCH": 2, "BAD_VALUE": 1})
        self.assertEqual(len(collector.for_plc("PLC-00")), 2)

    def test_aggregate_book_snapshot_restore(self):
        book = AggregateBook()
        book.apply(parse_frame(make_frame(seq_no=0, value=5.0)))
        state = book.copy_state()
        book.apply(parse_frame(make_frame(seq_no=1, value=7.0)))
        self.assertEqual(book.aggregate("PLC-00")["count"], 2)
        book.replace_state(state)
        self.assertEqual(book.aggregate("PLC-00"),
                         {"count": 1, "sum_value": 5.0, "max_seq": 0})
        self.assertEqual(book.rounded()["PLC-00"]["sum_value"], 5.0)

    def test_alarm_index_buckets(self):
        index = AlarmIndex()
        index.add_row({"plc_id": "PLC-00", "ts": 1.0, "code": "A",
                       "severity": "high"})
        index.add_row({"plc_id": "PLC-01", "ts": 2.0, "code": "B",
                       "severity": "low"})
        self.assertEqual(index.total_count(), 2)
        self.assertEqual(index.count_for("PLC-00"), 1)
        self.assertEqual(index.summary(), {"PLC-00": 1, "PLC-01": 1})
        self.assertEqual(index.clear_plc("PLC-00"), 1)

    def test_metrics_registry(self):
        registry = MetricsRegistry()
        registry.record_ingest({"accepted": 3, "dead_lettered": 1,
                                "duplicates": 1, "late_accepted": 0,
                                "dead_letter_by_code": {"CRC_MISMATCH": 1}},
                               inserted=3)
        registry.observe_latency(0.02)
        snapshot = registry.snapshot()
        self.assertEqual(snapshot["counters"]["frames_accepted"], 3)
        self.assertEqual(snapshot["counters"]["dead_letter_crc_mismatch"], 1)
        self.assertEqual(snapshot["latency"]["samples"], 1)

    def test_serialization_round_trip(self):
        payload = {"b": 1.23456, "a": [1.00049]}
        self.assertEqual(canonical_loads(canonical_dumps(payload)), payload)
        self.assertEqual(round_floats(payload), {"b": 1.235, "a": [1.0]})

    def test_shard_map_deterministic(self):
        self.assertEqual(shard_for("PLC-00", 8), shard_for("PLC-00", 8))
        shard_map = ShardMap(4)
        frames = [parse_frame(make_frame("PLC-%02d" % i, 0)) for i in range(8)]
        partitions = shard_map.partition_frames(frames)
        self.assertEqual(sum(len(p) for p in partitions.values()), 8)
        self.assertEqual(sum(shard_map.distribution(
            ["PLC-%02d" % i for i in range(8)]).values()), 8)

    def test_audit_log_ring(self):
        log = AuditLog(capacity=3)
        for index in range(5):
            log.record("ingest", {"index": index})
        self.assertEqual(len(log), 3)
        self.assertEqual([e["payload"]["index"] for e in log.tail(2)], [3, 4])
        self.assertEqual(log.summary()["by_type"], {"ingest": 3})

    def test_retry_succeeds_after_transient_failures(self):
        attempts = {"count": 0}

        def flaky():
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise RuntimeError("transient")
            return "ok"

        self.assertEqual(retry_call(flaky, attempts=3, base_delay=0,
                                    sleep=lambda delay: None), "ok")

    def test_retry_exhaustion_raises_store_error(self):
        def broken():
            raise RuntimeError("down")

        with self.assertRaises(StoreError):
            retry_call(broken, attempts=2, base_delay=0,
                       sleep=lambda delay: None)
        self.assertEqual(backoff_delays(4, 0.1), [0.1, 0.2, 0.4])
        policy = RetryPolicy(attempts=1)
        with self.assertRaises(StoreError):
            policy.run(broken)
        self.assertEqual(policy.summary()["failures"], 1)

    def test_seed_stream_deterministic_and_valid(self):
        first = synthetic_frames(2, 10, seed=42)
        second = synthetic_frames(2, 10, seed=42)
        self.assertEqual(first, second)
        self.assertEqual(stream_summary(first)["frames"], 20)
        for raw in first:
            parse_frame(raw)

    def test_fixture_loader_jsonl(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".jsonl", delete=False) as handle:
            handle.write(json.dumps(make_frame(seq_no=0)) + "\n\n")
            handle.write(json.dumps(make_frame(seq_no=1)) + "\n")
            path = handle.name
        try:
            frames = load_jsonl_frames(path)
            self.assertEqual(len(frames), 2)
            self.assertEqual(describe_log(frames)["plc_ids"], ["PLC-00"])
        finally:
            os.unlink(path)

    def test_fixture_loader_reports_bad_line(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".jsonl", delete=False) as handle:
            handle.write("not json\n")
            path = handle.name
        try:
            with self.assertRaises(Exception) as ctx:
                load_jsonl_frames(path)
            self.assertIn("line 1", str(ctx.exception))
        finally:
            os.unlink(path)


class TestStoresOffline(unittest.TestCase):
    def test_db_store_disabled_is_neutral(self):
        store = DbStore(GatewayConfig.from_env({}))
        self.assertFalse(store.enabled)
        self.assertFalse(store.ping())
        self.assertEqual(store.persist_frames([]), 0)
        self.assertEqual(store.count_frames(), 0)
        self.assertEqual(store.table_names(), [])
        self.assertEqual(store.aggregate_from_db("PLC-00")["count"], 0)

    def test_cache_memory_mode_round_trip(self):
        cache = CacheStore(GatewayConfig.from_env({}))
        self.assertFalse(cache.enabled)
        self.assertFalse(cache.ping())
        key = cache.cache_aggregate(
            "PLC-00", {"count": 2, "sum_value": 3.0, "max_seq": 1})
        self.assertEqual(key, "telemetry:aggregate:PLC-00")
        document = cache.get_aggregate("PLC-00")
        self.assertEqual(document["count"], 2)
        self.assertIsNotNone(cache.ttl_of("PLC-00"))
        self.assertEqual(cache.known_plcs(), ["PLC-00"])
        self.assertEqual(cache.invalidate("PLC-00"), 1)
        self.assertIsNone(cache.get_aggregate("PLC-00"))

    def test_cache_remember_frames_memory(self):
        cache = CacheStore(GatewayConfig.from_env({}))
        frames = [parse_frame(make_frame(seq_no=s)) for s in range(3)]
        self.assertEqual(cache.remember_frames(frames), 3)
        cache.cache_alarm_count("PLC-00", 2)
        self.assertEqual(cache.summary()["memory_keys"], 1)

    def test_health_offline_ok_and_disabled_flags(self):
        config = GatewayConfig.from_env({})
        payload = health_status(DbStore(config), CacheStore(config),
                                stored=5, alarms=1)
        self.assertTrue(is_healthy(payload))
        self.assertIsNone(payload["db"])
        self.assertIsNone(payload["cache"])
        self.assertFalse(payload["db_enabled"])


class TestPipeline(unittest.TestCase):
    def test_ingest_and_store_conservation(self):
        pipe = offline_pipeline()
        poison = make_frame(seq_no=9)
        poison["crc"] ^= 0x5A5A
        outcome = pipe.ingest_and_store(
            [make_frame(seq_no=2, ts=1002.0), poison,
             make_frame(seq_no=0, ts=1000.0), make_frame(seq_no=2, ts=1002.0),
             make_frame(seq_no=1, ts=1001.0)])
        self.assertEqual(outcome["accepted"], 3)
        self.assertEqual(outcome["dead_lettered"], 1)
        self.assertEqual(outcome["duplicates"], 1)
        self.assertEqual(outcome["inserted"], 3)
        self.assertTrue(outcome["conservation_ok"])
        self.assertEqual(outcome["total_stored"], 3)
        self.assertEqual(outcome["aggregates"]["PLC-00"]["count"], 3)
        self.assertIn("telemetry:aggregate:PLC-00", outcome["cache_keys"])

    def test_pipeline_replay_idempotent(self):
        pipe = offline_pipeline()
        frames = [make_frame(seq_no=s, ts=1000.0 + s) for s in range(5)]
        first = pipe.replay(frames)
        second = pipe.replay(frames)
        self.assertEqual(first["inserted"], 5)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["total_stored"], 5)

    def test_pipeline_alarm_flow(self):
        pipe = offline_pipeline()
        self.assertTrue(pipe.add_alarm("PLC-00", 10.0, "A")["stored"])
        self.assertFalse(pipe.add_alarm("PLC-00", 10.0, "A")["stored"])
        breach = pipe.raise_if_breach("PLC-00", 20.0, 90.0, 90.0)
        self.assertTrue(breach["raised"])
        window = pipe.query_alarms("PLC-00", 10.0, 20.0)
        self.assertEqual(window["count"], 2)

    def test_pipeline_checkpoint_rollback(self):
        pipe = offline_pipeline()
        pipe.ingest_and_store([make_frame(seq_no=s, ts=1000.0 + s)
                               for s in range(3)])
        pipe.commit_checkpoint("cp1")
        pipe.ingest_and_store([make_frame(seq_no=s, ts=1000.0 + s)
                               for s in range(3, 5)])
        self.assertEqual(pipe.repo.total_count(), 5)
        outcome = pipe.rollback_checkpoint("cp1")
        self.assertEqual(outcome["total_stored"], 3)
        self.assertEqual(outcome["aggregates"]["PLC-00"]["count"], 3)

    def test_pipeline_validate_frame(self):
        pipe = offline_pipeline()
        self.assertTrue(pipe.validate_frame(make_frame())["valid"])
        bad = pipe.validate_frame({"plc_id": "PLC-00"})
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["code"], "MISSING_FIELD")

    def test_pipeline_rejects_non_list_frames(self):
        pipe = offline_pipeline()
        with self.assertRaises(Exception):
            pipe.ingest_and_store({"frames": []})

    def test_pipeline_rehearsal(self):
        pipe = offline_pipeline()
        report = pipe.run_rehearsal(plc_count=2, frames_per_plc=10)
        self.assertEqual(report["stream"]["frames"], 20)
        self.assertEqual(report["ingest"]["accepted"], 20)
        self.assertEqual(report["ingest"]["total_stored"], 20)
        self.assertEqual(report["health"]["status"], "ok")
        self.assertIn("metrics", report["state"])

    def test_pipeline_snapshot_state(self):
        pipe = offline_pipeline()
        pipe.ingest_and_store([make_frame(seq_no=0)])
        state = pipe.snapshot_state()
        self.assertEqual(state["stored"], 1)
        self.assertEqual(state["config"]["db_enabled"], False)
        self.assertEqual(state["metrics"]["counters"]["frames_accepted"], 1)
        self.assertIn("PLC-00", state["shards"])


class TestHttpService(unittest.TestCase):
    def setUp(self):
        self.pipe = offline_pipeline()
        self.server = make_server(self.pipe, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, path, payload=None, raw=None):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        if payload is None and raw is None:
            request = urllib.request.Request(url)
        else:
            body = raw if raw is not None else json.dumps(payload).encode()
            request = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"},
                method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_health_endpoint(self):
        status, payload = self._request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertIn("stored", payload)

    def test_ingest_endpoint_out_of_order_and_poison(self):
        poison = make_frame(seq_no=9)
        poison["crc"] ^= 0x5A5A
        status, payload = self._request("/ingest", {"frames": [
            make_frame(seq_no=2, ts=1002.0), poison,
            make_frame(seq_no=0, ts=1000.0), make_frame(seq_no=1, ts=1001.0)]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["accepted"], 3)
        self.assertEqual(payload["dead_lettered"], 1)
        self.assertEqual(payload["total_stored"], 3)
        self.assertTrue(payload["conservation_ok"])

    def test_alarm_endpoints_inclusive_window(self):
        self._request("/alarms", {"plc_id": "PLC-00", "ts": 10.0, "code": "A"})
        self._request("/alarms", {"plc_id": "PLC-00", "ts": 10.0, "code": "A"})
        status, breach = self._request(
            "/alarms/breach",
            {"plc_id": "PLC-00", "ts": 20.0, "value": 90.0, "threshold": 90.0})
        self.assertEqual(status, 200)
        self.assertTrue(breach["raised"])
        status, window = self._request("/alarms?plc_id=PLC-00&start=10&end=20")
        self.assertEqual(status, 200)
        self.assertEqual(window["count"], 2)

    def test_aggregate_and_metrics_endpoints(self):
        self._request("/ingest", {"frames": [make_frame(seq_no=0)]})
        status, payload = self._request("/aggregate?plc_id=PLC-00")
        self.assertEqual(status, 200)
        self.assertEqual(payload["aggregate"]["count"], 1)
        status, metrics = self._request("/metrics")
        self.assertEqual(status, 200)
        self.assertEqual(metrics["stored"], 1)

    def test_unknown_route_is_json_404(self):
        status, payload = self._request("/nope")
        self.assertEqual(status, 404)
        self.assertEqual(payload["code"], "NOT_FOUND")

    def test_bad_json_is_400(self):
        status, payload = self._request("/ingest", raw=b"{not json")
        self.assertEqual(status, 400)
        self.assertIn("code", payload)

    def test_checkpoint_endpoints(self):
        self._request("/ingest", {"frames": [make_frame(seq_no=0)]})
        status, payload = self._request("/checkpoint", {"name": "cp1"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["total_stored"], 1)
        self._request("/ingest", {"frames": [make_frame(seq_no=1, ts=1001.0)]})
        status, payload = self._request("/rollback", {"name": "cp1"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["total_stored"], 1)


class TestCli(unittest.TestCase):
    def test_module_inventory_covers_src(self):
        inventory = cli.module_inventory()
        for name in ("ingestor", "checkpoint_repo", "alarm_engine",
                     "db_store", "cache_store", "http_service", "pipeline"):
            self.assertIn(name, inventory)

    def test_cli_rehearsal_mode(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(["rehearsal"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(report["ingest"]["accepted"], 100)
        self.assertEqual(report["health"]["status"], "ok")

    def test_cli_health_mode(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(["health"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())["status"], "ok")

    def test_cli_unknown_mode(self):
        self.assertEqual(cli.main(["bogus"]), 2)


if __name__ == "__main__":
    unittest.main()
