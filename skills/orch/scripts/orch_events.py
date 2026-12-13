#!/usr/bin/env python3
"""One append-only event log, the file board.py reads (bp events-file).

launch.sh points every agent on a real card (and its hooks) at it, by absolute path, wherever its repo or cwd is. Only an
agent without a card, or not started by launch.sh, falls back to <main checkout>/.orch/events.jsonl of its own repo.
Line = {"ts", "agent", "card", "kind", "summary", ...optional "stage", "result_link", "pr", "needs", "src", "cwd", "rest"}.
"rest": a done an agent reports carries the 尚餘 scope line of its status file (<cwd>/.orch/status-<agent>.md, else
status.md), "" when that file has none. Anything but 無 keeps the card in progress and tells orch what is left.
A done an agent reports needs four fields, each from its flag or else the status file's labelled line:
  --status / 狀態：  做完 | 做完但有疑慮 | 卡住 | 缺資料   (DONE, DONE_WITH_CONCERNS, BLOCKED, NEEDS_CONTEXT also work)
  --verify / 驗證：  the commands run and their results (not 無)
  --rest   / 尚餘 scope：  無, or what is left
  --risk   / 風險：  無, or what could go wrong
A missing or wrong one refuses the done (nothing is written) and prints an example. The event carries "status",
"verify", "rest", "risk" (local paths and secrets hidden). bp's own done (--src bp) needs none of them.

CLI (what the BRIEF tells 小弟 to run; report.sh is the short form):
  orch_events.py <kind> "<白話一句>" [--card K12] [--stage S] [--result <url|/abs/path>] [--pr N] [--needs 決定|看|無]
                 [--status S --verify V --rest R --risk K]   (done)
                 [--agent NAME] [--src agent|hook|bp|watch] [--events PATH]
  orch_events.py path            print the events file this cwd resolves to
  orch_events.py register --pane P --agent NAME [--card K12|none] [--events PATH]    (launch.sh: who runs in pane P)
kind = started | stage | blocked | done | pr-open | question | idle-unreported | waiting | loop (turn hook only:
       the same command failed with the same error 3 times in a row)
Path: --events > the pane's registration > $ORCH_EVENTS > <main checkout of cwd's repo>/.orch/events.jsonl.
Agent: --agent > the pane's registration (launch.sh, also when it reuses a pane) > $ORCH_AGENT > herdr pane name.
Card: an explicit --card that is not Done > the agent's own live card on the board (looked up by agent name)
      > --card as given > $ORCH_CARD (the card at launch). board.py moves an event for a Done card to the agent's live
      card, or wakes orch when there is none; it never drops it.
"""

import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from text_safety import check_report_text as check_text

TPE = datetime.now().astimezone().tzinfo  # the machine's own time zone
KINDS = (
    "started",
    "stage",
    "blocked",
    "done",
    "pr-open",
    "question",
    "idle-unreported",
    "waiting",
    "loop",
)
NEEDS = ("決定", "看", "無")
# Every agent event wakes orch; the waiter's SETTLE window batches concurrent changes.
LEVEL = {kind: "now" for kind in KINDS}
JUDGE = tuple(k for k, v in LEVEL.items() if v == "now")


REST_LINE = re.compile(r"尚餘\s*(?:scope|範圍)[\s*_]*[:：][\s*_]*(.*)", re.I)
REST_NONE = ("無", "无", "none")
# A done an agent reports needs these four, from --status/--verify/--rest/--risk or the status file's lines.
STATUSES = ("做完", "做完但有疑慮", "卡住", "缺資料")
STATUS_ALIAS = {"done": "做完", "done_with_concerns": "做完但有疑慮", "blocked": "卡住", "needs_context": "缺資料"}
FIELD_LINES = {
    "status": re.compile(r"^\s*[-*•]?\s*[*_]*狀態[*_\s]*[:：][\s*_]*(.*)"),
    "verify": re.compile(r"^\s*[-*•]?\s*[*_]*驗證[*_\s]*[:：][\s*_]*(.*)"),
    "rest": REST_LINE,
    "risk": re.compile(r"^\s*[-*•]?\s*[*_]*風險[*_\s]*[:：][\s*_]*(.*)"),
}
FIELD_NAMES = {"status": "狀態", "verify": "驗證", "rest": "尚餘 scope", "risk": "風險"}
DONE_EXAMPLE = """done 要四欄，可以用參數，也可以寫在狀態檔（status.md 或 status-<agent>.md 裡自己那段）：
  狀態：做完｜做完但有疑慮｜卡住｜缺資料（四選一）
  驗證：跑了什麼指令、結果（例：pnpm test auth：42 passed）
  尚餘 scope：無（或還沒做的部分；不是「無」卡會留在進行中）
  風險：無（或可能出錯、要人留意的地方）
範例：
  report.sh done "登入逾時修好了" --card K12 --status 做完 --verify "pnpm test auth：42 passed" --rest 無 --risk 無"""


def section_for(text, agent):
    """A shared status.md keeps one `## <task>` section per agent: the one naming this agent, else the whole file."""
    key = re.sub(r"[^a-z0-9]", "", agent.lower())
    for sec in re.split(r"(?m)^## ", text)[1:]:
        if key and key in re.sub(r"[^a-z0-9]", "", sec.split("\n", 1)[0].lower()):
            return sec
    return text


def status_rest(cwd, agent=""):
    """The 尚餘 scope line of the agent's status file: its text, "" when the file has no such line, None when no file.
    The last such line wins (an appended log has the newest last); an empty one takes the indented list under it."""
    return status_field(cwd, agent, REST_LINE)


def status_field(cwd, agent, pattern):
    """One labelled line of the agent's status file, read the way status_rest describes."""
    for name in ([f"status-{agent}.md"] if agent else []) + ["status.md"]:
        try:
            with open(os.path.join(cwd or ".", ".orch", name), encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            continue
        lines, found = section_for(text, agent).splitlines(), ""
        for i, line in enumerate(lines):
            m = pattern.search(line)
            if not m:
                continue
            value, indent = m.group(1).strip(), len(line) - len(line.lstrip())
            if not value:
                below = []
                for nxt in lines[i + 1:]:
                    if not nxt.strip() or len(nxt) - len(nxt.lstrip()) <= indent:
                        break
                    below.append(nxt.strip().lstrip("-*• ").strip())
                value = "；".join(x for x in below if x)
            found = value
        return found
    return None


def done_fields(kv, cwd, agent):
    """The four fields of a done (a flag wins over the status file) and the problems with them."""
    got = {}
    for key, pattern in FIELD_LINES.items():
        flag = kv.get(key)
        got[key] = (flag if flag is not None else status_field(cwd, agent, pattern) or "").strip()
    missing = [FIELD_NAMES[k] for k, v in got.items() if not v or (k == "verify" and rest_done(v))]
    problems = [f"缺：{'、'.join(missing)}"] if missing else []
    if got["status"]:
        status = got["status"].strip("*`_ 。.").strip()
        status = STATUS_ALIAS.get(status.lower(), status)
        if status in STATUSES:
            got["status"] = status
        else:
            problems.append(f"狀態「{got['status'][:20]}」不是四選一（{'／'.join(STATUSES)}）")
    return got, problems


def report_text(value, n=200):
    """A free-text field for the board: secrets and laptop paths are hidden, not refused (verification names files)."""
    from text_safety import redact_report_paths, redact_secrets

    t = re.sub(r"\s+", " ", redact_secrets(value)).strip()
    t = redact_report_paths(redact_secrets(t))
    return t[:n] + ("…" if len(t) > n else "")


def rest_done(value):
    """True when a 尚餘 scope text says nothing is left."""
    return str(value or "").strip().strip("*`_ ").rstrip("。.；;！!").strip().lower() in REST_NONE


def now_iso():
    return datetime.now(TPE).isoformat(timespec="seconds")


def main_checkout(cwd):
    try:
        r = subprocess.run(
            [
                "git",
                "-C",
                cwd,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (
        os.path.dirname(r.stdout.strip())
        if not r.returncode and r.stdout.strip()
        else ""
    )


def events_path(explicit=None, cwd=None):
    if explicit:
        return os.path.abspath(explicit)
    if os.environ.get("ORCH_EVENTS"):
        return os.environ["ORCH_EVENTS"]
    top = main_checkout(cwd or os.getcwd())
    if not top:
        sys.exit(
            "orch_events: not inside a git repo and ORCH_EVENTS is not set; pass --events <abs path>"
        )
    return os.path.join(top, ".orch", "events.jsonl")


def state_dir():
    return os.environ.get("ORCH_STATE_DIR") or os.path.expanduser(
        "~/.cache/orchestrator"
    )


def registry_path(pane):
    return os.path.join(
        state_dir(), "panes", re.sub(r"[^A-Za-z0-9_.-]", "_", pane) + ".json"
    )


def registered(pane=None):
    """What launch.sh last registered for this herdr pane ({agent, card, events}); {} when nothing."""
    pane = pane or os.environ.get("HERDR_PANE_ID")
    if not pane:
        return {}
    try:
        with open(registry_path(pane)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def register(pane, agent, card="", events=""):
    p = registry_path(pane)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    data = {
        "agent": agent,
        "card": "" if card in ("", "none", "-") else card.upper(),
        "events": events,
        "at": now_iso(),
    }
    with open(p + ".tmp", "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)
    return data


def board_cards():
    """Cards of the board orch uses ($ORCH_BOARD, else the `bp use` pointer); [] if it cannot be read."""
    path = os.environ.get("ORCH_BOARD")
    if not path:
        try:
            with open(os.path.join(state_dir(), "board-path")) as f:
                path = f.readline().strip()
        except OSError:
            return []
    try:
        with open(path) as f:
            return json.load(f).get("tasks", [])
    except (OSError, ValueError):
        return []


def resolve_card(agent, explicit="", fallback=""):
    """The card an event belongs to. See the module doc; board.py checks again when it reads the event."""
    tasks = board_cards()
    by_k = {f"K{t.get('k')}": t for t in tasks}
    explicit, fallback = explicit.strip().upper(), fallback.strip().upper()
    if explicit and explicit in by_k and by_k[explicit].get("s") != "done":
        return explicit
    mine = [
        t
        for t in tasks
        if t.get("s") != "done"
        and agent in [x.strip() for x in str(t.get("a", "")).split(",")]
    ]
    if mine:
        if fallback in [f"K{t['k']}" for t in mine]:
            return fallback
        mine.sort(key=lambda t: str((t.get("ev") or {}).get("ts", "")), reverse=True)
        return f"K{mine[0]['k']}"
    return explicit or fallback


def agent_name(explicit=""):
    """A pane id can be reused by herdr for a new pane: trust the registration only for a session launch.sh started
    (ORCH_AGENT set) or when herdr shows the registered name on this pane (launch.sh renamed it)."""
    if explicit:
        return explicit
    reg = registered().get("agent")
    if reg and os.environ.get("ORCH_AGENT"):
        return reg
    name = herdr_name()
    return (reg if reg and reg == name else "") or os.environ.get("ORCH_AGENT") or name


def herdr_name():
    if not os.environ.get("HERDR_PANE_ID"):
        return ""
    try:
        r = terminal().list_agents()
        for a in json.loads(r.stdout)["result"]["agents"]:
            if a.get("pane_id") == os.environ["HERDR_PANE_ID"]:
                return a.get("name") or ""
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        pass
    return ""


def terminal():
    """The terminal settings.json picks (adapters/), loaded on first use: a hook that never asks pays nothing."""
    if not _TERMINAL:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # skills/orch: ports and adapters
        if here not in sys.path:
            sys.path.insert(0, here)
        import adapters

        _TERMINAL.append(adapters.load(
            "terminal", run=lambda *cmd, **kw: subprocess.run(list(cmd), capture_output=True, text=True, timeout=10)))
    return _TERMINAL[0]


_TERMINAL = []


def append(path, ev):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps(ev, ensure_ascii=False) + "\n"
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(line)
        fcntl.flock(f, fcntl.LOCK_UN)
    return ev


def make(
    kind,
    summary,
    agent="",
    card="",
    stage="",
    result="",
    pr=None,
    needs="",
    src="agent",
    cwd="",
):
    check_text(summary)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if needs and needs not in NEEDS:
        raise ValueError(f"needs must be one of {', '.join(NEEDS)}")
    card = card.strip().upper()
    if card and not re.fullmatch(r"K\d+", card):
        raise ValueError("card must look like K12")
    ev = {
        "ts": now_iso(),
        "agent": agent,
        "card": card,
        "kind": kind,
        "summary": summary.strip(),
    }
    for k, v in (
        ("stage", stage),
        ("result_link", result),
        ("pr", pr),
        ("needs", needs),
        ("src", src),
        ("cwd", cwd),
    ):
        if v not in ("", None):
            ev[k] = v
    return ev


def read(path, offset=0):
    """Events after byte offset; returns (events, new_offset). A torn last line is left for the next read."""
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return [], offset
    out, used = [], 0
    for raw in data.split(b"\n")[:-1]:
        used += len(raw) + 1
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue  # malformed old event lines do not become fabricated events
    return out, offset + used


def cli(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "path":
        print(events_path(argv[1] if len(argv) > 1 else None))
        return 0
    if argv[0] == "register":
        kv = dict(zip(argv[1::2], argv[2::2], strict=False))
        if not kv.get("--pane") or not kv.get("--agent"):
            sys.exit(
                "usage: orch_events.py register --pane P --agent NAME [--card K12|none] [--events PATH]"
            )
        print(
            json.dumps(
                register(
                    kv["--pane"],
                    kv["--agent"],
                    kv.get("--card", ""),
                    kv.get("--events", ""),
                ),
                ensure_ascii=False,
            )
        )
        return 0
    if len(argv) > 1 and argv[0] in KINDS:
        try:
            check_text(argv[1])  # summary is positional even when a private-key header starts with --
        except ValueError as exc:
            sys.exit(f"orch_events: {exc}")
    pos, kv = [], {}
    i = 0
    while i < len(argv):
        if argv[i].startswith("--") and i + 1 < len(argv):
            kv[argv[i][2:]] = argv[i + 1]
            i += 2
        else:
            pos.append(argv[i])
            i += 1
    if len(pos) < 2:
        sys.exit('usage: orch_events.py <kind> "<白話一句>" [--card K12] ...')
    if re.search(r"(^|[\s/（(「])\.orch/", pos[1]):
        sys.exit(
            "summary 不要放 .orch/ 路徑（user 在手機打不開）；結果檔用 --result <絕對路徑>"
        )
    agent = agent_name(kv.get("agent", ""))
    reg = registered()
    start_card = (
        reg.get("card") if reg.get("agent") == agent else ""
    ) or os.environ.get("ORCH_CARD", "")
    try:
        ev = make(
            pos[0],
            pos[1],
            agent=agent,
            card=resolve_card(agent, kv.get("card", ""), start_card)
            if agent
            else (kv.get("card") or start_card),
            stage=kv.get("stage", ""),
            result=kv.get("result", ""),
            pr=int(kv["pr"].lstrip("#")) if kv.get("pr") else None,
            needs=kv.get("needs", ""),
            src=kv.get("src", "agent"),
            cwd=os.getcwd(),
        )
    except ValueError as e:
        sys.exit(f"orch_events: {e}")
    note = ""
    if ev["kind"] == "done" and ev.get("src") == "agent":
        fields, problems = done_fields(kv, os.getcwd(), agent)
        if problems:
            sys.exit(f"report.sh done 退回（沒寫進事件檔）：{'；'.join(problems)}。\n{DONE_EXAMPLE}")
        rest = fields["rest"]
        ev.update(status=fields["status"], verify=report_text(fields["verify"]), rest=report_text(rest),
                  risk=report_text(fields["risk"]))
        if not rest_done(rest):
            note = (f"（尚餘 scope：{rest[:60]}；不是「無」，看板會把卡留在進行中並提醒 orch。"
                    "真的做完就把尚餘 scope 寫成 無 再回報）")
    path = events_path(kv.get("events") or reg.get("events"))
    append(path, ev)
    print(f"event {ev['kind']} {ev['card'] or '-'} -> {path}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
