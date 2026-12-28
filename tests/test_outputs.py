"""Behavior tests for the PLC telemetry recovery contract.

Every test asserts observable behavior only: conservation, ordering,
quarantine codes, idempotent replay, rollback and inclusive alarm
boundaries. The unmodified baseline must fail this suite; a correct
repair must pass all of it.
"""

import os
import sys
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_APP_DIR = os.environ.get(
    "TELEMETRY_APP_DIR", os.path.join(_REPO, "environment", "app")
)
_FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(_APP_DIR)), "fixtures")
for _path in (_APP_DIR, _FIXTURES_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import seed_data  # noqa: E402
from alarm_engine import AlarmEngine  # noqa: E402
from checkpoint_repo import CheckpointRepo  # noqa: E402
from frame_parser import FrameError, compute_crc, parse_frame  # noqa: E402
from ingestor import Ingestor  # noqa: E402
from recovery_cli import replay_log  # noqa: E402


def make_frame(plc_id="PLC-00", seq_no=0, ts=1000.0, register=100, value=10.0):
    return {
        "plc_id": plc_id,
        "seq_no": seq_no,
        "ts": ts,
        "register": register,
        "value": value,
        "crc": compute_crc(plc_id, seq_no, register, value),
    }


def poison_crc(plc_id="PLC-00", seq_no=99, ts=1000.0):
    frame = make_frame(plc_id, seq_no, ts)
    frame["crc"] = frame["crc"] ^ 0x5A5A
    return frame


class TestReorder(unittest.TestCase):
    def test_out_of_order_frames_are_reordered_not_dropped(self):
        frames = [make_frame(seq_no=s, ts=1000.0 + s) for s in (3, 1, 4, 0, 2)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual([f.seq_no for f in result.accepted], [0, 1, 2, 3, 4])
        self.assertEqual(result.total_accounted, 5)

    def test_multi_plc_ordering_grouped_by_plc_then_seq(self):
        frames = [
            make_frame("PLC-01", 1, 1001.0),
            make_frame("PLC-00", 2, 1002.0),
            make_frame("PLC-01", 0, 1000.0),
            make_frame("PLC-00", 0, 1000.0),
            make_frame("PLC-00", 1, 1001.0),
        ]
        result = Ingestor().ingest_batch(frames)
        keys = [(f.plc_id, f.seq_no) for f in result.accepted]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), 5)

    def test_watermark_edge_frame_is_not_late(self):
        ingestor = Ingestor(watermark_seconds=5.0)
        frames = [make_frame(seq_no=2, ts=100.0), make_frame(seq_no=1, ts=95.0)]
        result = ingestor.ingest_batch(frames)
        self.assertEqual(len(result.accepted), 2)
        self.assertEqual(result.late_accepted, 0)

    def test_frame_older_than_watermark_is_late_but_accepted(self):
        ingestor = Ingestor(watermark_seconds=5.0)
        frames = [make_frame(seq_no=2, ts=100.0), make_frame(seq_no=1, ts=94.999)]
        result = ingestor.ingest_batch(frames)
        self.assertEqual(len(result.accepted), 2)
        self.assertEqual(result.late_accepted, 1)

    def test_default_watermark_is_five_seconds(self):
        frames = [make_frame(seq_no=2, ts=100.0), make_frame(seq_no=1, ts=95.5)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(result.late_accepted, 0)
        self.assertEqual(len(result.accepted), 2)

    def test_duplicate_within_batch_counted_once(self):
        frame = make_frame(seq_no=1)
        result = Ingestor().ingest_batch([frame, dict(frame), make_frame(seq_no=2)])
        self.assertEqual(len(result.accepted), 2)
        self.assertEqual(result.duplicates, 1)
        self.assertEqual(result.total_accounted, 3)

    def test_duplicate_across_batches_counted(self):
        ingestor = Ingestor()
        ingestor.ingest_batch([make_frame(seq_no=1)])
        result = ingestor.ingest_batch([make_frame(seq_no=1), make_frame(seq_no=2)])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.duplicates, 1)

    def test_empty_batch(self):
        result = Ingestor().ingest_batch([])
        self.assertEqual(result.accepted, [])
        self.assertEqual(result.dead_letter, [])
        self.assertEqual(result.duplicates, 0)
        self.assertEqual(result.total_accounted, 0)


class TestPoison(unittest.TestCase):
    def test_poison_frame_quarantined_batch_continues(self):
        frames = [make_frame(seq_no=0), poison_crc(seq_no=1), make_frame(seq_no=2)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual([f.seq_no for f in result.accepted], [0, 2])
        self.assertEqual(len(result.dead_letter), 1)
        self.assertEqual(result.dead_letter[0]["code"], "CRC_MISMATCH")
        self.assertEqual(result.total_accounted, 3)

    def test_all_poison_batch(self):
        frames = [poison_crc(seq_no=s) for s in range(4)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(result.accepted, [])
        self.assertEqual(len(result.dead_letter), 4)
        self.assertEqual(result.total_accounted, 4)

    def test_diagnostic_codes_for_each_fault(self):
        bad_register = make_frame(seq_no=1, register=99999)
        bad_value = make_frame(seq_no=2, value=99999.0)
        missing = make_frame(seq_no=3)
        del missing["value"]
        frames = [poison_crc(seq_no=0), bad_register, bad_value, missing,
                  make_frame(seq_no=4)]
        result = Ingestor().ingest_batch(frames)
        codes = sorted(entry["code"] for entry in result.dead_letter)
        self.assertEqual(
            codes, ["BAD_REGISTER", "BAD_VALUE", "CRC_MISMATCH", "MISSING_FIELD"]
        )
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.total_accounted, 5)

    def test_poison_repeat_is_dead_lettered_again_not_duplicate(self):
        frame = poison_crc(seq_no=7)
        result = Ingestor().ingest_batch([frame, dict(frame)])
        self.assertEqual(len(result.dead_letter), 2)
        self.assertEqual(result.duplicates, 0)


class TestParserBoundaries(unittest.TestCase):
    def test_register_bounds_inclusive(self):
        self.assertEqual(parse_frame(make_frame(register=0)).register, 0)
        self.assertEqual(parse_frame(make_frame(register=9999)).register, 9999)
        with self.assertRaises(FrameError) as ctx:
            parse_frame(make_frame(register=10000))
        self.assertEqual(ctx.exception.code, "BAD_REGISTER")
        with self.assertRaises(FrameError):
            parse_frame(make_frame(register=-1))

    def test_value_bounds_inclusive(self):
        self.assertEqual(parse_frame(make_frame(value=1000.0)).value, 1000.0)
        self.assertEqual(parse_frame(make_frame(value=-1000.0)).value, -1000.0)
        with self.assertRaises(FrameError) as ctx:
            parse_frame(make_frame(value=1000.001))
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_negative_seq_rejected(self):
        with self.assertRaises(FrameError) as ctx:
            parse_frame(make_frame(seq_no=-1))
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_missing_field_code(self):
        frame = make_frame()
        del frame["crc"]
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "MISSING_FIELD")


class TestCheckpoint(unittest.TestCase):
    def _frames(self, count=5):
        result = Ingestor().ingest_batch(
            [make_frame(seq_no=s, ts=1000.0 + s, value=float(s)) for s in range(count)]
        )
        return result.accepted

    def test_replay_is_idempotent(self):
        repo = CheckpointRepo()
        frames = self._frames()
        inserted, duplicates = repo.upsert_frames(frames)
        self.assertEqual((inserted, duplicates), (5, 0))
        before = repo.aggregate("PLC-00")
        inserted, duplicates = repo.replay(frames)
        self.assertEqual((inserted, duplicates), (0, 5))
        self.assertEqual(repo.aggregate("PLC-00"), before)
        self.assertEqual(repo.total_count(), 5)

    def test_aggregate_values(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames())
        agg = repo.aggregate("PLC-00")
        self.assertEqual(agg["count"], 5)
        self.assertAlmostEqual(agg["sum_value"], 10.0)
        self.assertEqual(agg["max_seq"], 4)

    def test_unknown_plc_aggregate_is_zero(self):
        agg = CheckpointRepo().aggregate("PLC-99")
        self.assertEqual(agg, {"count": 0, "sum_value": 0.0, "max_seq": -1})

    def test_rollback_restores_frames_and_aggregates(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames(3))
        repo.commit_checkpoint("cp1")
        repo.upsert_frames(self._frames(5)[3:])
        self.assertEqual(repo.total_count(), 5)
        repo.rollback("cp1")
        self.assertEqual(repo.total_count(), 3)
        agg = repo.aggregate("PLC-00")
        self.assertEqual(agg["count"], 3)
        self.assertAlmostEqual(agg["sum_value"], 3.0)
        self.assertEqual(agg["max_seq"], 2)

    def test_rollback_unknown_checkpoint_raises(self):
        with self.assertRaises(KeyError):
            CheckpointRepo().rollback("nope")

    def test_replay_after_rollback_reinserts(self):
        repo = CheckpointRepo()
        frames = self._frames(3)
        repo.upsert_frames(frames)
        repo.commit_checkpoint("cp1")
        repo.rollback("cp1")
        inserted, duplicates = repo.replay(frames)
        self.assertEqual((inserted, duplicates), (0, 3))
        self.assertEqual(repo.total_count(), 3)


class TestAlarm(unittest.TestCase):
    def _engine(self):
        engine = AlarmEngine()
        for ts, code in [(30.0, "B"), (10.0, "A"), (20.0, "C"), (20.0, "A")]:
            engine.add_alarm("PLC-00", ts, code)
        engine.add_alarm("PLC-01", 15.0, "A")
        return engine

    def test_query_bounds_inclusive_and_sorted(self):
        engine = self._engine()
        rows = engine.query("PLC-00", 10.0, 30.0)
        self.assertEqual(
            [(r["ts"], r["code"]) for r in rows],
            [(10.0, "A"), (20.0, "A"), (20.0, "C"), (30.0, "B")],
        )

    def test_query_exact_edge_single_point(self):
        engine = self._engine()
        rows = engine.query("PLC-00", 20.0, 20.0)
        self.assertEqual(len(rows), 2)

    def test_query_isolates_plc(self):
        engine = self._engine()
        rows = engine.query("PLC-01", 0.0, 100.0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["plc_id"], "PLC-01")
        self.assertEqual(engine.query("PLC-02", 0.0, 100.0), [])

    def test_duplicate_alarm_deduplicated(self):
        engine = AlarmEngine()
        self.assertTrue(engine.add_alarm("PLC-00", 10.0, "A"))
        self.assertFalse(engine.add_alarm("PLC-00", 10.0, "A"))
        self.assertEqual(len(engine.query("PLC-00", 0.0, 20.0)), 1)

    def test_threshold_equality_raises_alarm(self):
        engine = AlarmEngine()
        self.assertTrue(engine.raise_if_breach("PLC-00", 10.0, 90.0, 90.0))
        self.assertFalse(engine.raise_if_breach("PLC-00", 11.0, 89.999, 90.0))
        self.assertEqual(len(engine.query("PLC-00", 0.0, 20.0)), 1)


class TestRecoverySeed(unittest.TestCase):
    def test_seed_parity_and_conservation(self):
        frames = seed_data.generate_frames()
        expected = seed_data.expected_summary()
        self.assertEqual(len(frames), 8000)
        metrics = replay_log(frames)
        self.assertTrue(metrics["conservation_ok"])
        self.assertEqual(metrics["accepted"], expected["valid"])
        self.assertEqual(metrics["dead_lettered"], expected["dead_lettered"])
        self.assertEqual(metrics["total_stored"], expected["valid"])
        for plc_id, agg in expected["aggregates"].items():
            got = metrics["aggregates"][plc_id]
            self.assertEqual(got["count"], agg["count"])
            self.assertAlmostEqual(got["sum_value"], agg["sum_value"], places=3)
            self.assertEqual(got["max_seq"], agg["max_seq"])

    def test_seed_dead_letter_codes_match_expected(self):
        frames = seed_data.generate_frames()
        expected = seed_data.expected_summary()
        result = Ingestor().ingest_batch(frames)
        by_code = {}
        for entry in result.dead_letter:
            by_code[entry["code"]] = by_code.get(entry["code"], 0) + 1
        self.assertEqual(by_code, expected["dead_by_code"])
        self.assertEqual(result.total_accounted, 8000)

    def test_double_replay_zero_duplicates_stored(self):
        frames = seed_data.generate_frames()
        ingestor = Ingestor()
        repo = CheckpointRepo()
        first = replay_log(frames, ingestor=ingestor, repo=repo)
        second = replay_log(frames, ingestor=ingestor, repo=repo)
        third = replay_log(frames, ingestor=ingestor, repo=repo)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(third["inserted"], 0)
        self.assertEqual(second["total_stored"], first["total_stored"])
        self.assertEqual(second["aggregates"], first["aggregates"])
        self.assertTrue(second["conservation_ok"])

    def test_recovery_under_twenty_seconds(self):
        frames = seed_data.generate_frames()
        started = time.perf_counter()
        metrics = replay_log(frames)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 20.0)
        self.assertTrue(metrics["conservation_ok"])


if __name__ == "__main__":
    unittest.main()
