#!/usr/bin/env python3
"""A stand-in terminal for tests: the subset of herdr's CLI that orch uses, with its state in $ORCH_FAKE_TERMINAL.

Used by fake.py (Python) and fake.zsh (launch.sh). Never talks to a real terminal; `worktree create` makes a real git
worktree so launch.sh's checks on the returned path hold. Files in $ORCH_FAKE_TERMINAL:
  log.jsonl      every call, one JSON list of arguments per line
  panes.json     {pane: {"cwd", "name", "workspace", "status", "repo"}}; an agent shows in `agent list` once named
  screen         what `pane read` / `agent read` print (default: a Claude prompt that is ready)
  runs.jsonl     [pane, command] for each `pane run`
  prompts.jsonl  [pane, text] for each `agent prompt`
Without $ORCH_FAKE_TERMINAL nothing is written and the lists are empty.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

READY = "auto mode on"


def opt(args, flag, default=""):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else default


def main(args):
    state = Path(os.environ["ORCH_FAKE_TERMINAL"]) if os.environ.get("ORCH_FAKE_TERMINAL") else None

    def append(name, row):
        if state:
            state.mkdir(parents=True, exist_ok=True)
            with open(state / name, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def panes():
        try:
            return json.loads((state / "panes.json").read_text())
        except (OSError, TypeError, ValueError):
            return {}

    def save(data):
        if state:
            (state / "panes.json").write_text(json.dumps(data))

    def new_pane(data, cwd, workspace=None, repo=""):
        if workspace is None:
            workspace = f"w{len({p['workspace'] for p in data.values()}) + 1}"
        pane = f"{workspace}:p{sum(p['workspace'] == workspace for p in data.values()) + 1}"
        data[pane] = {"cwd": cwd, "name": None, "workspace": workspace, "status": "idle", "repo": repo}
        save(data)
        return pane

    def out(result):
        print(json.dumps({"result": result}))
        return 0

    append("log.jsonl", args)
    verb = tuple(args[:2])
    data = panes()
    if verb == ("agent", "list"):
        return out({"agents": [{"name": p["name"], "pane_id": k, "agent_status": p["status"], "cwd": p["cwd"],
                                "workspace_id": p["workspace"], "agent": "claude"} for k, p in data.items() if p["name"]]})
    if verb == ("workspace", "list"):
        seen = {}
        for p in data.values():
            seen.setdefault(p["workspace"], {"workspace_id": p["workspace"],
                                             "worktree": {"checkout_path": p["cwd"], "repo_root": p["repo"]}})
        return out({"workspaces": list(seen.values())})
    if verb == ("workspace", "close") and len(args) > 2:
        save({k: p for k, p in data.items() if p["workspace"] != args[2]})
        return out({})
    if verb == ("pane", "close") and len(args) > 2:
        save({k: p for k, p in data.items() if k != args[2]})
        return out({})
    if verb == ("worktree", "create"):
        cwd, path = opt(args, "--cwd"), opt(args, "--path")
        r = subprocess.run(["git", "-C", cwd, "worktree", "add", "-q", "-b", opt(args, "--branch"), path,
                            opt(args, "--base")], capture_output=True, text=True)
        if r.returncode:
            print(json.dumps({"error": {"code": "worktree_failed", "message": r.stderr.strip()}}), file=sys.stderr)
            return 1
        pane = new_pane(data, path, repo=cwd)
        return out({"root_pane": {"pane_id": pane}, "worktree": {"path": path},
                    "workspace": {"workspace_id": data[pane]["workspace"]}})
    if verb == ("worktree", "open"):
        path = opt(args, "--path")
        pane = new_pane(data, path, repo=opt(args, "--cwd"))
        return out({"root_pane": {"pane_id": pane}, "workspace": {"workspace_id": data[pane]["workspace"],
                                                                  "worktree": {"checkout_path": path}}})
    if verb == ("tab", "create"):
        pane = new_pane(data, opt(args, "--cwd"), workspace=opt(args, "--workspace"))
        return out({"root_pane": {"pane_id": pane}})
    if verb == ("pane", "run") and len(args) > 3:
        append("runs.jsonl", [args[2], args[3]])
        return 0
    if verb in (("pane", "send-keys"), ("agent", "send-keys")):
        return 0
    if verb == ("agent", "rename") and len(args) > 3:
        if args[2] in data:
            data[args[2]]["name"] = args[3]
            save(data)
        return 0
    if verb in (("pane", "read"), ("agent", "read")):
        try:
            print((state / "screen").read_text())
        except (OSError, TypeError):
            print(READY)
        return 0
    if verb == ("agent", "prompt") and len(args) > 3:
        append("prompts.jsonl", [args[2], args[3]])
        return out({"type": "agent_info"})
    print(f"fake_terminal: not supported: {' '.join(args[:2])}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
