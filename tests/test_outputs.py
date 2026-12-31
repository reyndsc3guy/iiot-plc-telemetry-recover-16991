"""Behavior tests for the PLC telemetry recovery contract.

Every test asserts observable behavior only: conservation, ordering,
quarantine codes, watermark edges, idempotent replay, rollback and
inclusive alarm boundaries. The unmodified baseline must fail this
suite; a correct repair must pass all of it, offline and live."""

import os
import sys
import time
import unittest
import zlib


def _bootstrap():
    here = os.path.dirname(os.path.abspath(__file__))
    src_candidates = [os.environ.get("TELEMETRY_SRC_DIR", ""),
                      os.path.join(here, "..", "src"), "/app/src",
                      os.path.join(os.getcwd(), "src")]
    fixture_candidates = [os.environ.get("TELEMETRY_FIXTURES_DIR", ""),
                          os.path.join(here, "..", "fixtures"),
                          "/app/fixtures",
                          os.path.join(os.getcwd(), "fixtures")]
    for candidate in src_candidates + fixture_candidates:
        if candidate and os.path.isdir(candidate):
            path = os.path.abspath(candidate)
            if path not in sys.path:
                sys.path.insert(0, path)


_bootstrap()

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

    def test_reverse_order_batch_fully_accepted(self):
        frames = [make_frame(seq_no=s, ts=1000.0 + s) for s in range(49, -1, -1)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(len(result.accepted), 50)
        self.assertEqual([f.seq_no for f in result.accepted], list(range(50)))

    def test_same_seq_different_plc_not_duplicate(self):
        frames = [make_frame("PLC-00", 1), make_frame("PLC-01", 1),
                  make_frame("PLC-02", 1)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(len(result.accepted), 3)
        self.assertEqual(result.duplicates, 0)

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

    def test_zero_watermark_any_older_frame_is_late(self):
        ingestor = Ingestor(watermark_seconds=0.0)
        frames = [make_frame(seq_no=2, ts=100.0), make_frame(seq_no=1, ts=99.0),
                  make_frame(seq_no=3, ts=100.0)]
        result = ingestor.ingest_batch(frames)
        self.assertEqual(result.late_accepted, 1)
        self.assertEqual(len(result.accepted), 3)

    def test_watermark_state_carries_across_batches(self):
        ingestor = Ingestor(watermark_seconds=5.0)
        ingestor.ingest_batch([make_frame(seq_no=0, ts=1000.0)])
        result = ingestor.ingest_batch([make_frame(seq_no=1, ts=900.0)])
        self.assertEqual(result.late_accepted, 1)
        self.assertEqual(len(result.accepted), 1)

    def test_watermark_max_never_regresses(self):
        ingestor = Ingestor(watermark_seconds=5.0)
        frames = [make_frame(seq_no=0, ts=100.0),
                  make_frame(seq_no=1, ts=96.0),
                  make_frame(seq_no=2, ts=94.0)]
        result = ingestor.ingest_batch(frames)
        self.assertEqual(result.late_accepted, 1)
        self.assertEqual(len(result.accepted), 3)

    def test_negative_watermark_rejected(self):
        with self.assertRaises(ValueError):
            Ingestor(watermark_seconds=-1.0)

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

    def test_triple_duplicate_counts_two(self):
        frame = make_frame(seq_no=1)
        result = Ingestor().ingest_batch([frame, dict(frame), dict(frame)])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.duplicates, 2)
        self.assertEqual(result.total_accounted, 3)

    def test_duplicate_with_different_value_still_duplicate(self):
        first = make_frame(seq_no=1, value=10.0)
        second = make_frame(seq_no=1, value=20.0)
        result = Ingestor().ingest_batch([first, second])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.accepted[0].value, 10.0)
        self.assertEqual(result.duplicates, 1)

    def test_empty_batch(self):
        result = Ingestor().ingest_batch([])
        self.assertEqual(result.accepted, [])
        self.assertEqual(result.dead_letter, [])
        self.assertEqual(result.duplicates, 0)
        self.assertEqual(result.late_accepted, 0)
        self.assertEqual(result.total_accounted, 0)

    def test_conservation_mixed_batch(self):
        frames = [make_frame(seq_no=0), poison_crc(seq_no=1),
                  make_frame(seq_no=2), make_frame(seq_no=2),
                  make_frame(seq_no=1, ts=999.0)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(result.total_accounted, 5)
        self.assertTrue(result.conservation_ok(5))


class TestPoison(unittest.TestCase):
    def test_poison_frame_quarantined_batch_continues(self):
        frames = [make_frame(seq_no=0), poison_crc(seq_no=1), make_frame(seq_no=2)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual([f.seq_no for f in result.accepted], [0, 2])
        self.assertEqual(len(result.dead_letter), 1)
        self.assertEqual(result.dead_letter[0]["code"], "CRC_MISMATCH")
        self.assertEqual(result.total_accounted, 3)

    def test_poison_first_frame_does_not_block_batch(self):
        frames = [poison_crc(seq_no=0), make_frame(seq_no=1), make_frame(seq_no=2)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual([f.seq_no for f in result.accepted], [1, 2])
        self.assertEqual(len(result.dead_letter), 1)

    def test_poison_last_frame_quarantined(self):
        frames = [make_frame(seq_no=0), make_frame(seq_no=1), poison_crc(seq_no=2)]
        result = Ingestor().ingest_batch(frames)
        self.assertEqual(len(result.accepted), 2)
        self.assertEqual(len(result.dead_letter), 1)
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
            codes, ["BAD_REGISTER", "BAD_VALUE", "CRC_MISMATCH", "MISSING_FIELD"])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.total_accounted, 5)

    def test_dead_letter_entry_shape(self):
        result = Ingestor().ingest_batch([poison_crc(seq_no=7)])
        entry = result.dead_letter[0]
        self.assertEqual(set(entry.keys()), {"frame", "code", "detail"})
        self.assertEqual(entry["frame"]["seq_no"], 7)
        self.assertTrue(entry["detail"])

    def test_poison_repeat_is_dead_lettered_again_not_duplicate(self):
        frame = poison_crc(seq_no=7)
        result = Ingestor().ingest_batch([frame, dict(frame)])
        self.assertEqual(len(result.dead_letter), 2)
        self.assertEqual(result.duplicates, 0)

    def test_valid_after_poison_same_key_accepted(self):
        result = Ingestor().ingest_batch([poison_crc(seq_no=7),
                                          make_frame(seq_no=7)])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(len(result.dead_letter), 1)
        self.assertEqual(result.duplicates, 0)

    def test_non_dict_frame_quarantined(self):
        result = Ingestor().ingest_batch([make_frame(seq_no=0), "junk", None,
                                          make_frame(seq_no=1)])
        self.assertEqual(len(result.accepted), 2)
        self.assertEqual(len(result.dead_letter), 2)
        self.assertEqual(result.total_accounted, 4)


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
        with self.assertRaises(FrameError):
            parse_frame(make_frame(value=-1000.001))

    def test_negative_seq_rejected(self):
        with self.assertRaises(FrameError) as ctx:
            parse_frame(make_frame(seq_no=-1))
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_zero_seq_accepted(self):
        self.assertEqual(parse_frame(make_frame(seq_no=0)).seq_no, 0)

    def test_missing_field_code(self):
        for field in ("plc_id", "seq_no", "ts", "register", "value", "crc"):
            frame = make_frame()
            del frame[field]
            with self.assertRaises(FrameError) as ctx:
                parse_frame(frame)
            self.assertEqual(ctx.exception.code, "MISSING_FIELD", field)

    def test_null_field_is_missing(self):
        frame = make_frame()
        frame["value"] = None
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "MISSING_FIELD")

    def test_empty_plc_id_rejected(self):
        frame = make_frame(plc_id="")
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "MISSING_FIELD")

    def test_boolean_register_rejected(self):
        frame = make_frame()
        frame["register"] = True
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_REGISTER")

    def test_boolean_value_rejected(self):
        frame = make_frame()
        frame["value"] = True
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_nan_value_rejected(self):
        frame = make_frame()
        frame["value"] = float("nan")
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_infinite_ts_rejected(self):
        frame = make_frame()
        frame["ts"] = float("inf")
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_validation_order_register_before_value_and_crc(self):
        frame = make_frame(register=99999, value=99999.0)
        frame["crc"] = frame["crc"] ^ 0x1234
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_REGISTER")

    def test_validation_order_value_before_crc(self):
        frame = make_frame(value=99999.0)
        frame["crc"] = frame["crc"] ^ 0x1234
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "BAD_VALUE")

    def test_validation_order_missing_before_register(self):
        frame = make_frame(register=99999)
        del frame["ts"]
        with self.assertRaises(FrameError) as ctx:
            parse_frame(frame)
        self.assertEqual(ctx.exception.code, "MISSING_FIELD")

    def test_crc_mismatch_code(self):
        with self.assertRaises(FrameError) as ctx:
            parse_frame(poison_crc())
        self.assertEqual(ctx.exception.code, "CRC_MISMATCH")

    def test_crc_uses_three_decimal_value(self):
        frame = make_frame(value=10.5)
        self.assertEqual(frame["crc"], compute_crc("PLC-00", 0, 100, 10.500))
        self.assertEqual(parse_frame(frame).value, 10.5)

    def test_crc_known_vector(self):
        expected = zlib.crc32("PLC-00|0|100|10.000".encode("utf-8")) & 0xFFFF
        self.assertEqual(compute_crc("PLC-00", 0, 100, 10.0), expected)
        frame = make_frame(value=10.0)
        frame["crc"] = expected
        self.assertEqual(parse_frame(frame).crc, expected)

    def test_parsed_frame_fields(self):
        frame = parse_frame(make_frame("PLC-07", 42, 1234.5, 555, -3.25))
        self.assertEqual(frame.plc_id, "PLC-07")
        self.assertEqual(frame.seq_no, 42)
        self.assertEqual(frame.ts, 1234.5)
        self.assertEqual(frame.register, 555)
        self.assertEqual(frame.value, -3.25)
        self.assertEqual(frame.key, ("PLC-07", 42))


class TestCheckpoint(unittest.TestCase):
    def _frames(self, count=5, plc_id="PLC-00"):
        result = Ingestor().ingest_batch(
            [make_frame(plc_id, s, 1000.0 + s, value=float(s))
             for s in range(count)])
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

    def test_partial_overlap_upsert(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames(5))
        more = Ingestor().ingest_batch(
            [make_frame(seq_no=s, ts=1000.0 + s, value=float(s))
             for s in range(3, 8)]).accepted
        inserted, duplicates = repo.upsert_frames(more)
        self.assertEqual((inserted, duplicates), (3, 2))
        self.assertEqual(repo.total_count(), 8)

    def test_aggregate_values(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames())
        agg = repo.aggregate("PLC-00")
        self.assertEqual(agg["count"], 5)
        self.assertAlmostEqual(agg["sum_value"], 10.0)
        self.assertEqual(agg["max_seq"], 4)

    def test_aggregate_per_plc_isolated(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames(3, "PLC-00"))
        repo.upsert_frames(self._frames(2, "PLC-01"))
        self.assertEqual(repo.aggregate("PLC-00")["count"], 3)
        self.assertEqual(repo.aggregate("PLC-01")["count"], 2)
        self.assertEqual(repo.total_count(), 5)
        self.assertEqual(sorted(repo.aggregates().keys()), ["PLC-00", "PLC-01"])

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

    def test_replay_after_rollback_to_same_point_inserts_zero(self):
        repo = CheckpointRepo()
        frames = self._frames(3)
        repo.upsert_frames(frames)
        repo.commit_checkpoint("cp1")
        repo.rollback("cp1")
        inserted, duplicates = repo.replay(frames)
        self.assertEqual((inserted, duplicates), (0, 3))
        self.assertEqual(repo.total_count(), 3)

    def test_frames_added_after_checkpoint_reinsert_after_rollback(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames(3))
        repo.commit_checkpoint("cp1")
        extra = self._frames(5)[3:]
        repo.upsert_frames(extra)
        repo.rollback("cp1")
        inserted, duplicates = repo.upsert_frames(extra)
        self.assertEqual((inserted, duplicates), (2, 0))
        self.assertEqual(repo.total_count(), 5)

    def test_multiple_checkpoints_independent(self):
        repo = CheckpointRepo()
        repo.upsert_frames(self._frames(2))
        repo.commit_checkpoint("early")
        repo.upsert_frames(self._frames(4)[2:])
        repo.commit_checkpoint("late")
        repo.rollback("early")
        self.assertEqual(repo.total_count(), 2)
        repo.rollback("late")
        self.assertEqual(repo.total_count(), 4)

    def test_empty_upsert(self):
        repo = CheckpointRepo()
        self.assertEqual(repo.upsert_frames([]), (0, 0))
        self.assertEqual(repo.total_count(), 0)

    def test_duplicate_inside_one_upsert_call(self):
        repo = CheckpointRepo()
        frames = self._frames(3)
        inserted, duplicates = repo.upsert_frames(frames + frames[:1])
        self.assertEqual((inserted, duplicates), (3, 1))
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
            [(10.0, "A"), (20.0, "A"), (20.0, "C"), (30.0, "B")])

    def test_query_exact_edge_single_point(self):
        rows = self._engine().query("PLC-00", 20.0, 20.0)
        self.assertEqual(len(rows), 2)

    def test_query_excludes_outside_window(self):
        rows = self._engine().query("PLC-00", 10.001, 29.999)
        self.assertEqual([(r["ts"], r["code"]) for r in rows],
                         [(20.0, "A"), (20.0, "C")])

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
        self.assertEqual(engine.total_count(), 1)

    def test_same_ts_different_code_both_stored(self):
        engine = AlarmEngine()
        self.assertTrue(engine.add_alarm("PLC-00", 10.0, "A"))
        self.assertTrue(engine.add_alarm("PLC-00", 10.0, "B"))
        self.assertEqual(engine.total_count(), 2)

    def test_same_code_different_plc_both_stored(self):
        engine = AlarmEngine()
        self.assertTrue(engine.add_alarm("PLC-00", 10.0, "A"))
        self.assertTrue(engine.add_alarm("PLC-01", 10.0, "A"))
        self.assertEqual(engine.total_count(), 2)

    def test_alarm_row_shape_and_severity(self):
        engine = AlarmEngine()
        engine.add_alarm("PLC-00", 10, "A", severity="critical")
        row = engine.query("PLC-00", 0.0, 20.0)[0]
        self.assertEqual(row, {"plc_id": "PLC-00", "ts": 10.0,
                               "code": "A", "severity": "critical"})

    def test_default_severity_high(self):
        engine = AlarmEngine()
        engine.add_alarm("PLC-00", 10.0, "A")
        self.assertEqual(engine.query("PLC-00", 0.0, 20.0)[0]["severity"], "high")

    def test_threshold_equality_raises_alarm(self):
        engine = AlarmEngine()
        self.assertTrue(engine.raise_if_breach("PLC-00", 10.0, 90.0, 90.0))
        self.assertFalse(engine.raise_if_breach("PLC-00", 11.0, 89.999, 90.0))
        self.assertEqual(len(engine.query("PLC-00", 0.0, 20.0)), 1)

    def test_threshold_above_raises_below_does_not(self):
        engine = AlarmEngine()
        self.assertTrue(engine.raise_if_breach("PLC-00", 10.0, 91.0, 90.0))
        self.assertFalse(engine.raise_if_breach("PLC-00", 11.0, 0.0, 90.0))
        self.assertEqual(engine.total_count(), 1)

    def test_repeated_breach_same_identity_deduplicated(self):
        engine = AlarmEngine()
        self.assertTrue(engine.raise_if_breach("PLC-00", 10.0, 95.0, 90.0))
        self.assertFalse(engine.raise_if_breach("PLC-00", 10.0, 96.0, 90.0))
        self.assertEqual(engine.total_count(), 1)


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
        self.assertEqual(metrics["inserted"], expected["valid"])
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

    def test_seed_accepted_sorted(self):
        result = Ingestor().ingest_batch(seed_data.generate_frames())
        keys = [(f.plc_id, f.seq_no) for f in result.accepted]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(keys)), len(keys))

    def test_double_replay_zero_inserted(self):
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
        self.assertTrue(third["conservation_ok"])

    def test_fresh_ingestor_replay_into_same_repo_inserts_zero(self):
        frames = seed_data.generate_frames()
        repo = CheckpointRepo()
        first = replay_log(frames, repo=repo)
        second = replay_log(frames, repo=repo)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["accepted"], first["accepted"])
        self.assertEqual(second["duplicates"], first["accepted"])
        self.assertEqual(second["total_stored"], first["total_stored"])

    def test_replay_log_field_set(self):
        metrics = replay_log([make_frame(seq_no=0)])
        self.assertEqual(set(metrics.keys()), {
            "input_total", "accepted", "dead_lettered", "duplicates",
            "inserted", "late_accepted", "total_stored", "aggregates",
            "elapsed_s", "conservation_ok"})

    def test_replay_empty_log(self):
        metrics = replay_log([])
        self.assertEqual(metrics["input_total"], 0)
        self.assertEqual(metrics["accepted"], 0)
        self.assertTrue(metrics["conservation_ok"])

    def test_recovery_under_twenty_seconds(self):
        frames = seed_data.generate_frames()
        started = time.perf_counter()
        metrics = replay_log(frames)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 20.0)
        self.assertTrue(metrics["conservation_ok"])


if __name__ == "__main__":
    unittest.main()
