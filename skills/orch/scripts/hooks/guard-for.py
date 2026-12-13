#!/usr/bin/env python3
"""usage: guard-for.py <codex|cursor|agy> <agent> <pane> [--worktree <path>] [--dry-run]

Wires pane-guard.py into one non-Claude 小弟 (launch.sh calls it; Claude uses settings-for.sh). Every config is for
this worker only; the user's ~/.codex, ~/.cursor and ~/.gemini stay untouched. Prints the extra CLI arguments,
shell-quoted, for launch.sh to append (agy needs none).
  codex   -c hooks.PreToolUse=[...] (the session-flags layer) + --dangerously-bypass-hook-trust: a hook outside
          ~/.codex/config.toml only runs once trusted, and trust is stored in the user's config.
  cursor  --plugin-dir <state>/agent-settings/<agent>-cursor-guard: a local plugin whose hooks/hooks.json has
          beforeShellExecution -> pane-guard-adapter.py cursor.
  agy     <worktree>/.agents/hooks.json (workspace hooks; agy has no per-session hook flag) PreToolUse run_command
          -> pane-guard-adapter.py agy. Kept out of git through info/exclude; never overwrites a file not ours
          (then it warns and launches unguarded, as before).
A missing guard file allows (same rule as settings-for.sh).
"""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARK = "orch-pane-guard"


def q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def guard_cmd(agent, pane, script, kind=None, allow=""):
    allow_out = f"printf '%s\\n' {q(allow)}; " if allow else ""
    run = f"ORCH_AGENT={q(agent)} HERDR_PANE_ID=\"${{HERDR_PANE_ID:-{pane}}}\" python3 \"$f\""
    return f"f={q(str(HERE / script))}; [ -f \"$f\" ] || {{ {allow_out}exit 0; }}; {run}" + (f" {kind}" if kind else "")


def codex(agent, pane):
    cmd = guard_cmd(agent, pane, "pane-guard.py")
    value = "[{matcher=%s,hooks=[{type=\"command\",command=%s,timeout=5}]}]" % (json.dumps("^Bash$"), json.dumps(cmd))
    return ["--dangerously-bypass-hook-trust", "-c", f"hooks.PreToolUse={value}"]


def cursor(agent, pane, dry):
    root = Path(os.environ.get("ORCH_STATE_DIR") or Path.home() / ".cache/orchestrator") / "agent-settings"
    plugin = root / f"{agent}-cursor-guard"
    manifest = {"name": MARK, "description": "orchestrator pane-guard for one 小弟", "hooks": "./hooks/hooks.json"}
    hooks = {"version": 1, "hooks": {"beforeShellExecution": [
        {"command": guard_cmd(agent, pane, "pane-guard-adapter.py", "cursor", '{"permission":"allow"}'), "timeout": 5}]}}
    if dry:
        print(f"[dry-run] cursor plugin {plugin}:", json.dumps(hooks, ensure_ascii=False), file=sys.stderr)
    else:
        (plugin / ".cursor-plugin").mkdir(parents=True, exist_ok=True)
        (plugin / "hooks").mkdir(exist_ok=True)
        (plugin / ".cursor-plugin/plugin.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        (plugin / "hooks/hooks.json").write_text(json.dumps(hooks, ensure_ascii=False, indent=2) + "\n")
    return ["--plugin-dir", str(plugin)]


def git(wt, *args):
    return subprocess.run(["git", "-C", str(wt), *args], capture_output=True, text=True)


def warn(why):
    print(f"guard-for: {why}; pane-guard NOT wired for this agy worker (nothing overwritten)", file=sys.stderr)
    return []


def agy(agent, pane, worktree, dry):
    hooks = {MARK: {"PreToolUse": [{"matcher": "run_command", "hooks": [
        {"type": "command", "command": guard_cmd(agent, pane, "pane-guard-adapter.py", "agy", "{\"decision\":\"allow\"}"), "timeout": 5}]}]}}
    if dry:
        print(f"[dry-run] agy {worktree}/.agents/hooks.json:", json.dumps(hooks, ensure_ascii=False), file=sys.stderr)
        return []
    wt = Path(worktree)
    target = wt / ".agents" / "hooks.json"
    rel = ".agents/hooks.json"
    if git(wt, "ls-files", "--error-unmatch", rel).returncode == 0:
        return warn(f"{rel} is tracked in this repo")
    if target.exists() and MARK not in target.read_text(errors="replace"):
        return warn(f"{target} exists and is not ours")
    if git(wt, "check-ignore", "-q", rel).returncode != 0:
        common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        if not common:
            return warn("cannot find the git dir to keep .agents/hooks.json out of commits")
        exclude = Path(common) / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write("/.agents/hooks.json\n")
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(hooks, ensure_ascii=False, indent=2) + "\n")
    return []


def main(argv):
    args = argv[1:]
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    worktree = None
    if "--worktree" in args:
        i = args.index("--worktree")
        worktree = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
    if len(args) != 3 or args[0] not in ("codex", "cursor", "agy"):
        sys.exit(__doc__.splitlines()[0])
    kind, agent, pane = args
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", agent):
        sys.exit(f"guard-for: bad agent name {agent!r}")
    if not re.fullmatch(r"[A-Za-z0-9_.:<>-]+", pane):
        sys.exit(f"guard-for: bad pane id {pane!r}")
    if kind == "codex":
        out = codex(agent, pane)
    elif kind == "cursor":
        out = cursor(agent, pane, dry)
    else:
        if not worktree:
            sys.exit("guard-for: agy needs --worktree")
        out = agy(agent, pane, worktree, dry)
    print(" ".join(shlex.quote(a) for a in out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
