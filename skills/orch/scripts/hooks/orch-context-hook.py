#!/usr/bin/env python3
"""Claude Code hook for the board's orch session: put the rules in front of orch when it is about to decide.

One command for three events (corvo-setup's hooks feature wires it into the account's settings.json):
  SessionStart (startup, resume, compact)  every rule, the credentials on hand (names only) and a short board status
  PreToolUse (Bash)                        refuses /bin/sleep and pkill; adds the one rule a command is about, at most
                                           once per HINT_TTL for each topic
  UserPromptSubmit                         records when the user really spoke (the auto notifications read it)

Rule hints look rules up by the title before the first 「。」, so renumbering never breaks them; a missing title means no
hint. Not orch, unreadable data or any error: exit 0 and stay silent.
"""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
CONTEXT_CAP = 9500  # Claude Code moves additionalContext above 10,000 characters to a file
STATUS_CAP = 3500
RESOURCES_CAP = 700
# A CLI counts as signed in when its login file exists; none of these files is opened, so an expired login still shows.
LOGIN_FILES = (("gh", ".config/gh/hosts.yml"), ("gcloud", ".config/gcloud/credentials.db"), ("aws", ".aws/credentials"),
               ("kubectl", ".kube/config"), ("turso", ".config/turso/settings.json"),
               ("wrangler", ".wrangler/config/default.toml"), ("wrangler", "Library/Preferences/.wrangler/config/default.toml"))
HINT_TTL = 30 * 60

BLOCKS = (
    (re.compile(r"(?:^|[\s;&|(])(?:/usr)?/bin/sleep\b|(?:^|[\s;&|(])(?:command|env)\s+sleep\b"),
     "不要繞過 sleep 限制：等 CI 用背景 gh pr checks --watch，等事件就結束這一回合，時間點用 bp set Kn next-check=…", True),
    (re.compile(r"(?:^|[\s;&|(])(?:/usr/bin/)?pkill\b"),
     "不用 pkill，可能殺到別人的程序：只殺自己記下的 process group 或 pid", False),
)
HINTS = (
    (re.compile(r"\bbp\s+add\b"), "add", ("一張卡一次交",)),
    (re.compile(r"\bbp\s+ask\b(?!\s+--rm)"), "ask", ("自己決定", "一張卡一次交")),
    (re.compile(r"\bbp\s+move\s+\S+\s+rev\b"), "rev", ("一張卡一次交",)),
    (re.compile(r"\bgh\s+pr\s+merge\b"), "merge", ("合併", "CI 紅")),
    (re.compile(r"\blaunch\.sh\b"), "launch", ("小弟",)),
    (re.compile(r"\bkubectl\b[^\n;|&]*\bexec\b"), "exec", ("查案",)),
    (re.compile(r"\b(gcloud|aws)\s+secrets"), "secret", ("查案", "密鑰與客戶資料")),
)


def load_guard():
    spec = importlib.util.spec_from_file_location("board_watch_stop_guard", HERE / "board-watch-stop-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def strip_quoted(command):
    """The shell words only: a brief or message that merely mentions pkill or gh pr merge must not count."""
    text = re.sub(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?(?:\n\s*\2\s*(?=\n|$)|\Z)", " ", command, flags=re.S)
    text = re.sub(r"'[^']*'", " ", text)
    return re.sub(r'"(?:[^"\\]|\\.)*"', " ", text)


def read_rules(board):
    try:
        rules = json.loads((board.parent / "orch-rules.json").read_text())
    except (OSError, ValueError):
        rules = json.loads(board.read_text()).get("rules", [])
    return [r for r in rules if isinstance(r, dict) and r.get("t")]


def board_status(board):
    r = subprocess.run([sys.executable, str(HERE.parent / "board.py"), "-b", str(board), "status"],
                       capture_output=True, text=True, timeout=8)
    return r.stdout if r.returncode == 0 else ""


def credential_dirs():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE.parent))
    import orch_home
    dirs = orch_home.setting("credential_dirs") or []
    return [d for d in dirs if isinstance(d, str) and d] if isinstance(dirs, list) else []


def resources():
    """Names only, so orch sees what exists before asking the user for a credential. Only ~/.ssh/config's Host lines are
    read; the folders in settings.json credential_dirs are listed, never opened."""
    home = Path.home()
    rows = []
    for folder in credential_dirs():
        try:
            names = sorted(p.name for p in Path(folder).expanduser().iterdir() if not p.name.startswith("."))
            if names:
                rows.append(f"{folder} 的檔名：" + "、".join(names))
        except OSError:
            pass
    try:
        hosts = [h for line in (home / ".ssh/config").read_text(errors="replace").splitlines()
                 if line.strip().lower().startswith("host ") for h in line.split()[1:] if not set(h) & set("*?!")]
        if hosts:
            rows.append("~/.ssh/config 的 Host：" + "、".join(dict.fromkeys(hosts)))
    except OSError:
        pass
    logins = list(dict.fromkeys(name for name, rel in LOGIN_FILES if (home / rel).exists()))
    if logins:
        rows.append("有登入檔的 CLI：" + "、".join(logins))
    return "\n".join(rows)[:RESOURCES_CAP]


def skill_doc():
    """The SKILL.md next to this hook, by the path the hook was started with (a symlinked install keeps its name)."""
    path = str(Path(__file__).absolute().parents[2] / "SKILL.md")
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def session_context(board, source):
    rules = "\n".join(f"R{r.get('r', '?')} [{r.get('cat', '')}] {r['t']}" for r in read_rules(board))
    head = f"[orch 規則全文，{source} 後自動帶回；以這份為準]\n{rules}\n"
    on_hand = resources()
    if on_hand:
        head += f"\n[手邊有的憑證，只有名稱；要 user 準備前先看這裡]\n{on_hand}\n"
    tail = f"\n[做法細節在 {skill_doc()}，要用時才讀]\n"
    try:
        status = board_status(board).strip()
    except (OSError, subprocess.SubprocessError):
        status = ""
    room = min(STATUS_CAP, CONTEXT_CAP - len(head) - len(tail) - 20)
    if status and room > 0:
        head += f"\n[看板現況]\n{status[:room]}\n"
    return (head + tail)[:CONTEXT_CAP]


def pop_bare_codes(board):
    path = board.parent / "orch-watch" / "bare-codes.json"
    try:
        codes = json.loads(path.read_text())
        path.unlink()
    except (OSError, ValueError):
        return ""
    return "上一則回覆這些編號沒配名字，user 看不懂：" + "、".join(codes[:8]) + "。下一則用「名稱」加編號。" if codes else ""


def fresh_topics(board, topics):
    path = board.parent / "orch-watch" / "hint-state.json"
    try:
        shown = json.loads(path.read_text())
        shown = shown if isinstance(shown, dict) else {}
    except (OSError, ValueError):
        shown = {}
    current = time.time()
    fresh = [t for t in topics if current - shown.get(t, 0) >= HINT_TTL]
    if fresh:
        shown.update({t: current for t in fresh})
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(shown))
    return fresh


def rule_hints(board, stripped):
    wanted = [(topic, titles) for pattern, topic, titles in HINTS if pattern.search(stripped)]
    if not wanted:
        return ""
    fresh = set(fresh_topics(board, [topic for topic, _ in wanted]))
    titles = [title for topic, names in wanted if topic in fresh for title in names]
    rules = read_rules(board)
    found = [r["t"] for title in dict.fromkeys(titles) for r in rules if r["t"].startswith(title + "。")]
    return "\n".join(found)


def emit(event, text):
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False))
    return 0


def pre_tool(board, payload):
    if payload.get("tool_name") != "Bash":
        return 0
    tool = payload.get("tool_input") or {}
    command = tool.get("command")
    if not isinstance(command, str):
        return 0
    stripped = strip_quoted(command)
    for pattern, why, background_ok in BLOCKS:
        if pattern.search(stripped) and not (background_ok and tool.get("run_in_background") is True):
            print(why, file=sys.stderr)
            return 2
    return emit("PreToolUse", "\n".join(x for x in (pop_bare_codes(board), rule_hints(board, stripped)) if x))


def user_prompt(board, payload):
    prompt = payload.get("prompt")
    if isinstance(prompt, str) and not prompt.lstrip().startswith("<"):
        watch = board.parent / "orch-watch"
        watch.mkdir(exist_ok=True)
        (watch / "user-last.json").write_text(json.dumps({"ts": time.time()}))
    return emit("UserPromptSubmit", pop_bare_codes(board))


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        board = load_guard().orch_board()
        if board is None or not isinstance(payload, dict):
            return 0
        event = payload.get("hook_event_name")
        if event == "SessionStart":
            return emit(event, session_context(board, payload.get("source") or "開工"))
        if event == "PreToolUse":
            return pre_tool(board, payload)
        if event == "UserPromptSubmit":
            return user_prompt(board, payload)
        return 0
    except Exception:
        return 0  # a broken hint must never stop orch's work


if __name__ == "__main__":
    sys.exit(main())
