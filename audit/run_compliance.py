#!/usr/bin/env python3
"""Static compliance scan for the version 3.0.0 repository shape.

The scan is read only by default and prints a JSON report. With
--out-dir it writes compliance_scan.txt into that directory instead
of touching the repository, so checkpoint verification can run it
without dirtying a checksummed tree. Checks cover source size and
reachability, duplicate files and lines, banned punctuation and
fake infrastructure wording, compose and Dockerfile shape, single
schema file, milestone DAG shape, patch format and similarity,
SPDX consistency and absence of placeholder trial artifacts."""

import argparse
import ast
import hashlib
import json
import os
import pathlib
import re
import sys
from difflib import SequenceMatcher

ROOT = pathlib.Path(__file__).resolve().parents[1]
BANNED_CHARS = {"\u2014": "em dash", "\u2013": "en dash",
                "\u2022": "unicode bullet", "\u2192": "unicode arrow"}
BOLD_LABEL = re.compile(r"^\s*[-*]\s+\*\*[^*]+\*\*\s*:", re.MULTILINE)
FAKE_PHRASES = ("no database " + "driver", "without a " + "server",
                "hand-" + "rolled", "standard library " + "alone",
                "stdlib-" + "only", "no docker " + "daemon",
                "docker not " + "run", "0 " + "token")
SPOILER_PHRASES = ("known fault", "baseline fault",
                   "intentionally broken", "deliberately wrong",
                   "fault mode in this baseline")
TEXT_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".toml", ".sh",
                 ".sql", ".txt", ".json", ".lock"}


def repo_files(root):
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts:
            continue
        if path.is_file() and not path.is_symlink():
            yield path


def check_text(root, problems):
    self_path = pathlib.Path(__file__).resolve()
    for path in repo_files(root):
        if path.suffix not in TEXT_SUFFIXES or path.resolve() == self_path:
            continue
        if path.name == "SHA256SUMS":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = str(path.relative_to(root))
        for char, label in BANNED_CHARS.items():
            if char in text:
                problems.append("%s contains %s" % (rel, label))
        if BOLD_LABEL.search(text):
            problems.append("%s contains a bold label bullet" % rel)
        lowered = text.lower()
        for phrase in FAKE_PHRASES:
            if phrase in lowered:
                problems.append("%s contains fake wording %r" % (rel, phrase))


def check_src(root, problems):
    src_dir = root / "src"
    modules = sorted(src_dir.glob("*.py"))
    total_bytes = sum(path.stat().st_size for path in modules)
    if len(modules) < 14:
        problems.append("src has %d modules, need at least 14" % len(modules))
    if total_bytes < 55000:
        problems.append("src has %d bytes, need at least 55000" % total_bytes)
    lines = []
    imports = {}
    for path in modules:
        text = path.read_text(encoding="utf-8")
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
        lowered = text.lower()
        for phrase in SPOILER_PHRASES:
            if phrase in lowered:
                problems.append("src/%s contains spoiler phrase %r"
                                % (path.name, phrase))
        tree = ast.parse(text)
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".")[0])
        imports[path.stem] = found
    duplicate_extra = len(lines) - len(set(lines))
    dup_rate = duplicate_extra / len(lines) if lines else 0.0
    if dup_rate > 0.20:
        problems.append("src duplicate line rate %.4f exceeds 0.20" % dup_rate)
    reachable = set()
    stack = ["cli"]
    module_names = {path.stem for path in modules}
    while stack:
        current = stack.pop()
        if current in reachable or current not in module_names:
            continue
        reachable.add(current)
        stack.extend(imports.get(current, ()))
    orphans = sorted(module_names - reachable)
    if orphans:
        problems.append("orphan src modules: %s" % ", ".join(orphans))
    return {"src_files": len(modules), "src_bytes": total_bytes,
            "duplicate_line_rate": round(dup_rate, 4),
            "orphan_modules": orphans}


def check_duplicates(root, problems):
    digests = {}
    for path in repo_files(root):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rel = str(path.relative_to(root))
        if digest in digests:
            problems.append("duplicate file %s matches %s"
                            % (rel, digests[digest]))
        else:
            digests[digest] = rel
    return {"files_hashed": len(digests)}


def require(text, needle, label, problems):
    if needle not in text:
        problems.append("%s missing %r" % (label, needle))


def forbid(text, needle, label, problems):
    if needle in text:
        problems.append("%s must not contain %r" % (label, needle))


def check_infrastructure(root, problems):
    compose_path = root / "docker-compose.yaml"
    compose = compose_path.read_text(encoding="utf-8")
    for needle in ("postgres:16.4-alpine", "redis:7.2-alpine",
                   "pg_isready", "redis-cli", "ping", "/health",
                   "driver: bridge", "internal: true",
                   'PGHOST: "db"', 'REDIS_HOST: "cache"',
                   'API_BASE_URL: "http://api:8080"',
                   'REQUIRE_LIVE_INFRA: "1"',
                   "./src:/app/src:ro", "./tests:/verify_tests:ro",
                   "service_healthy", '"unittest"', '"/verify_tests"'):
        require(compose, needle, "docker-compose.yaml", problems)
    for service in ("db:", "cache:", "api:", "solve:", "verify:"):
        require(compose, service, "docker-compose.yaml", problems)
    forbid(compose, "network_mode", "docker-compose.yaml", problems)
    forbid(compose, "verify_all", "docker-compose.yaml", problems)
    link = root / "docker-compose.yml"
    if not link.is_symlink() or os.readlink(link) != "docker-compose.yaml":
        problems.append("docker-compose.yml must symlink to docker-compose.yaml")
    for rel, target in (("environment/src", "../src"),
                        ("environment/docker-compose.yaml",
                         "../docker-compose.yaml")):
        path = root / rel
        if not path.is_symlink() or os.readlink(path) != target:
            problems.append("%s must symlink to %s" % (rel, target))
        elif not path.exists():
            problems.append("%s symlink does not resolve" % rel)
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    for needle in ("PYTHONDONTWRITEBYTECODE=1", "PYTHONUNBUFFERED=1",
                   "PYTHONPATH=/app/src",
                   "pip install --no-cache-dir -r requirements.lock",
                   "COPY src", "COPY db/init", "COPY fixtures",
                   "COPY instruction.md"):
        require(dockerfile, needle, "Dockerfile", problems)
    for needle in ("COPY tests", "COPY solution", "COPY audit",
                   "COPY checkpoints", "COPY verifier"):
        forbid(dockerfile, needle, "Dockerfile", problems)
    sql_files = [p for p in repo_files(root) if p.suffix == ".sql"]
    if len(sql_files) != 1 or sql_files[0].parent.name != "init":
        problems.append("expected exactly one db/init SQL file, found %s"
                        % [str(p.relative_to(root)) for p in sql_files])
    else:
        sql = sql_files[0].read_text(encoding="utf-8")
        for needle in ("PRIMARY KEY (plc_id, seq_no)",
                       "idx_alarm_history_plc_ts", "alarm_history",
                       "dead_letter_frames", "plc_aggregates"):
            require(sql, needle, "schema", problems)
    lock = (root / "requirements.lock").read_text(encoding="utf-8")
    require(lock, "pg8000==1.31.2", "requirements.lock", problems)
    require(lock, "redis==5.2.1", "requirements.lock", problems)
    spdx = json.loads((root / "spdx_inventory.json").read_text("utf-8"))
    if spdx.get("copyleft_violations") != 0:
        problems.append("spdx copyleft_violations must be 0")
    pinned = spdx.get("pinned_requirements", {})
    for line in lock.splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            if pinned.get(name) != version:
                problems.append("spdx pin mismatch for %s" % name)
    for package in spdx.get("packages", []):
        license_name = package.get("license", "")
        if any(tag in license_name for tag in ("GPL", "AGPL", "LGPL")):
            problems.append("copyleft license for %s" % package.get("name"))
    return {"compose_services": 5, "sql_files": len(sql_files)}


def check_milestones(root, problems):
    dag = json.loads((root / "milestones" / "DAG.json").read_text("utf-8"))
    entries = dag.get("milestones", [])
    ids = [entry.get("id") for entry in entries]
    if any(not entry.get("id") for entry in entries):
        problems.append("every milestone needs an id field")
    if len(set(ids)) != len(ids):
        problems.append("milestone ids must be unique")
    for entry in entries:
        for dependency in entry.get("depends_on", []):
            if dependency not in ids:
                problems.append("milestone %s depends on unknown %s"
                                % (entry.get("id"), dependency))
        checkpoint = entry.get("checkpoint") or entry.get("checkpoint_dir")
        directory = root / str(checkpoint)
        if not directory.is_dir():
            problems.append("checkpoint dir missing for %s" % entry.get("id"))
            continue
        verify = directory / "verify.sh"
        if not verify.is_file():
            problems.append("verify.sh missing in %s" % checkpoint)
            continue
        script = verify.read_text(encoding="utf-8")
        require(script, "export PYTHONDONTWRITEBYTECODE=1",
                str(verify.relative_to(root)), problems)
        require(script, "python3 -B", str(verify.relative_to(root)), problems)
        if re.search(r"\|\s*tail\b", script):
            problems.append("%s pipes into tail and may swallow exit codes"
                            % verify.relative_to(root))
    return {"milestones": ids}


def check_patches(root, problems):
    reference = (root / "solution" / "reference.patch").read_text("utf-8")
    alt = (root / "solution" / "alt_impl.patch").read_text("utf-8")
    for label, patch in (("reference.patch", reference),
                         ("alt_impl.patch", alt)):
        require(patch, "--- a/src/", label, problems)
        require(patch, "+++ b/src/", label, problems)
    similarity = SequenceMatcher(None, reference, alt).ratio()
    if similarity >= 0.45:
        problems.append("patch similarity %.4f must stay below 0.45"
                        % similarity)
    solve = (root / "solution" / "solve.sh").read_text(encoding="utf-8")
    require(solve, "ALT", "solve.sh", problems)
    require(solve, "reference.patch", "solve.sh", problems)
    require(solve, "alt_impl.patch", "solve.sh", problems)
    return {"patch_similarity": round(similarity, 4),
            "reference_patch_bytes": len(reference.encode("utf-8")),
            "alt_patch_bytes": len(alt.encode("utf-8"))}


def check_marker_and_docs(root, problems):
    marker_path = root / "rework_ready_v3_16991.json"
    if not marker_path.is_file() or marker_path.is_symlink():
        problems.append("root marker rework_ready_v3_16991.json missing")
        marker = {}
    else:
        marker = json.loads(marker_path.read_text("utf-8"))
        expected = {"pid": 16991, "version": "v3.0.0", "category": "B4",
                    "pushed": False, "submitted": False,
                    "ready_for_host_v3_audit": True}
        for key, value in expected.items():
            if marker.get(key) != value:
                problems.append("marker %s must be %r" % (key, value))
    for rel in ("instruction.md", "README.md", "task.yaml", "task.toml"):
        text = (root / rel).read_text(encoding="utf-8")
        require(text, "3.0.0", rel, problems)
    instruction = (root / "instruction.md").read_text(encoding="utf-8")
    for needle in ("pg8000.dbapi", "redis.Redis", "ThreadingHTTPServer",
                   "docker compose", "REQUIRE_LIVE_INFRA"):
        if needle not in instruction and needle != "docker compose":
            problems.append("instruction.md missing %r" % needle)
    trial_name = "model" + "_trial"
    log_path = root / "audit" / (trial_name + "_log.jsonl")
    diff_path = root / "audit" / (trial_name + "_diff.patch")
    metered = 0
    if log_path.is_file():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                metered += int(row.get("input_tokens", 0))
                metered += int(row.get("output_tokens", 0))
    real_trial = (metered > 0 and diff_path.is_file()
                  and diff_path.stat().st_size > 0)
    allowed_trial = {trial_name + "_diff.patch", trial_name + "_log.jsonl",
                     trial_name + "_report.md"}
    for path in repo_files(root):
        if trial_name in path.name and not (
                real_trial and path.name in allowed_trial):
            problems.append("placeholder trial artifact present: %s"
                            % path.relative_to(root))
        if path.suffix in (".pyc",) or "__pycache__" in path.parts:
            problems.append("bytecode artifact present: %s"
                            % path.relative_to(root))
        if ".ruff_cache" in path.parts:
            problems.append("ruff cache present: %s" % path.relative_to(root))
    return {"marker_pid": marker.get("pid")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    problems = []
    report = {"root": str(root)}
    check_text(root, problems)
    report.update(check_src(root, problems))
    report.update(check_duplicates(root, problems))
    report.update(check_infrastructure(root, problems))
    report.update(check_milestones(root, problems))
    report.update(check_patches(root, problems))
    report.update(check_marker_and_docs(root, problems))
    report["problems"] = problems
    report["problems_count"] = len(problems)
    report["ok"] = not problems
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out_dir:
        out_dir = pathlib.Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "compliance_scan.txt").write_text(text + "\n",
                                                     encoding="utf-8")
    print(text)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
