#!/usr/bin/env python3
"""usage: pane-guard-adapter.py <cursor|agy>  (stdin: that CLI's pre-shell hook payload)

Runs pane-guard.py's verdict for CLIs whose hook format differs from Claude's (guard-for.py wires it):
  cursor  beforeShellExecution: reads .command; prints {"permission":"allow"} or {"permission":"deny",...}
  agy     PreToolUse run_command: reads .toolCall.args.CommandLine; prints {} (no opinion) or {"decision":"deny",...}
Always exits 0 with JSON on stdout. Allows when pane-guard.py is missing, the payload is unreadable, the guard
crashes, or both HERDR_PANE_ID and ORCH_AGENT are unset (same as pane-guard.py).
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ALLOW = {"cursor": {"permission": "allow"}, "agy": {"decision": "allow"}}


def command_of(kind, p):
    if kind == "cursor":
        return p.get("command") if p.get("hook_event_name") in (None, "beforeShellExecution") else None
    call = p.get("toolCall") or {}
    return (call.get("args") or {}).get("CommandLine") if call.get("name") == "run_command" else None


def deny(kind, msg):
    if kind == "cursor":
        return {"permission": "deny", "user_message": msg, "agent_message": msg}
    return {"decision": "deny", "reason": msg}


def decide(kind, raw, env):
    try:
        cmd = command_of(kind, json.loads(raw))
    except Exception:
        return ALLOW[kind]
    guard = Path(__file__).resolve().with_name("pane-guard.py")
    if not cmd or not (env.get("HERDR_PANE_ID") or env.get("ORCH_AGENT")) or not guard.is_file():
        return ALLOW[kind]
    try:
        spec = importlib.util.spec_from_file_location("pane_guard", guard)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        why = mod.verdict(str(cmd), env)
    except Exception:
        return ALLOW[kind]
    if not why:
        return ALLOW[kind]
    return deny(kind, mod.message(why))


def main(argv):
    kind = argv[1] if len(argv) > 1 else ""
    if kind not in ALLOW:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 0
    print(json.dumps(decide(kind, sys.stdin.read(), dict(os.environ)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
