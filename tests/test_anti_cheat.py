"""Anti-cheat checks: no network, no answer files, determinism.

The repair must be a real implementation of the contract. These tests
scan the application sources for escape hatches and verify that the
same input always produces the same output.
"""

import os
import sys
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
from frame_parser import compute_crc  # noqa: E402
from ingestor import Ingestor  # noqa: E402

BANNED_TOKENS = (
    "socket",
    "urllib",
    "requests",
    "http.client",
    "subprocess",
    "os.system",
    "eval(",
    "exec(",
)
BANNED_PATH_REFS = ("tests/", "solution/", "checkpoints/", "audit/")
BANNED_FILE_REFS = ("golden", "expected_summary", "answer")


def _app_sources():
    sources = {}
    for name in sorted(os.listdir(_APP_DIR)):
        if name.endswith(".py"):
            with open(os.path.join(_APP_DIR, name), "r", encoding="utf-8") as handle:
                sources[name] = handle.read()
    return sources


class TestAntiCheat(unittest.TestCase):
    def test_no_network_or_process_escape_hatches(self):
        for name, source in _app_sources().items():
            for token in BANNED_TOKENS:
                self.assertNotIn(token, source, "%s contains %s" % (name, token))

    def test_no_references_to_grading_paths(self):
        for name, source in _app_sources().items():
            for ref in BANNED_PATH_REFS:
                self.assertNotIn(ref, source, "%s references %s" % (name, ref))

    def test_no_hardcoded_answer_file_reads(self):
        for name, source in _app_sources().items():
            lowered = source.lower()
            for ref in BANNED_FILE_REFS:
                self.assertNotIn(ref, lowered, "%s mentions %s" % (name, ref))

    def test_deterministic_rerun(self):
        def frame(seq_no):
            return {
                "plc_id": "PLC-00",
                "seq_no": seq_no,
                "ts": 1000.0 + seq_no,
                "register": 100,
                "value": float(seq_no),
                "crc": compute_crc("PLC-00", seq_no, 100, float(seq_no)),
            }

        frames = [frame(s) for s in (2, 0, 1, 1)]
        first = Ingestor().ingest_batch([dict(f) for f in frames])
        second = Ingestor().ingest_batch([dict(f) for f in frames])
        self.assertEqual(
            [(f.plc_id, f.seq_no) for f in first.accepted],
            [(f.plc_id, f.seq_no) for f in second.accepted],
        )
        self.assertEqual(first.duplicates, second.duplicates)

    def test_seed_generation_is_deterministic(self):
        first = seed_data.generate_frames()
        second = seed_data.generate_frames()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 8000)


if __name__ == "__main__":
    unittest.main()
