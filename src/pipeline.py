"""Telemetry pipeline wiring ingestion, storage, alarms and cache.

The pipeline is the one place where the stages meet. A batch flows
through the ingestor for conservation accounting, into the checkpoint
repository for idempotent storage, out to Postgres for durability and
into Redis for aggregate reads, with metrics and audit events
recorded at each boundary. HTTP handlers and the command line both
delegate here, so behavior cannot drift between entry points: fixing
the ingestor, the checkpoint store or the alarm engine changes every
surface at once, which is exactly what recovery requires."""

import time

from alarm_engine import AlarmEngine
from audit_log import AuditLog
from cache_store import CacheStore
from checkpoint_repo import CheckpointRepo
from config import GatewayConfig
from db_store import DbStore
from dead_letter import DeadLetterCollector
from errors import PipelineError
from frame_parser import try_parse_frame
from health import health_status
from ingestor import Ingestor
from metrics import MetricsRegistry
from recovery_cli import replay_log
from retry import RetryPolicy
from seed_stream import stream_summary, synthetic_frames
from serialization import aggregate_payload, alarm_to_dict, round_floats
from shard_map import ShardMap
from validation import bounds_summary


class TelemetryPipeline:
    """Stateful gateway pipeline shared by HTTP and command line."""

    def __init__(self, config=None, ingestor=None, repo=None, alarms=None,
                 db_store=None, cache_store=None):
        self.config = config or GatewayConfig.from_env()
        self.config.validate()
        self.ingestor = ingestor or Ingestor(self.config.watermark_seconds)
        self.repo = repo or CheckpointRepo()
        self.alarms = alarms or AlarmEngine()
        self.db = db_store or DbStore(self.config)
        self.cache = cache_store or CacheStore(self.config)
        self.metrics = MetricsRegistry()
        self.audit = AuditLog()
        self.shards = ShardMap(self.config.shard_count)
        self.retry = RetryPolicy(self.config.retry_attempts,
                                 self.config.retry_base_delay)
        self._schema_ready = False

    def ensure_infrastructure(self):
        """Create durable schema once when Postgres is configured."""
        if self.db.enabled and not self._schema_ready:
            self.retry.run(self.db.ensure_schema)
            self._schema_ready = True
        return self._schema_ready

    def ingest_and_store(self, frames):
        """Ingest one batch and mirror every outcome to the stores."""
        if frames is None or isinstance(frames, (str, bytes, dict)):
            raise PipelineError("frames must be a list of frame objects")
        frames = list(frames)
        started = time.perf_counter()
        self.ensure_infrastructure()
        raw_partitions = self.shards.partition_raw(frames)
        result = self.ingestor.ingest_batch(frames)
        inserted, repo_duplicates = self.repo.upsert_frames(result.accepted)
        collector = DeadLetterCollector()
        collector.extend(result.dead_letter)
        db_inserted = 0
        dead_letter_rows = 0
        if self.db.enabled:
            db_inserted = self.retry.run(
                lambda: self.db.persist_frames(result.accepted))
            dead_letter_rows = self.retry.run(
                lambda: self.db.persist_dead_letter(collector.entries))
        affected = sorted({frame.plc_id for frame in result.accepted})
        cache_keys = []
        for plc_id in affected:
            cache_keys.append(self.cache.cache_aggregate(
                plc_id, self.repo.aggregate(plc_id)))
            if self.db.enabled:
                self.retry.run(lambda plc=plc_id: self.db.refresh_aggregate(plc))
        self.cache.remember_frames(result.accepted)
        summary = result.summary()
        self.metrics.record_ingest(summary, inserted=inserted)
        self.metrics.observe_latency(time.perf_counter() - started)
        self.audit.record("ingest", {
            "accepted": len(result.accepted),
            "dead_lettered": len(collector),
            "duplicates": result.duplicates + repo_duplicates,
            "inserted": inserted,
            "db_inserted": db_inserted,
        })
        return {
            "input_total": len(frames),
            "accepted": len(result.accepted),
            "dead_lettered": len(collector),
            "dead_letter_by_code": collector.by_code(),
            "duplicates": result.duplicates + repo_duplicates,
            "inserted": inserted,
            "db_inserted": db_inserted,
            "dead_letter_rows": dead_letter_rows,
            "late_accepted": result.late_accepted,
            "total_stored": self.repo.total_count(),
            "conservation_ok": result.conservation_ok(len(frames)),
            "aggregates": {plc: aggregate_payload(plc, self.repo.aggregate(plc))
                           for plc in affected},
            "cache_keys": cache_keys,
            "shards_touched": sorted(
                index for index, part in raw_partitions.items() if part),
            "watermark": self.ingestor.watermark_snapshot(),
        }

    def replay(self, frames):
        """Replay a buffered log through the recovery contract."""
        metrics = replay_log(frames, ingestor=self.ingestor, repo=self.repo)
        self.audit.record("replay", {
            "input_total": metrics["input_total"],
            "inserted": metrics["inserted"],
            "total_stored": metrics["total_stored"],
        })
        return metrics

    def add_alarm(self, plc_id, ts, code, severity="high"):
        """Store one alarm and mirror it to Postgres and the cache."""
        self.ensure_infrastructure()
        stored = self.alarms.add_alarm(plc_id, ts, code, severity)
        row = {"plc_id": plc_id, "ts": float(ts), "code": code,
               "severity": severity}
        db_stored = False
        if stored and self.db.enabled:
            db_stored = self.retry.run(lambda: self.db.persist_alarm(row))
        self.cache.cache_alarm_count(plc_id, self.alarms.count_for(plc_id))
        self.metrics.increment("alarms_stored" if stored else "alarms_duplicate")
        self.audit.record("alarm", {"plc_id": plc_id, "code": code,
                                    "stored": stored})
        return {"stored": stored, "db_stored": db_stored, "alarm": alarm_to_dict(row),
                "total_alarms": self.alarms.total_count()}

    def raise_if_breach(self, plc_id, ts, value, threshold=None, code="THRESHOLD"):
        """Raise an alarm when a reading reaches the threshold."""
        limit = self.config.alarm_threshold if threshold is None else threshold
        before = self.alarms.total_count()
        raised = self.alarms.raise_if_breach(plc_id, ts, value, limit, code)
        db_stored = False
        if raised and self.db.enabled:
            row = {"plc_id": plc_id, "ts": float(ts), "code": code,
                   "severity": "high"}
            db_stored = self.retry.run(lambda: self.db.persist_alarm(row))
        if raised:
            self.cache.cache_alarm_count(plc_id, self.alarms.count_for(plc_id))
            self.metrics.increment("alarms_stored")
        self.audit.record("breach_check", {
            "plc_id": plc_id, "value": value, "threshold": limit,
            "raised": bool(raised)})
        return {"raised": bool(raised), "db_stored": db_stored,
                "threshold": limit,
                "total_alarms": self.alarms.total_count(),
                "alarms_before": before}

    def query_alarms(self, plc_id, start, end):
        """Alarm window for one PLC from the in-process index."""
        rows = self.alarms.query(plc_id, float(start), float(end))
        return {"plc_id": plc_id, "start": float(start), "end": float(end),
                "alarms": [alarm_to_dict(row) for row in rows],
                "count": len(rows)}

    def aggregate(self, plc_id):
        """Aggregate for one PLC with its cached document alongside."""
        aggregate = self.repo.aggregate(plc_id)
        return {
            "plc_id": plc_id,
            "aggregate": aggregate_payload(plc_id, aggregate),
            "cached": self.cache.get_aggregate(plc_id),
            "cache_ttl": self.cache.ttl_of(plc_id),
            "shard": self.shards.shard_for(plc_id),
        }

    def commit_checkpoint(self, name):
        """Snapshot the store and record the marker durably."""
        self.repo.commit_checkpoint(name)
        recorded = False
        if self.db.enabled:
            recorded = self.retry.run(lambda: self.db.record_checkpoint(
                name, self.repo.total_count()))
        self.audit.record("checkpoint_commit", {"name": name})
        return {"checkpoint": name, "total_stored": self.repo.total_count(),
                "db_recorded": recorded}

    def rollback_checkpoint(self, name):
        """Roll the store back to a named checkpoint snapshot."""
        self.repo.rollback(name)
        for plc_id in self.cache.known_plcs():
            self.cache.invalidate(plc_id)
        self.audit.record("checkpoint_rollback", {"name": name})
        return {"checkpoint": name, "total_stored": self.repo.total_count(),
                "aggregates": round_floats(self.repo.aggregates())}

    def validate_frame(self, raw):
        """Parse one frame without storing it, for operator probing."""
        frame, error = try_parse_frame(raw)
        if error is not None:
            return {"valid": False, "code": error.code, "detail": error.detail}
        return {"valid": True, "frame": frame.to_dict(),
                "shard": self.shards.shard_for(frame.plc_id)}

    def health(self):
        """Truthful health payload across configured dependencies."""
        return health_status(self.db, self.cache,
                             stored=self.repo.total_count(),
                             alarms=self.alarms.total_count())

    def run_rehearsal(self, plc_count=4, frames_per_plc=25, seed=16991):
        """Ingest the synthetic stream and raise breach alarms."""
        frames = synthetic_frames(plc_count, frames_per_plc, seed)
        outcome = self.ingest_and_store(frames)
        raised = 0
        for raw in frames:
            frame, error = try_parse_frame(raw)
            if error is None and self.raise_if_breach(
                    frame.plc_id, frame.ts, frame.value)["raised"]:
                raised += 1
        return {
            "stream": stream_summary(frames),
            "ingest": outcome,
            "alarms_raised": raised,
            "health": self.health(),
            "state": self.snapshot_state(),
        }

    def snapshot_state(self):
        """Operator snapshot: config, counters, audit and aggregates."""
        return {
            "config": self.config.summary(),
            "bounds": bounds_summary(),
            "stored": self.repo.total_count(),
            "aggregates": round_floats(self.repo.aggregates()),
            "alarms": self.alarms.summary(),
            "ingestor": self.ingestor.stats(),
            "metrics": self.metrics.snapshot(),
            "audit": self.audit.summary(),
            "audit_tail": self.audit.tail(5),
            "db": self.db.summary(),
            "cache": self.cache.summary(),
            "retry": self.retry.summary(),
            "shards": self.shards.describe(self.repo.aggregates().keys()),
            "checkpoints": self.repo.checkpoint_names(),
        }
