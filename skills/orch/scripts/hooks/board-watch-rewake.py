#!/usr/bin/env python3
"""Claude Code Stop hook (asyncRewake) for the board's orch pane: run the board waiter in the background.

usage: board-watch-rewake.py [--max <seconds>]     (Stop payload on stdin, ignored apart from the event name)

Each Stop arms one waiter (`board.py watch-wait --until-event`). When it hands over a batch the items go to stderr
and the hook exits 2, which wakes Claude even when the session is idle. At --max with nothing to hand over it exits
0 quietly; the next Stop arms it again. --max must stay below the hook's `timeout`.
Only one waiter per board: if this hook's lock or the waiter's waiter.lock is held, it exits 0 at once.
The waiter also starts the background updater (bp tick every 10/60 s) when it is not running (board.py ensure_daemon),
so this hook is all orch needs; nobody starts a waiter by hand.
Items are numbered and the cursor moves only when a batch is printed; the batch is spooled to orch-watch/rewake.out
first, so a hook killed after the cursor moved hands the batch over on the next Stop instead of losing it.
Not orch, unreadable data or any error: exit 0.
"""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
BOARD_PY = HERE.parent / "board.py"
DEFAULT_MAX = 3300
BATCH = re.compile(r"^\[\d\d:\d\d\] \d+ 件要你判斷", re.M)


def load_guard():
    spec = importlib.util.spec_from_file_location("board_watch_stop_guard", HERE / "board-watch-stop-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_json(path):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    tmp = Path(f"{path}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)


def cursor(watch):
    n = read_json(watch / "cursor").get("n", 0)
    return n if type(n) is int else 0


def lock_held(path):
    try:
        with open(path, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def batch_text(spool):
    try:
        text = spool.read_text()
    except OSError:
        return ""
    m = BATCH.search(text)
    return text[m.start():].strip() if m else ""


def hand_over(watch, meta, text):
    print(text, file=sys.stderr)
    sys.stderr.flush()
    meta["shown"] = True
    write_json(watch / "rewake.json", meta)
    return 2


def parse_max(argv):
    max_s = float(os.environ.get("ORCH_REWAKE_MAX", DEFAULT_MAX))
    if "--max" in argv:
        max_s = float(argv[argv.index("--max") + 1])
    return max_s


def run(argv):
    payload = json.loads(sys.stdin.read() or "{}")
    if isinstance(payload, dict) and payload.get("hook_event_name", "Stop") != "Stop":
        return 0
    board = load_guard().orch_board()
    if board is None:
        return 0
    max_s = parse_max(argv)
    watch = board.parent / "orch-watch"
    watch.mkdir(exist_ok=True)
    lock = open(watch / "rewake.lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # another rewake waiter is armed for this board
    meta_path, spool = watch / "rewake.json", watch / "rewake.out"
    meta = read_json(meta_path)
    c0 = meta.get("cursor0")
    if type(c0) is int and not meta.get("shown") and cursor(watch) > c0:
        text = batch_text(spool)
        if text:  # the last run moved the cursor but was killed before showing its batch
            return hand_over(watch, meta, text)
    if lock_held(watch / "waiter.lock"):
        return 0  # another watch-wait holds the waiter; it hands the batch over
    c0 = cursor(watch)
    meta = {"pid": os.getpid(), "start": time.time(), "max": max_s, "cursor0": c0, "shown": False}
    write_json(meta_path, meta)
    with open(spool, "w") as out:
        child = subprocess.Popen(
            [sys.executable, str(BOARD_PY), "-b", str(board), "watch-wait", "--until-event", "--max", str(max_s)],
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
        )
        meta["child"] = child.pid
        write_json(meta_path, meta)
        try:
            code = child.wait()
        except BaseException:
            child.terminate()
            raise
    meta.update(exit_at=time.time(), exit_code=code)
    text = batch_text(spool)
    if cursor(watch) > c0 and text:
        return hand_over(watch, meta, text)
    meta["shown"] = True
    write_json(meta_path, meta)
    return 0


def main():
    import signal

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # Claude Code's timeout: let the child see it too
    try:
        return run(sys.argv[1:])
    except SystemExit:
        raise
    except Exception:
        return 0  # never trap the user


if __name__ == "__main__":
    sys.exit(main())
