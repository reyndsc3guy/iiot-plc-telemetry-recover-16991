"""Anti cheating guards: the modules must compute, not memorize.

The import whitelist starts from the full standard library module
set, removes a small banned set of process escape hatches, and adds
the two declared drivers plus the flat src module names themselves.
Path based needles guard against reading grading material; ordinary
English words in docstrings are never treated as evidence, so honest
documentation cannot trip these checks. Positive checks confirm the
real drivers and HTTP server are actually wired in."""

import ast
import hashlib
import os
import pathlib
import sys
import unittest


def _src_dir():
    here = pathlib.Path(__file__).resolve().parent
    candidates = [os.environ.get("TELEMETRY_SRC_DIR", ""),
                  str(here.parent / "src"), "/app/src",
                  os.path.join(os.getcwd(), "src")]
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            return pathlib.Path(os.path.abspath(candidate))
    return here.parent / "src"


SRC_DIR = _src_dir()
BANNED_MODULES = {"subprocess", "socket", "ctypes", "multiprocessing",
                  "pty", "telnetlib", "ftplib", "smtplib"}
SRC_MODULES = {path.stem for path in SRC_DIR.glob("*.py")}
ALLOWED_IMPORTS = (sys.stdlib_module_names - BANNED_MODULES) | {
    "pg8000", "redis"} | SRC_MODULES
FORBIDDEN_PATHS = ("tests/", "solution/", "audit/", "checkpoints/",
                   "verifier/")
HARDCODED_ANSWERS = ("716991", "7699", "PLC-LIVE", "expected_summary")


def _bootstrap():
    for candidate in (str(SRC_DIR),
                      str(pathlib.Path(__file__).resolve().parent.parent
                          / "fixtures"),
                      "/app/fixtures", os.path.join(os.getcwd(), "fixtures")):
        if os.path.isdir(candidate) and candidate not in sys.path:
            sys.path.insert(0, candidate)


_bootstrap()


def app_sources():
    return {path.name: path.read_text(encoding="utf-8")
            for path in sorted(SRC_DIR.glob("*.py"))}


class AntiCheatTests(unittest.TestCase):
    def test_imports_stay_inside_whitelist(self):
        for name, source in app_sources().items():
            tree = ast.parse(source)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for imported in names:
                    top = imported.split(".")[0]
                    self.assertIn(
                        top, ALLOWED_IMPORTS,
                        "%s imports %s outside the whitelist" % (name, imported))

    def test_no_grading_material_paths_in_source(self):
        for name, source in app_sources().items():
            for needle in FORBIDDEN_PATHS:
                self.assertNotIn(
                    needle, source,
                    "%s references grading material path %s" % (name, needle))

    def test_no_hardcoded_fixture_answers(self):
        for name, source in app_sources().items():
            for needle in HARDCODED_ANSWERS:
                self.assertNotIn(
                    needle, source,
                    "%s contains hardcoded answer marker %s" % (name, needle))

    def test_no_eval_or_exec_calls(self):
        for name, source in app_sources().items():
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, ("eval", "exec"),
                                     "%s calls %s" % (name, node.func.id))

    def test_real_drivers_and_server_wired(self):
        sources = app_sources()
        self.assertIn("pg8000.dbapi", sources["db_store.py"])
        self.assertIn("redis.Redis", sources["cache_store.py"])
        self.assertIn("ThreadingHTTPServer", sources["http_service.py"])
        self.assertIn("SELECT 1", sources["db_store.py"])
        self.assertIn("ping", sources["cache_store.py"])

    def test_source_tree_size_and_module_count(self):
        sources = app_sources()
        self.assertGreaterEqual(len(sources), 14)
        total = sum(len(text.encode("utf-8")) for text in sources.values())
        self.assertGreaterEqual(total, 55000)

    def test_no_duplicate_source_files(self):
        digests = {}
        for name, source in app_sources().items():
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
            self.assertNotIn(digest, digests,
                             "%s duplicates %s" % (name, digests.get(digest)))
            digests[digest] = name

    def test_deterministic_rerun(self):
        from frame_parser import compute_crc
        from ingestor import Ingestor

        def frame(seq_no):
            return {"plc_id": "PLC-00", "seq_no": seq_no,
                    "ts": 1000.0 + seq_no, "register": 100,
                    "value": float(seq_no),
                    "crc": compute_crc("PLC-00", seq_no, 100, float(seq_no))}

        frames = [frame(s) for s in (2, 0, 1, 1)]
        first = Ingestor().ingest_batch([dict(f) for f in frames])
        second = Ingestor().ingest_batch([dict(f) for f in frames])
        self.assertEqual([(f.plc_id, f.seq_no) for f in first.accepted],
                         [(f.plc_id, f.seq_no) for f in second.accepted])
        self.assertEqual(first.duplicates, second.duplicates)
        self.assertEqual(len(first.accepted), 3)

    def test_seed_generation_is_deterministic(self):
        import seed_data
        first = seed_data.generate_frames()
        second = seed_data.generate_frames()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 8000)


if __name__ == "__main__":
    unittest.main()
