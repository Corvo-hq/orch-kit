#!/usr/bin/env python3
"""Turn hook for 小弟 sessions: a turn that ends without a report becomes an event for orch.
  - no report this turn (only started, or nothing) and the caller is Claude Code
                                         -> block the stop, the reason says which report.sh line to run. At most
                                            MAX_BLOCKS times per turn; after that the turn ends and is recorded below.
  - no event at all this turn            -> idle-unreported (wakes orch)
  - progress (started/stage) but no done -> waiting (wakes orch in the same 20-second SETTLE batching flow as all events)
A report is done, blocked, question, pr-open or stage: a sub-PM's relay turn gets out with one `report.sh stage` line.
A turn waiting on a running background task is never blocked. codex notify and pi ignore the hook's output, so they are
never blocked either (the same hook copy runs for them; their session ids start with codex-/pi-).
Identity: the pane's registration by launch.sh (it re-registers a reused pane) wins over ORCH_AGENT; the card is the
agent's live card on the board (orch_events.resolve_card), else ORCH_CARD from launch.

Claude Code: one command for UserPromptSubmit and Stop, hook JSON on stdin (wired by settings-for.sh).
codex notify:  orch-turn-hook.py '<agent-turn-complete JSON>'      (see codex-notify.sh)

Claude Code PostToolUseFailure (Bash): the same command failing with the same error 3 times in a row, within 30 minutes,
writes one `loop` event (board.py wakes orch with advice). Numbers in the error (timings, pids) do not count as a change.
State: ${ORCH_STATE_DIR}/loops/<session_id>.json. Other CLIs have no failure hook yet.

Inert unless ORCH_AGENT is set or launch.sh registered the pane. Never fails the agent: every error is swallowed (the
stop is then allowed), exit 0, < 2 s.
Turn start lives in ${ORCH_STATE_DIR:-~/.cache/orchestrator}/turns/<session_id>.json.
"""

import fcntl
import hashlib
import json
import os
import re
import signal
import socket
import sys
import time
from contextlib import suppress
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from text_safety import check_report_text, redact_report_paths, redact_secrets  # noqa: E402

TERMINAL = ("done", "blocked", "question", "pr-open")
REPORTED = TERMINAL + ("stage",)
HOOK_KINDS = ("idle-unreported", "waiting", "loop")  # this hook's own lines, never the agent reporting
LOOP_TIMES = 3
LOOP_WINDOW_S = 30 * 60
TAIL_BYTES = 512 * 1024
MAX_BLOCKS = 2
# The hook installed both globally and per agent runs twice for one stop: the same message within this many seconds
# is that one stop, so it gets the same answer and is counted once.
SAME_STOP_SECONDS = 2.0
REPORT_SH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "report.sh")


def state_dir():
    return os.environ.get("ORCH_STATE_DIR") or os.path.expanduser(
        "~/.cache/orchestrator"
    )


def turn_file(session):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session or "nosession")[:120]
    return os.path.join(state_dir(), "turns", safe + ".json")


def load_turn(session):
    try:
        with open(turn_file(session)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_turn(session, data):
    p = turn_file(session)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def epoch(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def agent_events(path, agent, since):
    """This agent's events with ts >= since (second resolution), oldest first; reads only the file's tail."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if size > TAIL_BYTES:
        lines = lines[1:]
    out = []
    for raw in lines:
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        t = epoch(ev.get("ts")) if isinstance(ev, dict) else None
        if t is not None and ev.get("agent") == agent and t >= int(since):
            out.append(ev)
    return out


def status_stage(cwd, agent):
    for name in (f"status-{agent}.md", "status.md"):
        try:
            with open(os.path.join(cwd, ".orch", name)) as f:
                for line in f:
                    if line.startswith("stage:"):
                        return line[6:].strip()
        except OSError:
            continue
    return ""


def tag_pane(value):
    sock, pane = os.environ.get("HERDR_SOCKET_PATH"), os.environ.get("HERDR_PANE_ID")
    if not sock or not pane or not value:
        return
    key = re.sub(r"[^A-Za-z0-9_-]", "-", value)[:64] or "?"
    req = {
        "id": f"orch-hook:{time.time()}",
        "method": "pane.report_metadata",
        "params": {
            "pane_id": pane,
            "source": "orch",
            "tokens": {"orch_stage": key},
            "ttl_ms": 86400000,
        },
    }
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(0.8)
    try:
        s.connect(sock)
        s.sendall((json.dumps(req) + "\n").encode())
        s.recv(4096)
    finally:
        s.close()


def flatten(text, n=80):
    # Only secrets are scanned before truncation; an ordinary repo filename beyond n must not erase progress.
    t = redact_secrets(text or "")
    t = re.sub(r"\s+", " ", t).strip()
    t = redact_secrets(t)  # whitespace merging can form a Bearer token
    t = t[:n] + ("…" if len(t) > n else "")
    t = redact_report_paths(t)
    try:
        check_report_text(t)  # validate the exact final string that make() will receive
    except ValueError:
        t = "摘要含機密或本機路徑，已省略；請在本機核對"
    return t


def on_prompt(h):
    data = load_turn(h.get("session_id"))
    data["start"] = time.time()
    save_turn(h.get("session_id"), data)


def can_block(h):
    """Only Claude Code reads a Stop hook's decision (it sends transcript_path); codex notify and pi do not."""
    session = str(h.get("session_id") or "")
    return bool(h.get("transcript_path")) and not session.startswith(("codex-", "pi-"))


def block_reason(n, card):
    rs, c = REPORT_SH, f" --card {card}" if card else ""
    return (
        f"orch 還沒收到你這一輪的回報（第 {n}/{MAX_BLOCKS} 次提醒；之後會放行，記成「停了沒回報」並叫醒 orch）。"
        "停下前先跑下面其中一行：\n"
        f'- 做完：{rs} done "<白話結論一句>"{c} --status 做完 --verify "<指令>：<結果>" --rest 無 --risk 無'
        "（狀態四選一：做完／做完但有疑慮／卡住／缺資料）\n"
        f'- 只是轉達、做到一半或在等別人：{rs} stage "<白話一句>"{c}\n'
        f'- 要 orch 或 user 回答：{rs} question "<白話一句>"{c}；卡住：{rs} blocked "<白話一句>"{c}'
    )


def decide_block(data, h, start):
    """Which block of this turn this stop is (1..MAX_BLOCKS), or None to let it end. Keeps the count in data."""
    turn = start or "nostart"  # no UserPromptSubmit seen: the count still stops at MAX_BLOCKS
    if data.get("blocks_for") != turn:
        data.update(blocks_for=turn, blocks=0, blocked_at=0, blocked_sig="")
    sig = hash_text(h.get("last_assistant_message"))
    if data["blocks"] and data.get("blocked_sig") == sig and time.time() - data["blocked_at"] < SAME_STOP_SECONDS:
        return data["blocks"]  # the parallel copy of the stop just blocked
    if data["blocks"] >= MAX_BLOCKS:
        return None
    data.update(blocks=data["blocks"] + 1, blocked_at=time.time(), blocked_sig=sig)
    return data["blocks"]


def hash_text(text):
    import hashlib

    return hashlib.sha1(str(text or "").encode()).hexdigest()[:16]


def on_stop(h, agent, start_card, events=""):
    import orch_events

    session, cwd = h.get("session_id"), h.get("cwd") or os.getcwd()
    try:
        path = orch_events.events_path(events or None, cwd=cwd)
    except SystemExit:
        return
    lock_path = turn_file(session) + ".lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    # The same hook installed both globally and per agent runs twice in parallel: serialise, report once per turn.
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_turn(session)
        start, last_stop = data.get("start"), data.get("last_stop")
        # Did a prompt (orch, the user) start this turn after the previous turn ended? Blocked stops do not end a turn.
        # None when unknown (codex has no turn start).
        prompted = (start > (data.get("turn_end") or 0)) if start else None
        # codex has no turn-start event: its turn began where the previous one ended. No record: look at everything.
        begin = start or last_stop or 0
        data["last_stop"] = time.time()
        # the hook's own lines (an earlier idle-unreported/waiting) are not the agent reporting progress
        evs = [
            e
            for e in agent_events(path, agent, begin)
            if e.get("kind") not in HOOK_KINDS
        ]
        stage = status_stage(cwd, agent)
        latest = evs[-1] if evs else None
        running = [
            t
            for t in (h.get("background_tasks") or [])
            if isinstance(t, dict) and t.get("status") == "running"
        ]
        n = None
        if (
            can_block(h)
            and not running
            and not (start and data.get("reported_for") == start)
            and not any(e.get("kind") in REPORTED for e in evs)
        ):
            n = decide_block(data, h, start)
        if not n:
            data["turn_end"] = data["last_stop"]
        if n:
            block = {"decision": "block", "reason": block_reason(n, orch_events.resolve_card(agent, "", start_card))}
            tag = stage or "unreported"
        elif latest and latest.get("kind") in TERMINAL:
            tag = latest.get("stage") or latest["kind"]
        elif running:
            # The turn ended but a background task will wake the agent again: not idle, so no false alarm.
            # board.py reads the -bg suffix to skip its stall alarm; the token expires after 24 h, so a hung job still alerts.
            tag = f"{stage[:60]}-bg" if stage else "waiting-bg"
        elif start and data.get("reported_for") == start:
            tag = stage or "idle-unreported"
        else:
            card = orch_events.resolve_card(agent, "", start_card)
            if latest:
                kind, msg = (
                    "waiting",
                    "這一輪結束，最後進度：" + flatten(latest.get("summary")),
                )
            else:
                kind, msg = (
                    "idle-unreported",
                    "這一輪結束了但沒有回報："
                    + flatten(h.get("last_assistant_message")),
                )
            ev = orch_events.make(
                kind,
                msg,
                agent=agent,
                stage=stage or (latest or {}).get("stage", ""),
                src="hook",
                card=card,
                cwd=cwd,
            )
            if prompted is not None:
                ev["prompted"] = prompted  # the board quiets only an unprompted turn after a final report
            orch_events.append(path, ev)
            data["reported_for"] = start
            tag = stage or kind
        save_turn(session, data)
    if n:
        sys.stdout.write(json.dumps(block, ensure_ascii=False) + "\n")
        sys.stdout.flush()  # main() ends with os._exit, which does not flush
    with suppress(OSError):
        tag_pane(tag)


def loop_step(state, sig, now):
    """Consecutive failures with one signature inside LOOP_WINDOW_S; True exactly when the run reaches LOOP_TIMES."""
    if state.get("sig") != sig:
        state = {"sig": sig, "at": []}
    at = [x for x in state.get("at", []) if now - x < LOOP_WINDOW_S] + [now]
    state["at"] = at[-LOOP_TIMES:]
    hit = len(at) == LOOP_TIMES
    if hit:
        state["at"] = []  # the next alert needs three more
    return state, hit


def failure_signature(command, error):
    norm = re.sub(r"0x[0-9a-f]+|\d+(?:\.\d+)?", "#", str(error or "")[-2000:], flags=re.I)
    norm = re.sub(r"\s+", " ", norm).strip()
    return hashlib.sha256(f"{' '.join(str(command).split())}\0{norm}".encode()).hexdigest()[:16]


def on_failure(h, agent, start_card, events=""):
    if h.get("tool_name") != "Bash" or h.get("is_interrupt"):
        return
    import orch_events

    command = (h.get("tool_input") or {}).get("command") or ""
    if not command:
        return
    session, cwd = h.get("session_id"), h.get("cwd") or os.getcwd()
    p = os.path.join(state_dir(), "loops", re.sub(r"[^A-Za-z0-9_.-]", "_", session or "nosession")[:120] + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(p) as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        state, hit = loop_step(state, failure_signature(command, h.get("error")), time.time())
        with open(p + ".tmp", "w") as f:
            json.dump(state, f)
        os.replace(p + ".tmp", p)
    if not hit:
        return
    try:
        path = orch_events.events_path(events or None, cwd=cwd)
    except SystemExit:
        return
    orch_events.append(path, orch_events.make(
        "loop", f"同一指令同一錯誤連續 {LOOP_TIMES} 次：" + flatten(command, 60), agent=agent, src="hook",
        card=orch_events.resolve_card(agent, "", start_card), cwd=cwd))


def from_codex(arg):
    n = json.loads(arg, strict=False)
    if n.get("type") != "agent-turn-complete":
        return None
    return {
        "hook_event_name": "Stop",
        "session_id": "codex-"
        + str(n.get("thread-id") or os.environ.get("ORCH_AGENT")),
        "cwd": n.get("cwd") or os.getcwd(),
        "last_assistant_message": n.get("last-assistant-message") or "",
    }


def main():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import orch_events

    reg = orch_events.registered()
    agent = reg.get("agent") or os.environ.get("ORCH_AGENT")
    if not agent:
        return
    start_card = (
        reg.get("card", "")
        if reg.get("agent") == agent
        else os.environ.get("ORCH_CARD", "")
    )
    h = (
        from_codex(sys.argv[-1])
        if len(sys.argv) > 1
        else json.loads(sys.stdin.read() or "{}", strict=False)
    )
    if not isinstance(h, dict):
        return
    ev = h.get("hook_event_name")
    if ev == "UserPromptSubmit":
        on_prompt(h)
    elif ev == "PostToolUseFailure":
        on_failure(h, agent, start_card, reg.get("events", "") if reg.get("agent") == agent else "")
    elif ev == "Stop":
        on_stop(
            h,
            agent,
            start_card,
            reg.get("events", "") if reg.get("agent") == agent else "",
        )


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, lambda *_: os._exit(0))
    signal.alarm(2)
    try:
        main()
    except BaseException:  # a hook must never fail the agent
        if os.environ.get("ORCH_HOOK_DEBUG"):
            import traceback

            traceback.print_exc()
    os._exit(0)
