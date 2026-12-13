#!/usr/bin/env python3
"""Claude Code Stop hook for the board's orch pane: hold one stop while work waits on orch.

It blocks only for something orch can act on, and a card stops orch once per situation (orch-watch/stop-nag.json). A worker
that merely went idle, or a card whose wait or dependency orch has already written since the last event, never blocks: those
stay in bp check. Each block goes to orch-watch/stop-log.jsonl for bp metrics. Style (bare codes) is noted for the next turn.

It never asks orch to start a waiter: the asyncRewake Stop hook (board-watch-rewake.py) arms one at every stop, and
bp status warns when that hook has not run lately.

Read-only and fail open. The second consecutive stop (stop_hook_active) always passes, so orch never gets stuck.
The settings snippet lives in hooks/README.md.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ORCH_WAITS = ("orch 處理", "orch／dev 處理", "等 orch 確認")
MAX_AGENTS = 6
ASKED_USER = re.compile(r"(等你|要你|需要你|請你)[^。\n]{0,6}(決定|放行|review|看|批准|核准|lgtm)", re.I)
ASKED_PR = re.compile(r"#\d+[^。\n]{0,24}(lgtm|review|放行)|(lgtm|review|放行)[^。\n]{0,24}#\d+", re.I)
CODE = re.compile(r"(?<![A-Za-z0-9/#])(?:K\d{2,4}|#\d{3,5}|H\d{2,3})(?!\d)")
ALREADY_DONE = re.compile(r"已(經)?\s*(合併|merge|lgtm|放行)", re.I)
BARE_CODE_NOTE = 3
SITUATION_REMEMBER = 6 * 3600  # the same situation must not stop orch again every other turn, even if it went away in between


def board_status(board_path):
    board_py = Path(__file__).resolve().parents[1] / "board.py"
    r = subprocess.run([sys.executable, str(board_py), "-b", str(board_path), "status"],
                       capture_output=True, text=True, timeout=6)
    return r.stdout if r.returncode == 0 else ""


def asked_cards(line, cards, pr_cards):
    """Cards this reply line asks the user to look at: by K number, or by PR number on its way to a lgtm or review."""
    named = re.findall(r"K\d+", line)
    if ASKED_PR.search(line) and not ALREADY_DONE.search(line):
        named += [pr_cards[n] for n in re.findall(r"#(\d+)", line) if n in pr_cards]
    return [k for k in named if k in cards]


def _epoch(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def quiet_cards(board):
    """Cards where stopping orch asks for nothing it can do: the event was only an idle worker, or orch already said what it waits for."""
    quiet = set()
    for t in board.get("tasks", []):
        ev = t.get("ev") or {}
        noted, happened = _epoch(t.get("note_at")), _epoch(ev.get("ts"))
        written = t.get("wait") and noted is not None and (happened is None or noted >= happened)
        if ev.get("kind") == "idle-unreported" or written or t.get("dep"):
            quiet.add(f"K{t.get('k')}")
    return quiet


def collect_work(status_text, last_message, quiet=()):
    """(key, category, text) for each card worth one stop. The key changes only when the card's situation does."""
    cards, running, pr_cards, items = {}, set(), {}, []
    orch, todo = [], []
    for line in status_text.splitlines():
        m = re.match(r"(K\d+) (\w+)\s", line)
        if not m:
            continue
        k, col = m.groups()
        cards[k] = col
        for n in re.findall(r"#(\d+)", line):
            pr_cards.setdefault(n, k)
        if "（在跑" in line:
            running.add(k)
        wait = next((p[2:] for p in line.split(" | ") if p.startswith("等:")), "")
        if k in quiet:
            continue
        if col != "done" and any(w in wait for w in ORCH_WAITS):
            orch.append((k, wait))
        if col == "todo" and not wait.startswith("等依賴"):
            todo.append((k, wait))
    working = len(set(re.findall(r"(\S+?)（在跑", status_text)))
    early, asked = [], []
    for line in re.split(r"[\n。；;]", last_message or ""):
        if ASKED_USER.search(line) or ASKED_PR.search(line):
            for k in asked_cards(line, cards, pr_cards):
                if k in running and k not in early:
                    early.append(k)
                elif cards.get(k) == "prog" and k not in running and k not in asked and k not in quiet:
                    asked.append(k)
    for k in early:
        items.append((f"early:{k}", "early", k))
    for k, wait in orch:
        items.append((f"orch:{k}:{wait}", "orch", f"{k}（{wait[:30]}）"))
    if working < MAX_AGENTS:
        for k, wait in todo:
            items.append((f"todo:{k}:{wait}", "todo", k))
    for k in asked:
        items.append((f"asked:{k}", "asked", k))
    return items, working


def stop_message(items, working):
    def named(category):
        return "、".join(text for _, c, text in items if c == category)

    rows = []
    if named("early"):
        rows.append("要 user 看或決定，但同一張卡還沒好：" + named("early") + "（整張卡好了才一次交，先不要問）")
    if named("orch"):
        rows.append("等 orch 處理：" + named("orch"))
    if named("todo"):
        rows.append(f"Todo 未派（在跑 {working} 個小弟，上限 {MAX_AGENTS}）：" + named("todo"))
    if named("asked"):
        rows.append("回覆說在等 user，卡還在進行中：" + named("asked")
                    + "（bp rev-check 看整張卡好了沒：好了 bp move Kn rev；沒好就留著，等好了一次交）")
    return "看板上有事要你動：" + "；".join(rows) + "。動完照常回報一行"


def pending_work(status_text, last_message, seen=None, quiet=()):
    """The stop message, or "". `seen` holds keys already shown: a card stops orch once per situation, not per turn."""
    items, working = collect_work(status_text, last_message, quiet)
    fresh = [item for item in items if seen is None or item[0] not in seen]
    if seen is not None:
        current, keys = time.time(), {key for key, _, _ in items}
        for key, at in list(seen.items()):
            if key not in keys and current - at > SITUATION_REMEMBER:
                del seen[key]
        seen.update({key: current for key in keys})
    return stop_message(fresh, working) if fresh else ""


def read_seen(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def work_message(board_path, last):
    """Failing to record what was shown only means one more reminder, never a stuck orch."""
    path = board_path.parent / "orch-watch" / "stop-nag.json"
    seen = read_seen(path)
    try:
        quiet = quiet_cards(json.loads(board_path.read_text()))
    except (OSError, ValueError):
        quiet = set()
    message = pending_work(board_status(board_path), last, seen, quiet)
    try:
        path.write_text(json.dumps(seen, ensure_ascii=False))
    except OSError:
        pass
    return message


def block(board_path, payload, message):
    """Stop orch and record it. Failing to record never changes the answer."""
    try:
        with (board_path.parent / "orch-watch" / "stop-log.jsonl").open("a") as f:
            f.write(json.dumps({"ts": time.time(), "message": message[:300], "transcript": payload.get("transcript_path")}, ensure_ascii=False) + "\n")
    except (OSError, TypeError):
        pass
    print(message, file=sys.stderr)
    return 2


def bare_codes(text):
    """Codes that never come with a name anywhere in this reply. A second mention of a named card is fine."""
    named, bare = set(), set()
    for m in CODE.finditer(text or ""):
        code = m.group(0)
        before, after = text[max(0, m.start() - 2):m.start()], text[m.end():m.end() + 3]
        if "」" in before or re.match(r"\s?[（(「：:]|\s?[\u4e00-\u9fff]{2}", after):
            named.add(code)
        else:
            bare.add(code)
    return sorted(bare - named)


def note_bare_codes(board_path, last):
    """Never blocks: the next turn gets one quiet line, and only when a reply left several codes unexplained."""
    codes = bare_codes(last)
    if len(codes) >= BARE_CODE_NOTE:
        try:
            (board_path.parent / "orch-watch" / "bare-codes.json").write_text(json.dumps(codes))
        except OSError:
            pass


def orch_board():
    """The board this session is orch of, or None. Shared with board-watch-rewake.py."""
    if "ORCH_AGENT" in os.environ or not os.environ.get("HERDR_PANE_ID"):
        return None
    # A `claude -p` started from the orch pane inherits HERDR_PANE_ID; its hooks run with entrypoint sdk-cli.
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli") != "cli":
        return None
    state_dir = Path(os.environ.get("ORCH_STATE_DIR") or "~/.cache/orchestrator").expanduser()
    board_path = os.environ.get("ORCH_BOARD")
    if not board_path:
        board_path = (state_dir / "board-path").read_text().splitlines()[0].strip()
    if not board_path:
        return None
    board_path = Path(board_path).expanduser()
    board = json.loads(board_path.read_text())
    if board["cfg"].get("orch_pane") != os.environ["HERDR_PANE_ID"]:
        return None
    return board_path


def main():
    try:
        if "ORCH_AGENT" in os.environ or not os.environ.get("HERDR_PANE_ID"):
            return 0
        if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli") != "cli":
            return 0
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or payload.get("stop_hook_active") is True:
            return 0
        if type(payload.get("stop_hook_active", False)) is not bool:
            return 0
        if payload.get("hook_event_name", "Stop") != "Stop":
            return 0
        board_path = orch_board()
        if board_path is None:
            return 0
        last = payload.get("last_assistant_message")
        last = last if isinstance(last, str) else ""
        note_bare_codes(board_path, last)
        work = work_message(board_path, last)
        return block(board_path, payload, work) if work else 0
    except Exception:
        return 0  # unknown identity or unreadable data: never trap the user


if __name__ == "__main__":
    sys.exit(main())
