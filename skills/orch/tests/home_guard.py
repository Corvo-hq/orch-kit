#!/usr/bin/env python3
"""home_guard.py snapshot <file> | compare <file>: the test runners' proof that a run left the real home alone.

The runners give the tests a throwaway HOME, ORCH_HOME, ORCH_STATE_DIR and archive_dir. This guard is the backstop
for code that still reaches the real ones: it records, before the run, what these real places hold and fails
afterwards if anything was added or a file there changed:
  ~/.orch (ORCH_HOME)            every entry two levels deep; top-level files by content
  ~/.cache/orchestrator (state)   top-level entries, files by content (board-path, approvals, …); the live board's
                                  directory one level deeper; the other folders by name, two levels deep
  notes archives                  ~/.orch/archive/notes, ~/.claude-backups/orch-notes, the real settings archive_dir
It reads names and small files only, never prints file contents.

On a laptop a live orch keeps writing into its state dir while the tests run (new panes, turns, context alerts, the
live board's watch folder). Those churning places are skipped unless CI is set or --strict is given; in CI nothing
else writes there, so every place is checked.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

CHURN_DIRS = {"panes", "turns", "testlock", "notify", "agent-settings", "cleanup-locks", "push"}
CHURN_FILE_PREFIX = ("ctx-alert-",)
SMALL = 1 << 20


def sig(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            return "dir"
        size = os.path.getsize(path)
        if size > SMALL:
            return f"size:{size}"
        with open(path, "rb") as f:
            return "sha1:" + hashlib.sha1(f.read()).hexdigest()
    except OSError:
        return "gone"


def listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def names(root, depth):
    out = {}
    for a in listdir(root):
        p = os.path.join(root, a)
        out[p] = "e"
        if depth > 1 and os.path.isdir(p):
            out.update(names(p, depth - 1))
    return out


def notes_dirs(home, orch_home):
    dirs = [os.path.join(orch_home, "archive", "notes"), os.path.join(home, ".claude-backups", "orch-notes")]
    try:
        archive = json.loads(Path(orch_home, "settings.json").read_text(encoding="utf-8")).get("archive_dir")
    except (OSError, ValueError, AttributeError):
        archive = None
    if isinstance(archive, str) and archive:
        dirs.append(os.path.expanduser(archive))
    return [os.path.normpath(d) for d in dirs]


def live_board_dir(state):
    try:
        return os.path.dirname(Path(state, "board-path").read_text(encoding="utf-8").strip())
    except OSError:
        return os.path.join(state, "board")


def snapshot(home, orch_home, state, strict):
    seen = {}
    for d in notes_dirs(home, orch_home):
        seen.update(names(d, 2))
    for a in listdir(orch_home):  # ~/.orch: everything, top-level files by content
        p = os.path.join(orch_home, a)
        seen[p] = sig(p)
        if os.path.isdir(p):
            seen.update(names(p, 1))
    board_dir = os.path.normpath(live_board_dir(state))
    for a in listdir(state):
        p = os.path.join(state, a)
        if not strict and (a in CHURN_DIRS or a.startswith(CHURN_FILE_PREFIX)):
            continue
        seen[p] = sig(p)
        if os.path.isdir(p):
            if os.path.normpath(p) == board_dir or os.path.normpath(p) == os.path.normpath(os.path.join(state, "board")):
                if strict:
                    seen.update(names(p, 2))
                else:  # the live board's folder: its files, not the watch folder's churn
                    seen.update({os.path.join(p, b): "e" for b in listdir(p) if b != "orch-watch"})
            else:
                seen.update(names(p, 2))
    return seen


def main(argv, home=None, orch_home=None, state=None, strict=None):
    args = [a for a in argv if a != "--strict"]
    if len(args) != 2 or args[0] not in ("snapshot", "compare"):
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        return 2
    mode, path = args
    home = home or os.path.expanduser("~")
    orch_home = orch_home or os.path.join(home, ".orch")
    state = state or os.path.join(home, ".cache", "orchestrator")
    strict = bool(os.environ.get("CI")) or "--strict" in argv if strict is None else strict
    now = snapshot(home, orch_home, state, strict)
    if mode == "snapshot":
        Path(path).write_text(json.dumps(now), encoding="utf-8")
        return 0
    before = json.loads(Path(path).read_text(encoding="utf-8"))
    added = sorted(p for p in now if p not in before)
    changed = sorted(p for p in now if p in before and before[p] != now[p] and now[p] not in ("e", "dir"))
    if added or changed:
        print(f"home_guard: the tests wrote into the real home: {len(added)} new, {len(changed)} changed:", file=sys.stderr)
        for p in added[:20]:
            print("  new      " + p, file=sys.stderr)
        for p in changed[:20]:
            print("  changed  " + p, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # The runners export throwaway HOME / ORCH_HOME / ORCH_STATE_DIR; the real ones come in REAL_*.
    sys.exit(main(sys.argv[1:], home=os.environ.get("REAL_HOME") or None,
                  orch_home=os.environ.get("REAL_ORCH_HOME") or None,
                  state=os.environ.get("REAL_STATE_DIR") or None))
