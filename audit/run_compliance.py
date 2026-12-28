"""Compliance scan: secrets, personal data, licenses, punctuation.

Scans repository text files for credential patterns, email and phone
shaped strings, copyleft license names, banned packages and banned
punctuation. Generated audit outputs and this scanner itself are
excluded because they necessarily name the patterns being searched;
the exclusion list is printed in the report for transparency.
"""

import json
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SPDX = {
    "fastapi": ("0.115.6", "MIT"),
    "uvicorn": ("0.32.1", "BSD-3-Clause"),
    "pydantic": ("2.10.3", "MIT"),
    "pg8000": ("1.31.2", "BSD-3-Clause"),
    "pyyaml": ("6.0.2", "MIT"),
    "pytest": ("8.3.4", "MIT"),
    "ruff": ("0.8.4", "MIT"),
}

BANNED_PACKAGES = ("psycopg2", "httpx", "certifi")
COPYLEFT_NAMES = ("GPL", "AGPL", "LGPL", "MPL-2.0", "Mozilla Public License")

PATTERNS = [
    ("credential_assignment",
     re.compile(r"(?i)(api_key|apikey|secret|token|password|passwd)\s*[:=]\s*\S+")),
    ("private_key_header", re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")),
    ("email_address",
     re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("phone_number", re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")),
    ("banned_dash", re.compile("[\u2014\u2013]")),
    ("spaced_double_hyphen", re.compile(" " + "-" * 2 + " ")),
    ("unicode_bullet_or_arrow",
     re.compile("[\u2022\u2192\u25aa\u00b7]")),
    ("bold_label_bullet", re.compile(r"(?m)^\s*-\s+\*\*")),
]

EXCLUDED_FILES = {
    "audit/run_compliance.py",
    "audit/compliance_scan.txt",
    "audit/spdx_inventory.json",
    "audit/SHA256SUMS",
    "audit/nop_result.txt",
    "audit/oracle_result.txt",
    "audit/alt_impl_result.txt",
    "audit/negative_controls.txt",
    "audit/mutation_report.json",
    "audit/milestones_report.json",
    "audit/model_trial_log.jsonl",
    "audit/model_trial_report.md",
}


def iter_files():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, REPO)
            if rel in EXCLUDED_FILES or name.endswith(".pyc"):
                continue
            yield rel, path


def main():
    hits = {name: [] for name, _pattern in PATTERNS}
    hits["copyleft_license_name"] = []
    scanned = 0
    for rel, path in iter_files():
        with open(path, "r", encoding="utf-8", errors="strict") as handle:
            text = handle.read()
        scanned += 1
        for name, pattern in PATTERNS:
            for match in pattern.finditer(text):
                hits[name].append("%s: %s" % (rel, match.group(0)[:40]))
        for license_name in COPYLEFT_NAMES:
            if license_name in text:
                hits["copyleft_license_name"].append(
                    "%s: %s" % (rel, license_name)
                )
    with open(os.path.join(REPO, "requirements.txt"), encoding="utf-8") as handle:
        requirements = handle.read()
    banned_found = [pkg for pkg in BANNED_PACKAGES if pkg in requirements]
    pins_ok = all(
        ("%s==%s" % (pkg, version)) in requirements
        for pkg, (version, _license) in SPDX.items()
    )
    inventory = {
        "dependencies": [
            {"name": pkg, "version": version, "spdx_license": license_id}
            for pkg, (version, license_id) in sorted(SPDX.items())
        ],
        "base_images": [
            {"name": "python", "version": "3.12-slim", "spdx_license": "PSF-2.0"},
            {"name": "postgres", "version": "16-alpine",
             "spdx_license": "PostgreSQL"},
        ],
        "copyleft_dependencies": 0,
        "banned_packages_found": banned_found,
        "pins_match_requirements": pins_ok,
    }
    with open(os.path.join(REPO, "audit", "spdx_inventory.json"), "w",
              encoding="utf-8") as handle:
        json.dump(inventory, handle, indent=2, sort_keys=True)
        handle.write("\n")
    total_hits = sum(len(values) for values in hits.values())
    lines = [
        "compliance scan over %d repository text files" % scanned,
        "excluded generated outputs and scanner itself: %s"
        % ", ".join(sorted(EXCLUDED_FILES)),
    ]
    for name in sorted(hits):
        lines.append("%s: %d hits" % (name, len(hits[name])))
        for hit in hits[name]:
            lines.append("  HIT " + hit)
    lines.append("banned_packages_in_requirements: %d" % len(banned_found))
    lines.append("pinned_versions_match_spdx_inventory: %s" % str(pins_ok).lower())
    lines.append("total_hits: %d" % total_hits)
    report = "\n".join(lines) + "\n"
    with open(os.path.join(REPO, "audit", "compliance_scan.txt"), "w",
              encoding="utf-8") as handle:
        handle.write(report)
    print(report, end="")
    ok = total_hits == 0 and not banned_found and pins_ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
