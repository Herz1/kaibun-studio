"""Render policy shared by Python producers and the Chromium worker."""
import argparse
from fnmatch import fnmatchcase
import re
import sys
from pathlib import Path

from core import CONFIG, atomic_json, safe_id
from stage_state_validator import project_issues, read_json

def codes(value):
    if value is None:
        return set()
    items = value.split(",") if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)) or any(
        not isinstance(code, str) or not re.fullmatch(r"ERR_[A-Z0-9_]+", code.strip()) for code in items
    ):
        raise ValueError("allowStageIssues 须逐个指定 ERR_* 规则码")
    return {code.strip() for code in items}


def worker_options(allow):
    options = ["--stage-python", sys.executable]
    if allow:
        options.extend(["--allow-stage-issues", ",".join(sorted(codes(allow)))])
    return options


def legacy_cli_options():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-stage-issues")
    return parser.parse_args().allow_stage_issues


def enforce(project, receipt_path, allow=None):
    identity = safe_id(project.get("id"))
    allowed = codes(project.get("allowStageIssues")) | codes(allow)
    patterns = CONFIG.get("legacy_projects", {}).get("stageWarnings", ())
    legacy = bool(project.get("legacyStageWarn")) or any(fnmatchcase(identity, pattern) for pattern in patterns)
    try:
        issues = project_issues(project)
    except (ValueError, TypeError, KeyError, OSError) as error:
        issues = [{"code": "ERR_INVALID_INPUT", "message": str(error)}]
    findings = []
    blocked = []
    for issue in issues:
        disposition = "allowed" if issue["code"] in allowed else "legacy-warning" if legacy else "blocked"
        findings.append({**issue, "disposition": disposition})
        location = " ".join(str(issue[k]) for k in ("scene_id", "line_id") if k in issue)
        message = f"[{disposition}] {location} {issue['code']} {issue['message']}"
        print(message, file=sys.stderr, flush=True)
        if disposition == "blocked":
            blocked.append(message)
    report = {"project": identity, "legacyWarnings": legacy, "allowStageIssues": sorted(allowed),
              "passed": not blocked, "issues": findings}
    atomic_json(receipt_path, report)
    if blocked:
        raise ValueError("\n".join(blocked))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("--allow-stage-issues")
    args = parser.parse_args()
    try:
        enforce(read_json(args.job / "project.json"), args.job / "stage-gate.json", args.allow_stage_issues)
    except (ValueError, OSError, KeyError) as error:
        sys.exit(str(error))
