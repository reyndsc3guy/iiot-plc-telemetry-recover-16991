#!/usr/bin/env python3
"""Three state verification: baseline, reference and alternative.

Each state runs the full offline unittest suite in a clean
temporary copy. The baseline must fail, the reference patch must
pass, and the alternative patch applied through ALT=1 solve.sh must
pass. Live integration tests skip offline; they run under the
compose verify service where REQUIRE_LIVE_INFRA=1. Use --out-dir to
write nop_result.txt, oracle_result.txt and alt_impl_result.txt
into a chosen directory; by default results only print."""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_state(root, mode):
    work = pathlib.Path(tempfile.mkdtemp(prefix="verify16991-"))
    try:
        for name in ("src", "tests", "fixtures", "solution"):
            shutil.copytree(root / name, work / name)
        if mode != "nop":
            env = dict(os.environ)
            if mode == "alt":
                env["ALT"] = "1"
            solve = subprocess.run(
                ["bash", str(work / "solution" / "solve.sh"), str(work)],
                capture_output=True, text=True, timeout=120, env=env)
            if solve.returncode != 0:
                return {"mode": mode, "exit_code": solve.returncode,
                        "error": solve.stdout + solve.stderr}
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(
            [str(work / "src"), str(work / "fixtures"), str(work)])
        for key in ("PGHOST", "REDIS_HOST", "REQUIRE_LIVE_INFRA"):
            env.pop(key, None)
        run = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover",
             "-s", "tests"],
            cwd=str(work), env=env, capture_output=True, text=True,
            timeout=600)
        output = run.stdout + run.stderr
        ran = re.search(r"Ran (\d+) tests", output)
        summary = re.search(r"^(OK|FAILED).*?$", output, re.MULTILINE)
        return {
            "mode": mode,
            "exit_code": run.returncode,
            "tests_ran": int(ran.group(1)) if ran else None,
            "summary": summary.group(0) if summary else None,
            "passed": run.returncode == 0,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    results = {}
    for mode in ("nop", "oracle", "alt"):
        results[mode] = run_state(root, mode)
        print("%s exit=%s tests=%s %s" % (
            mode, results[mode]["exit_code"], results[mode]["tests_ran"],
            results[mode]["summary"]), flush=True)
    ok = (not results["nop"]["passed"] and results["oracle"]["passed"]
          and results["alt"]["passed"])
    report = {"ok": ok, "results": results}
    if args.out_dir:
        out_dir = pathlib.Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        names = {"nop": "nop_result.txt", "oracle": "oracle_result.txt",
                 "alt": "alt_impl_result.txt"}
        for mode, filename in names.items():
            (out_dir / filename).write_text(
                json.dumps(results[mode], indent=2, sort_keys=True) + "\n",
                encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
