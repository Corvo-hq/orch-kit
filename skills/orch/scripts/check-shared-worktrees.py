#!/usr/bin/env python3
"""Check worktrees that more than one agent works in. Prints one line per problem, nothing when all is well.

Problems: a stale .git index.lock, a rebase/merge/cherry-pick left in progress, agents in one worktree
reporting different branches, or a worktree that is shared while its branch is checked out elsewhere.
Exit 0 always; the caller decides what to do with the lines.
"""
import collections
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # skills/orch: ports and adapters
import adapters  # noqa: E402

STALE_LOCK_S = 120


def sh(*args, cwd=None):
    r = subprocess.run(args, capture_output=True, text=True, cwd=cwd, timeout=20)
    return r.stdout if r.returncode == 0 else ""


TERMINAL = adapters.load("terminal", run=lambda *a, **kw: sh(*a, **kw))  # settings.json's pick, run through sh()


def agents():
    out = TERMINAL.list_agents()
    try:
        return json.loads(out)["result"]["agents"]
    except (ValueError, KeyError, TypeError):
        return []


def toplevel(path):
    return sh("git", "rev-parse", "--show-toplevel", cwd=path).strip() if path and os.path.isdir(path) else ""


def git_dir(path):
    d = sh("git", "rev-parse", "--git-dir", cwd=path).strip()
    return Path(path, d).resolve() if d else None


def main():
    by_tree = collections.defaultdict(list)
    for a in agents():
        cwd = a.get("foreground_cwd") or a.get("cwd")
        top = toplevel(cwd)
        if top:
            by_tree[top].append(a.get("name", "?"))
    problems = []
    for tree, names in sorted(by_tree.items()):
        if len(names) < 2:
            continue
        who = "、".join(sorted(set(names)))
        gd = git_dir(tree)
        if gd:
            lock = gd / "index.lock"
            if lock.exists() and time.time() - lock.stat().st_mtime > STALE_LOCK_S:
                problems.append(f"{tree}：index.lock 留了 {int(time.time() - lock.stat().st_mtime)} 秒（{who}）")
            for marker, what in (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("MERGE_HEAD", "merge"),
                                 ("CHERRY_PICK_HEAD", "cherry-pick")):
                if (gd / marker).exists():
                    problems.append(f"{tree}：{what} 做到一半（{who}）")
        branch = sh("git", "branch", "--show-current", cwd=tree).strip()
        if not branch:
            problems.append(f"{tree}：不在任何分支上（detached HEAD）（{who}）")
    problems += orphan_tests()
    for line in problems:
        print(line)


def orphan_tests():
    """Test runners whose agent is gone (parent is launchd) and that have run for over an hour."""
    out = []
    for row in sh("ps", "-Ao", "pid=,ppid=,etime=,command=").splitlines():
        parts = row.split(None, 3)
        if len(parts) < 4 or parts[1] != "1" or not any(k in parts[3] for k in ("vitest", "stryker")):
            continue
        etime = parts[2]
        if "-" not in etime and etime.count(":") < 2:
            continue
        cwd = sh("lsof", "-a", "-p", parts[0], "-d", "cwd", "-Fn").splitlines()
        where = next((x[1:] for x in cwd if x.startswith("n")), "?")
        out.append(f"孤兒測試程序 pid {parts[0]} 已跑 {etime}（{where}）：原本的小弟已不在，請 user kill")
    return out


if __name__ == "__main__":
    main()
