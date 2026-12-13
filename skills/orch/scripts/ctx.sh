#!/bin/bash
# usage: ctx.sh [<session-id> | <transcript.jsonl>] [--pct | --json] [--limit <tokens>]
#        ctx.sh use <session-id>     remember a session for use outside herdr (inside herdr the pane's own session is found)
#        ctx.sh --alert              print one line only the first time usage crosses 65 / 75 / 85 %; silent otherwise
# Context in use = input + cache_read + cache_creation tokens of the newest main-chain API response in the transcript,
# the same formula the status line uses for context_window.used_percentage. It reads only the end of the transcript and
# prints numbers, never conversation text. Without an argument or `use`, it guesses the newest transcript of this
# directory's project and says so.
exec python3 - "$@" <<'PY'
import glob, json, os, re, sys
from datetime import datetime, timezone, timedelta

STATE = os.path.expanduser("~/.cache/orchestrator")
POINTER = os.path.join(STATE, "ctx-session")
LEVELS = (65, 75, 85)
TPE = datetime.now().astimezone().tzinfo
args = sys.argv[1:]

def opt(name):
    if name in args:
        i = args.index(name); v = args[i + 1]; del args[i:i + 2]; return v

if args[:1] == ["use"]:
    os.makedirs(STATE, exist_ok=True)
    open(POINTER, "w").write(args[1].strip())
    print("ctx session ->", args[1]); sys.exit()
limit_arg = opt("--limit")
mode = next((a for a in ("--pct", "--json", "--alert") if a in args), "")
args = [a for a in args if a not in ("--pct", "--json", "--alert")]

roots = [os.path.expanduser("~/.claude")] + sorted(glob.glob(os.path.expanduser("~/.claude-*")))
if os.environ.get("CLAUDE_CONFIG_DIR"):
    roots.insert(0, os.environ["CLAUDE_CONFIG_DIR"])

def find_session(sid):
    for r in roots:
        hit = glob.glob(os.path.join(r, "projects", "*", sid + ".jsonl"))
        if hit:
            return hit[0]

def herdr_self():
    """Inside herdr, the pane knows which Claude session runs in it (also true under Monitor, which inherits the env)."""
    if not os.environ.get("HERDR_PANE_ID"):
        return ""
    import subprocess
    try:
        r = subprocess.run(["herdr", "pane", "current"], capture_output=True, text=True, timeout=5)
        pane = json.loads(r.stdout)["result"]["pane"]
        return pane["agent_session"]["value"] if pane.get("agent") == "claude" else ""
    except Exception:
        return ""

guessed = False
target = args[0] if args else (herdr_self() or (open(POINTER).read().strip() if os.path.exists(POINTER) else ""))
if mode == "--alert" and not target:
    sys.exit(0)  # never alert on a guessed session
if target.endswith(".jsonl"):
    path = target
elif target:
    path = find_session(target)
    if not path:
        sys.exit(f"ctx: no transcript for session {target}")
else:
    slug = re.sub(r"[^A-Za-z0-9-]", "-", os.getcwd())
    cands = [p for r in roots for p in glob.glob(os.path.join(r, "projects", slug, "*.jsonl"))]
    if not cands:
        sys.exit("ctx: no transcript for this directory; pass a session id")
    path, guessed = max(cands, key=os.path.getmtime), True

def tail_records(path):
    """Yield parsed records from the end of the file backwards, reading 1 MB, then more if needed."""
    size = os.path.getsize(path)
    chunk = 1 << 20
    with open(path, "rb") as f:
        while True:
            start = max(0, size - chunk)
            f.seek(start)
            lines = f.read(size - start).split(b"\n")
            if start:
                lines = lines[1:]  # first line is probably cut
            for raw in reversed(lines):
                if raw.strip():
                    try:
                        yield json.loads(raw)
                    except ValueError:
                        pass
            if not start:
                return
            chunk *= 4
            # restart from the bigger window; callers stop at the first match, so repeats are cheap
            yield None

usage = compact = None
model = ""
for o in tail_records(path):
    if o is None:
        continue
    if o.get("subtype") == "compact_boundary" and not usage and not compact:
        compact = o
    if o.get("type") == "assistant" and not o.get("isSidechain") and (o.get("message") or {}).get("usage"):
        usage = o
        model = o["message"].get("model", "")
        break

def window(model):
    if limit_arg:
        return int(limit_arg)
    if os.environ.get("CLAUDE_CODE_DISABLE_1M_CONTEXT"):
        return 200_000
    m = model.lower()
    one_m = "[1m]" in m or re.search(r"(opus-(4-[7-9]|[5-9])|sonnet-[5-9]|haiku-[5-9]|fable)", m)
    return 1_000_000 if one_m else 200_000

if not usage and not compact:
    sys.exit("ctx: no API usage in this transcript yet")
size = window(model)
if compact:
    meta = compact.get("compactMetadata") or {}
    tokens, when, note = meta.get("postTokens") or 0, compact.get("timestamp", ""), "剛 compact，等下一次 API 呼叫才準"
else:
    u = usage["message"]["usage"]
    tokens = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
    when, note = usage.get("timestamp", ""), ""
pct = 100 * tokens / size
stamp = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(TPE).strftime("%m-%d %H:%M") if when else "?"
sid = os.path.basename(path)[:-6]

if mode == "--pct":
    print(round(pct)); sys.exit()
if mode == "--json":
    print(json.dumps({"session": sid, "tokens": tokens, "limit": size, "pct": round(pct, 1), "at": stamp, "compacted": bool(compact)})); sys.exit()
if mode == "--alert":
    f = os.path.join(STATE, f"ctx-alert-{sid}.json")
    try:
        st = json.load(open(f))
    except (OSError, ValueError):
        st = {"level": 0, "peak": 0}
    if compact or pct < st["peak"] - 15:  # compacted: start over
        st = {"level": 0, "peak": pct}
    st["peak"] = max(st["peak"], pct)
    crossed = [l for l in LEVELS if pct >= l > st["level"]]
    if crossed:
        st["level"] = crossed[-1]
        print(f"⚠ context {round(pct)}%（{tokens:,}／{size:,} tokens，門檻 {crossed[-1]}%）：安靜時先 bp state --write，再跑 self-compact.sh \"<要帶過去的事>\"，當回合最後一個動作；第一次需 user 同意過 --approve")
    os.makedirs(STATE, exist_ok=True)
    json.dump(st, open(f, "w"))
    sys.exit()
print(f"context 約 {tokens:,} tokens／上限 {size:,}／{pct:.0f}%（{stamp} 那次呼叫{'；' + note if note else ''}；auto-compact 約在 97%）"
      + (f"  [猜的：{sid}，請用 ctx.sh use <session-id>]" if guessed else ""))
PY
