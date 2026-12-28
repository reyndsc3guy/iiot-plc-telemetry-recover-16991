"""Milestone verification: DAG shape, checkpoints, trace, replay.

Beyond file existence, each milestone is replayed in a temporary copy:
M1 must reproduce the baseline faults, M2 to M4 must pass their slice
of the behavior suite with the reference repair applied.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REPLAY = {
    "M1": (False, ["TestReorder"], False),
    "M2": (True, ["TestReorder", "TestPoison"], True),
    "M3": (True, ["TestCheckpoint"], True),
    "M4": (True, ["TestAlarm", "TestRecoverySeed"], True),
}


def check_dag():
    with open(os.path.join(REPO, "milestones", "DAG.json"),
              encoding="utf-8") as handle:
        dag = json.load(handle)
    nodes = {node["id"]: node for node in dag["nodes"]}
    errors = []
    for node in dag["nodes"]:
        for dep in node.get("depends_on", []):
            if dep not in nodes:
                errors.append("%s depends on unknown %s" % (node["id"], dep))
    visiting, done = set(), set()

    def visit(node_id):
        if node_id in done:
            return True
        if node_id in visiting:
            return False
        visiting.add(node_id)
        for dep in nodes[node_id].get("depends_on", []):
            if dep in nodes and not visit(dep):
                return False
        visiting.discard(node_id)
        done.add(node_id)
        return True

    acyclic = all(visit(node_id) for node_id in list(nodes))
    return sorted(nodes), acyclic, errors


def check_checkpoints():
    status = {}
    for name in ("m1", "m2", "m3", "m4"):
        folder = os.path.join(REPO, "checkpoints", name)
        ok = os.path.isfile(os.path.join(folder, "README.md"))
        state_path = os.path.join(folder, "state.json")
        if os.path.isfile(state_path):
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            ok = ok and all(
                field in state
                for field in ("milestone", "status", "verify_command", "artifacts")
            )
        else:
            ok = False
        status[name] = ok
    return status


def check_trace():
    path = os.path.join(REPO, "milestones", "trace.jsonl")
    entries = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                entries.append(json.loads(line))
    fields_ok = all(
        all(field in entry for field in
            ("milestone", "timestamp", "duration_ms", "tokens_or_steps"))
        for entry in entries
    )
    return len(entries), fields_ok


def replay_milestone(milestone):
    apply_patch, classes, expect_pass = REPLAY[milestone]
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        for part in ("environment", "tests", "solution"):
            shutil.copytree(os.path.join(REPO, part), os.path.join(tmp, part))
        if apply_patch:
            with open(os.path.join(tmp, "solution", "reference.patch"),
                      "rb") as handle:
                patch = subprocess.run(
                    ["patch", "-p1"], cwd=tmp, stdin=handle,
                    capture_output=True, text=True,
                )
            if patch.returncode != 0:
                return False, int((time.perf_counter() - started) * 1000)
        ok = True
        for cls in classes:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests",
                 "-p", "test_outputs.py", "-k", cls],
                cwd=tmp, capture_output=True, text=True, timeout=180,
            )
            ok = ok and ((proc.returncode == 0) == expect_pass)
        return ok, int((time.perf_counter() - started) * 1000)


def main():
    nodes, acyclic, dag_errors = check_dag()
    checkpoints = check_checkpoints()
    trace_entries, trace_fields_ok = check_trace()
    replay = {}
    for milestone in ("M1", "M2", "M3", "M4"):
        ok, duration_ms = replay_milestone(milestone)
        replay[milestone] = {"ok": ok, "duration_ms": duration_ms}
    all_ok = (
        acyclic
        and not dag_errors
        and nodes == ["M1", "M2", "M3", "M4"]
        and all(checkpoints.values())
        and trace_fields_ok
        and trace_entries >= 4
        and all(entry["ok"] for entry in replay.values())
    )
    report = {
        "dag_nodes": nodes,
        "dag_acyclic": acyclic,
        "dag_errors": dag_errors,
        "checkpoints": checkpoints,
        "trace_entries": trace_entries,
        "trace_fields_ok": trace_fields_ok,
        "replay": replay,
        "all_ok": all_ok,
    }
    with open(os.path.join(REPO, "audit", "milestones_report.json"), "w",
              encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
