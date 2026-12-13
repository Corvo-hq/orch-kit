#!/usr/bin/env python3
"""Read-only list of leftover test processes ("orphan candidates"). It never kills and never schedules anything.

usage: orphan_candidates.py [--json] [--snapshot ps.json]
A candidate matches one of PATTERNS (the test/dev leftovers of <main checkout>/.orch/kill-orphans.sh, with the LOCAL
pattern narrowed so a normal long-lived LOCAL dev session is not listed), is older than 6 hours, and its whole matching
parent chain ends at PID 1 (a child of a live, non-matching process is not an orphan). Output: root/child counts and the
10 oldest roots by category only, never their command lines (argv may hold tokens or customer text).
An unreadable process table is reported as unknown, never as zero. `bp tick` runs it at most once a day per board.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from in_use import age_seconds  # noqa: E402  (the same etime parser the in-use check reads ps with)

MIN_AGE = 6 * 3600
PATTERNS = [
    ("local-session-sleep-test", r"sleep 300;.*(?:true|local-session-).*/(?:private/)?tmp/local-session-"),
    ("tool-output-test", r"tool-output; done"),
    ("qa-hook-worker", r"apps/qa/src/hooks/worker\.ts"),
    ("report-page-dev", r"fix-report-page-title.*(?:tsx|pnpm)"),
]


def team_patterns():
    """The team's own leftovers: settings.json orphan_patterns, [[name, regex], ...]."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import orch_home
    rows = orch_home.team_setting("orphan_patterns") or []
    return [(str(r[0]), str(r[1])) for r in rows if isinstance(r, list) and len(r) == 2] if isinstance(rows, list) else []


PATTERNS = team_patterns() + PATTERNS


def candidates(rows) -> dict[str, Any]:
    matched = {}
    for row in rows:
        cmd = row.get("command", "")
        if "orphan_candidates" in cmd or "kill-orphans" in cmd or int(row["pid"]) == os.getpid():
            continue
        kind = next((name for name, pattern in PATTERNS if re.search(pattern, cmd)), None)
        if kind and row["age_s"] > MIN_AGE:
            matched[int(row["pid"])] = {"pid": int(row["pid"]), "ppid": int(row["ppid"]), "age_s": row["age_s"], "kind": kind}
    # A child alone is not an orphan: require the whole matching/old parent chain to reach PPID 1.
    roots, related = {}, []
    for pid, row in matched.items():
        seen, cursor = set(), row
        while cursor["ppid"] != 1 and cursor["ppid"] in matched and cursor["pid"] not in seen:
            seen.add(cursor["pid"])
            cursor = matched[cursor["ppid"]]
        if cursor["ppid"] != 1 or cursor["pid"] in seen:
            continue
        roots[cursor["pid"]] = cursor
        related.append(pid)
    ordered = sorted(roots.values(), key=lambda r: (-r["age_s"], r["pid"]))
    return {"status": "ok", "count": len(set(related)), "root_count": len(ordered),
            "child_count": len(set(related)) - len(ordered), "roots": ordered[:10]}


def snapshot(path):
    if path:
        return json.loads(Path(path).read_text())
    p = subprocess.run(["ps", "-eo", "pid=,ppid=,etime=,command="], capture_output=True, text=True, timeout=10, check=False)
    if p.returncode:
        raise ValueError("ps failed")
    rows = []
    for line in p.stdout.splitlines():
        fields = line.strip().split(None, 3)
        if len(fields) != 4:
            continue
        try:
            rows.append({"pid": int(fields[0]), "ppid": int(fields[1]), "age_s": age_seconds(fields[2]), "command": fields[3]})
        except ValueError:
            continue  # unknown age is never silently considered old
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--snapshot", help="offline JSON fixture, no real ps fallback")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    result: dict[str, Any]
    try:
        result = candidates(snapshot(a.snapshot))
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        result = {"status": "unknown", "reason": "無法讀取程序表：狀態未知，不是 0 個候選"}
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif result["status"] == "ok":
        print(f"孤兒候選 {result['root_count']} 組、相關子程序 {result['child_count']} 個，共 {result['count']} 個（只列出，沒有認定可殺）")
        for row in result["roots"]:
            # Categories only, never argv: a command line may hold a token or customer text.
            print(f"{row['pid']:7} ppid={row['ppid']:<6} age={row['age_s']}s {row['kind']}")
        print("沒有送出任何 signal；這支腳本沒有 --kill，也不建立 cron／daemon。")
    else:
        print(result["reason"])
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
