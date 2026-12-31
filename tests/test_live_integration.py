"""Live integration checks against real Postgres, Redis and HTTP.

These tests run only when REQUIRE_LIVE_INFRA=1 or PGHOST is present,
which is exactly the environment docker compose gives the verify
service. They bypass the application modules and talk to the
infrastructure directly with the native pg8000 and redis drivers
plus urllib over TCP, so a paper service cannot pass them: rows must
land in Postgres tables with the declared structure, keys and TTLs
must exist in Redis while its command counter grows, and the HTTP
API must answer health, ingest, alarm and replay calls end to end.
Each run uses a unique PLC identifier so repeated verification
against a persistent volume stays exact."""

import json
import os
import sys
import unittest
import urllib.request
import uuid
import zlib

LIVE = os.environ.get("REQUIRE_LIVE_INFRA") == "1" or bool(
    os.environ.get("PGHOST"))


def _bootstrap():
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(here, "..", "src"), "/app/src",
                      os.path.join(os.getcwd(), "src")):
        if os.path.isdir(candidate):
            path = os.path.abspath(candidate)
            if path not in sys.path:
                sys.path.insert(0, path)


_bootstrap()


def crc(plc_id, seq_no, register, value):
    payload = "%s|%s|%s|%.3f" % (plc_id, seq_no, register, float(value))
    return zlib.crc32(payload.encode("utf-8")) & 0xFFFF


def make_frame(plc_id, seq_no, ts=1700000000.0, value=10.0):
    register = 100 + seq_no
    return {"plc_id": plc_id, "seq_no": seq_no, "ts": ts + seq_no,
            "register": register, "value": value,
            "crc": crc(plc_id, seq_no, register, value)}


def pg_connect():
    import pg8000.dbapi
    return pg8000.dbapi.connect(
        host=os.environ["PGHOST"],
        port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ.get("PGUSER", "telemetry"),
        password=os.environ.get("PGPASSWORD", "telemetry"),
        database=os.environ.get("PGDATABASE", "telemetry"),
        timeout=10)


def redis_client():
    import redis
    return redis.Redis(
        host=os.environ["REDIS_HOST"],
        port=int(os.environ.get("REDIS_PORT", "6379")),
        decode_responses=True,
        socket_connect_timeout=10,
        socket_timeout=10)


def http_json(path, payload=None):
    base = os.environ.get("API_BASE_URL", "http://api:8080")
    if payload is None:
        request = urllib.request.Request(base + path)
    else:
        request = urllib.request.Request(
            base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


@unittest.skipUnless(LIVE, "live infrastructure not configured")
class LiveIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plc_id = "PLC-LIVE-" + uuid.uuid4().hex[:8]
        frames = [make_frame(cls.plc_id, seq, value=float(seq))
                  for seq in (3, 1, 4, 0, 2, 9, 7, 5, 8, 6)]
        poison = make_frame(cls.plc_id, 99)
        poison["crc"] ^= 0x5A5A
        cls.batch = frames + [poison, dict(frames[0])]
        status, cls.ingest = http_json("/ingest", {"frames": cls.batch})
        assert status == 200, cls.ingest

    def test_http_ingest_accounting(self):
        self.assertEqual(self.ingest["accepted"], 10)
        self.assertEqual(self.ingest["dead_lettered"], 1)
        self.assertEqual(self.ingest["duplicates"], 1)
        self.assertEqual(self.ingest["inserted"], 10)
        self.assertEqual(self.ingest["db_inserted"], 10)
        self.assertTrue(self.ingest["conservation_ok"])
        self.assertEqual(
            self.ingest["aggregates"][self.plc_id]["count"], 10)

    def test_health_reports_live_dependencies(self):
        status, payload = http_json("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["db"])
        self.assertTrue(payload["cache"])
        self.assertTrue(payload["db_enabled"])
        self.assertTrue(payload["cache_enabled"])

    def test_postgres_schema_structure(self):
        conn = pg_connect()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute(
                "SELECT table_name FROM information_schema.tables"
                " WHERE table_schema = 'public'")
            tables = {row[0] for row in cursor.fetchall()}
            for expected in ("telemetry_frames", "dead_letter_frames",
                             "checkpoints", "alarm_history",
                             "plc_aggregates"):
                self.assertIn(expected, tables)
            cursor.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'telemetry_frames'")
            columns = {row[0] for row in cursor.fetchall()}
            self.assertTrue(
                {"plc_id", "seq_no", "ts", "register", "value", "crc"}
                <= columns)
            cursor.execute(
                "SELECT indexname FROM pg_indexes"
                " WHERE tablename = 'alarm_history'")
            indexes = {row[0] for row in cursor.fetchall()}
            self.assertIn("idx_alarm_history_plc_ts", indexes)
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def test_postgres_rows_landed_exactly(self):
        conn = pg_connect()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*), COALESCE(SUM(value), 0), MAX(seq_no)"
                " FROM telemetry_frames WHERE plc_id = %s", (self.plc_id,))
            count, total, max_seq = cursor.fetchone()
            self.assertEqual(int(count), 10)
            self.assertAlmostEqual(float(total), 45.0)
            self.assertEqual(int(max_seq), 9)
            cursor.execute(
                "SELECT COUNT(*) FROM dead_letter_frames"
                " WHERE plc_id = %s AND code = 'CRC_MISMATCH'",
                (self.plc_id,))
            self.assertGreaterEqual(int(cursor.fetchone()[0]), 1)
            cursor.execute(
                "SELECT frame_count FROM plc_aggregates WHERE plc_id = %s",
                (self.plc_id,))
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(int(row[0]), 10)
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def test_redis_keys_ttl_and_membership(self):
        client = redis_client()
        try:
            self.assertTrue(client.ping())
            key = "telemetry:aggregate:" + self.plc_id
            document = client.get(key)
            self.assertIsNotNone(document)
            parsed = json.loads(document)
            self.assertEqual(parsed["count"], 10)
            self.assertEqual(parsed["max_seq"], 9)
            ttl = client.ttl(key)
            self.assertGreater(ttl, 0)
            self.assertLessEqual(ttl, 300)
            self.assertTrue(client.sismember("telemetry:plcs", self.plc_id))
            self.assertEqual(
                client.scard("telemetry:frames:" + self.plc_id), 10)
        finally:
            client.close()

    def test_redis_command_counter_grows_on_ingest(self):
        client = redis_client()
        try:
            before = client.info("stats")["total_commands_processed"]
            other_plc = "PLC-LIVE-" + uuid.uuid4().hex[:8]
            status, payload = http_json(
                "/ingest", {"frames": [make_frame(other_plc, 0)]})
            self.assertEqual(status, 200)
            self.assertEqual(payload["accepted"], 1)
            after = client.info("stats")["total_commands_processed"]
            self.assertGreater(after, before)
            self.assertIsNotNone(
                client.get("telemetry:aggregate:" + other_plc))
        finally:
            client.close()

    def test_replay_over_http_inserts_nothing_twice(self):
        status, payload = http_json("/ingest", {"frames": self.batch})
        self.assertEqual(status, 200)
        self.assertEqual(payload["inserted"], 0)
        self.assertEqual(payload["db_inserted"], 0)
        conn = pg_connect()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM telemetry_frames WHERE plc_id = %s",
                (self.plc_id,))
            self.assertEqual(int(cursor.fetchone()[0]), 10)
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def test_alarm_flow_live(self):
        plc_id = "PLC-LIVE-" + uuid.uuid4().hex[:8]
        status, first = http_json(
            "/alarms", {"plc_id": plc_id, "ts": 100.0, "code": "TEMP"})
        self.assertEqual(status, 200)
        self.assertTrue(first["stored"])
        status, second = http_json(
            "/alarms", {"plc_id": plc_id, "ts": 100.0, "code": "TEMP"})
        self.assertFalse(second["stored"])
        status, breach = http_json(
            "/alarms/breach",
            {"plc_id": plc_id, "ts": 200.0, "value": 90.0,
             "threshold": 90.0})
        self.assertTrue(breach["raised"])
        status, window = http_json(
            "/alarms?plc_id=%s&start=100&end=200" % plc_id)
        self.assertEqual(window["count"], 2)
        conn = pg_connect()
        cursor = None
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM alarm_history WHERE plc_id = %s",
                (plc_id,))
            self.assertEqual(int(cursor.fetchone()[0]), 2)
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()
        client = redis_client()
        try:
            self.assertEqual(
                client.get("telemetry:alarm_count:" + plc_id), "2")
        finally:
            client.close()

    def test_aggregate_endpoint_matches_database(self):
        status, payload = http_json("/aggregate?plc_id=" + self.plc_id)
        self.assertEqual(status, 200)
        self.assertEqual(payload["aggregate"]["count"], 10)
        self.assertIsNotNone(payload["cached"])
        self.assertEqual(payload["cached"]["count"], 10)


if __name__ == "__main__":
    unittest.main()
