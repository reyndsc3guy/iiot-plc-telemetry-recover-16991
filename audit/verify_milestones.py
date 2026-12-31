#!/usr/bin/env python3
"""Verify the milestone DAG and replay every checkpoint script.

Structure checks confirm each milestone carries an id and title,
dependencies reference real milestones without cycles, and every
checkpoint directory exists with a verify.sh. Replay then runs each
checkpoint script, which applies the reference patch in a temporary
copy and runs the milestone test classes with exit codes preserved.
Use --out to write the JSON report; by default it only prints."""

import argparse
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_dag(root):
    return json.loads((root / "milestones" / "DAG.json").read_text("utf-8"))


def check_dag(root, dag):
    problems = []
    entries = dag.get("milestones", [])
    ids = [entry.get("id") for entry in entries]
    if any(not entry.get("id") for entry in entries):
        problems.append("milestone without id field")
    if any(not entry.get("title") for entry in entries):
        problems.append("milestone without title")
    if len(set(ids)) != len(ids):
        problems.append("duplicate milestone ids")
    known = set(ids)
    graph = {}
    for entry in entries:
        deps = entry.get("depends_on", [])
        graph[entry.get("id")] = deps
        for dep in deps:
            if dep not in known:
                problems.append("%s depends on unknown %s"
                                % (entry.get("id"), dep))
        checkpoint = entry.get("checkpoint") or entry.get("checkpoint_dir")
        directory = root / str(checkpoint)
        if not directory.is_dir():
            problems.append("checkpoint dir missing: %s" % checkpoint)
        elif not (directory / "verify.sh").is_file():
            problems.append("verify.sh missing in %s" % checkpoint)
    visiting = set()
    visited = set()

    def visit(node):
        if node in visiting:
            problems.append("dependency cycle at %s" % node)
            return
        if node in visited:
            return
        visiting.add(node)
        for dep in graph.get(node, []):
            visit(dep)
        visiting.discard(node)
        visited.add(node)

    for node in ids:
        visit(node)
    return problems


def replay_checkpoints(root, dag):
    results = []
    for entry in dag.get("milestones", []):
        checkpoint = entry.get("checkpoint") or entry.get("checkpoint_dir")
        script = root / str(checkpoint) / "verify.sh"
        run = subprocess.run(["sh", str(script)], cwd=str(root),
                             capture_output=True, text=True, timeout=300)
        tail = run.stdout.strip().splitlines()[-3:]
        results.append({"id": entry.get("id"), "checkpoint": checkpoint,
                        "exit_code": run.returncode, "tail": tail})
        print("checkpoint %s exit=%d" % (entry.get("id"), run.returncode),
              flush=True)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--skip-replay", action="store_true")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    dag = load_dag(root)
    problems = check_dag(root, dag)
    results = [] if args.skip_replay else replay_checkpoints(root, dag)
    ok = not problems and all(item["exit_code"] == 0 for item in results)
    report = {"ok": ok, "problems": problems, "checkpoints": results,
              "milestones": [entry.get("id")
                             for entry in dag.get("milestones", [])]}
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
