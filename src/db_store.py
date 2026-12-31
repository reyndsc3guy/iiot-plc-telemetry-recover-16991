"""Durable Postgres storage through the real pg8000 driver.

When PGHOST is configured this store opens genuine TCP connections
with pg8000.dbapi and executes SQL against Postgres 16: frame upserts
guarded by the (plc_id, seq_no) primary key, dead letter inserts,
alarm history writes and aggregate reads. Sessions are context
managers that close cursor and connection in finally blocks, so a
failed statement cannot leak sessions into the pool the next batch
depends on. When no host is configured the store reports itself
disabled and every method is a neutral no-op, which is the mode
offline unit tests run in. The in-process checkpoint repository
remains the authority for replay accounting; this store is the
durable mirror operators inspect during an incident."""

import os
from contextlib import contextmanager

from errors import StoreError
from serialization import canonical_dumps

SCHEMA_CANDIDATES = (
    os.path.join(os.getcwd(), "db", "init", "001_schema.sql"),
    "/app/db/init/001_schema.sql",
    os.path.join("db", "init", "001_schema.sql"),
)


class DbStore:
    """Postgres mirror for frames, dead letters, alarms, checkpoints."""

    def __init__(self, config):
        self.config = config
        self._connections_opened = 0

    @property
    def enabled(self):
        """True when a Postgres host is configured for this process."""
        return self.config.db_enabled

    @contextmanager
    def _session(self):
        """Yield a cursor; commit on success, roll back on failure.

        Cursor and connection close in the finally block on every
        path, including driver errors raised while connecting.
        """
        import pg8000.dbapi

        self._connections_opened += 1
        conn = pg8000.dbapi.connect(
            host=self.config.db_host,
            port=self.config.db_port,
            user=self.config.db_user,
            password=self.config.db_password,
            database=self.config.db_name,
            timeout=self.config.db_timeout,
        )
        cursor = None
        try:
            cursor = conn.cursor()
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            conn.close()

    def _guarded(self, label, work):
        """Run work(cursor) translating driver failures to StoreError."""
        try:
            with self._session() as cursor:
                return work(cursor)
        except StoreError:
            raise
        except Exception as exc:
            raise StoreError("%s failed: %s" % (label, exc)) from exc

    def ping(self):
        """True when SELECT 1 answers; False when disabled or down."""
        if not self.enabled:
            return False
        try:
            with self._session() as cursor:
                cursor.execute("SELECT 1")
                row = cursor.fetchone()
                return bool(row) and row[0] == 1
        except Exception:
            return False

    def ensure_schema(self):
        """Execute the bundled DDL when a schema file is reachable."""
        if not self.enabled:
            return False
        path = next((p for p in SCHEMA_CANDIDATES if os.path.isfile(p)), None)
        if path is None:
            return False
        with open(path, "r", encoding="utf-8") as handle:
            statements = [s.strip() for s in handle.read().split(";") if s.strip()]

        def work(cursor):
            for statement in statements:
                cursor.execute(statement)
            return True

        return self._guarded("schema setup", work)

    def persist_frames(self, frames):
        """Upsert frames under the primary key; return inserted count."""
        if not self.enabled or not frames:
            return 0

        def work(cursor):
            inserted = 0
            for frame in frames:
                cursor.execute(
                    "INSERT INTO telemetry_frames"
                    " (plc_id, seq_no, ts, register, value, crc)"
                    " VALUES (%s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (plc_id, seq_no) DO NOTHING"
                    " RETURNING seq_no",
                    (frame.plc_id, frame.seq_no, frame.ts,
                     frame.register, frame.value, frame.crc))
                if cursor.fetchone() is not None:
                    inserted += 1
            return inserted

        return self._guarded("frame persistence", work)

    def persist_dead_letter(self, entries):
        """Insert quarantined frames with codes; return rows written."""
        if not self.enabled or not entries:
            return 0

        def work(cursor):
            for entry in entries:
                raw = entry.get("frame")
                raw = raw if isinstance(raw, dict) else {}
                cursor.execute(
                    "INSERT INTO dead_letter_frames"
                    " (plc_id, seq_no, code, detail, raw)"
                    " VALUES (%s, %s, %s, %s, %s::jsonb)",
                    (raw.get("plc_id"), raw.get("seq_no"),
                     entry.get("code", "UNKNOWN"), entry.get("detail", ""),
                     canonical_dumps(raw)))
            return len(entries)

        return self._guarded("dead letter persistence", work)

    def persist_alarm(self, row):
        """Insert one alarm under its unique key; True when new."""
        if not self.enabled:
            return False

        def work(cursor):
            cursor.execute(
                "INSERT INTO alarm_history (plc_id, ts, code, severity)"
                " VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (plc_id, ts, code) DO NOTHING"
                " RETURNING code",
                (row["plc_id"], float(row["ts"]), row["code"],
                 row.get("severity", "high")))
            return cursor.fetchone() is not None

        return self._guarded("alarm persistence", work)

    def record_checkpoint(self, name, frame_count):
        """Upsert a named checkpoint marker with its frame count."""
        if not self.enabled:
            return False

        def work(cursor):
            cursor.execute(
                "INSERT INTO checkpoints (name, frame_count)"
                " VALUES (%s, %s)"
                " ON CONFLICT (name) DO UPDATE"
                " SET frame_count = EXCLUDED.frame_count,"
                " committed_at = now()",
                (name, int(frame_count)))
            return True

        return self._guarded("checkpoint persistence", work)

    def refresh_aggregate(self, plc_id):
        """Recompute and store the aggregate row for one PLC."""
        if not self.enabled:
            return None

        def work(cursor):
            cursor.execute(
                "INSERT INTO plc_aggregates"
                " (plc_id, frame_count, sum_value, max_seq)"
                " SELECT plc_id, COUNT(*), COALESCE(SUM(value), 0),"
                " COALESCE(MAX(seq_no), -1) FROM telemetry_frames"
                " WHERE plc_id = %s GROUP BY plc_id"
                " ON CONFLICT (plc_id) DO UPDATE SET"
                " frame_count = EXCLUDED.frame_count,"
                " sum_value = EXCLUDED.sum_value,"
                " max_seq = EXCLUDED.max_seq",
                (plc_id,))
            return True

        self._guarded("aggregate refresh", work)
        return self.aggregate_from_db(plc_id)

    def count_frames(self, plc_id=None):
        """Stored frame rows, optionally restricted to one PLC."""
        if not self.enabled:
            return 0

        def work(cursor):
            if plc_id is None:
                cursor.execute("SELECT COUNT(*) FROM telemetry_frames")
            else:
                cursor.execute(
                    "SELECT COUNT(*) FROM telemetry_frames WHERE plc_id = %s",
                    (plc_id,))
            return int(cursor.fetchone()[0])

        return self._guarded("frame count", work)

    def aggregate_from_db(self, plc_id):
        """Aggregate computed from durable rows for one PLC."""
        if not self.enabled:
            return {"count": 0, "sum_value": 0.0, "max_seq": -1}

        def work(cursor):
            cursor.execute(
                "SELECT COUNT(*), COALESCE(SUM(value), 0),"
                " COALESCE(MAX(seq_no), -1) FROM telemetry_frames"
                " WHERE plc_id = %s",
                (plc_id,))
            row = cursor.fetchone()
            return {"count": int(row[0]), "sum_value": float(row[1]),
                    "max_seq": int(row[2])}

        return self._guarded("aggregate read", work)

    def list_alarms(self, plc_id, start, end):
        """Durable alarm rows for one PLC inside inclusive bounds."""
        if not self.enabled:
            return []

        def work(cursor):
            cursor.execute(
                "SELECT plc_id, ts, code, severity FROM alarm_history"
                " WHERE plc_id = %s AND ts >= %s AND ts <= %s"
                " ORDER BY ts, code",
                (plc_id, float(start), float(end)))
            return [{"plc_id": r[0], "ts": float(r[1]), "code": r[2],
                     "severity": r[3]} for r in cursor.fetchall()]

        return self._guarded("alarm history read", work)

    def table_names(self):
        """Public table names present in the connected database."""
        if not self.enabled:
            return []

        def work(cursor):
            cursor.execute(
                "SELECT table_name FROM information_schema.tables"
                " WHERE table_schema = 'public' ORDER BY table_name")
            return [row[0] for row in cursor.fetchall()]

        return self._guarded("table listing", work)

    def summary(self):
        """Store status for health and metrics surfaces."""
        return {
            "enabled": self.enabled,
            "host": self.config.db_host or None,
            "database": self.config.db_name,
            "connections_opened": self._connections_opened,
        }
