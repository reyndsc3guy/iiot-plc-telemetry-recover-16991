#!/usr/bin/env python3
"""Runtime module coverage from the cli entry point.

Static import reachability can hide a module that is imported but
never executed. This script runs the reference implementation in a
temporary tree under sys.settrace, driving the rehearsal, an HTTP
round trip on an ephemeral port, checkpoint rollback and a replay,
then reports which src modules actually executed lines. Every module
must appear. The repository tree is never modified."""

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]

DRIVER = """
import json
import sys
import threading
import urllib.request

sys.path.insert(0, {src!r})
sys.path.insert(0, {fixtures!r})

import cli
from config import GatewayConfig
from frame_parser import compute_crc
from http_service import make_server
from pipeline import TelemetryPipeline

pipe = TelemetryPipeline(GatewayConfig.from_env({{}}))
report = cli.run_rehearsal(pipe)
assert report["ingest"]["accepted"] == 100
pipe.commit_checkpoint("cov")
pipe.rollback_checkpoint("cov")
frame = {{"plc_id": "PLC-09", "seq_no": 0, "ts": 1700000000.0,
          "register": 100, "value": 95.0,
          "crc": compute_crc("PLC-09", 0, 100, 95.0)}}
pipe.replay([frame])
pipe.validate_frame(frame)
import errors
import fixture_loader
assert errors.error_payload(ValueError("probe"))["code"] == "VALUEERROR"
assert fixture_loader.describe_log([frame])["frames"] == 1
server = make_server(pipe, "127.0.0.1", 0)
port = server.server_address[1]
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    with urllib.request.urlopen(
            "http://127.0.0.1:%d/health" % port, timeout=5) as response:
        assert response.status == 200
    request = urllib.request.Request(
        "http://127.0.0.1:%d/ingest" % port,
        data=json.dumps({{"frames": [frame]}}).encode("utf-8"),
        headers={{"Content-Type": "application/json"}}, method="POST")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
finally:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
print("driver ok")
"""


def run_coverage(root):
    work = pathlib.Path(tempfile.mkdtemp(prefix="coverage16991-"))
    try:
        for name in ("src", "fixtures"):
            shutil.copytree(root / name, work / name)
        patch = subprocess.run(
            ["patch", "-p1", "-s", "-i",
             str(root / "solution" / "reference.patch")],
            cwd=str(work), capture_output=True, text=True, timeout=60)
        if patch.returncode != 0:
            raise RuntimeError("reference patch failed")
        src_dir = str(work / "src")
        executed = set()

        def tracer(frame, event, arg):
            filename = frame.f_code.co_filename
            if filename.startswith(src_dir) and event == "line":
                executed.add(pathlib.Path(filename).stem)
            return tracer

        driver = DRIVER.format(src=src_dir, fixtures=str(work / "fixtures"))
        env_backup = {key: os.environ.pop(key, None)
                      for key in ("PGHOST", "REDIS_HOST",
                                  "REQUIRE_LIVE_INFRA")}
        try:
            sys.settrace(tracer)
            try:
                exec(compile(driver, "coverage_driver", "exec"),
                     {"__name__": "__main__"})
            finally:
                sys.settrace(None)
        finally:
            for key, value in env_backup.items():
                if value is not None:
                    os.environ[key] = value
        modules = sorted(path.stem for path in (work / "src").glob("*.py"))
        missing = [name for name in modules if name not in executed]
        return {"modules_total": len(modules),
                "modules_executed": len([m for m in modules
                                         if m in executed]),
                "missing_modules": missing,
                "executed_modules": sorted(m for m in modules
                                           if m in executed)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    report = run_coverage(pathlib.Path(args.root).resolve())
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("modules_total", "modules_executed",
                       "missing_modules")}, sort_keys=True))
    return 0 if not report["missing_modules"] else 1


if __name__ == "__main__":
    sys.exit(main())
