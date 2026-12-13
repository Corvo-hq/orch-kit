"""Wake orch when work goes round in circles instead of stopping (board.py's STALL_AFTER only sees stops).

Three signals, each with one suggested action in the wake:
  loop      the agent's turn hook saw the same command fail with the same error 3 times in a row (orch-turn-hook.py
            writes a `loop` event; board.py's apply_event calls loop_wake).
  overtime  an agent still on an In Progress card, with no done/pr-open since its `started`, past twice the card's
            estimate (`est=90m|3h|2d`); no estimate: 108 minutes (baseline: 9 in 10 rounds reach done within 54 minutes).
  load      the 1-minute load average above 1.5 × CPUs for 5 minutes in a row; names the hungriest processes and the
            agent each belongs to (ORCH_AGENT in the process environment, which launch.sh exports in every pane).
The same thing wakes orch at most once per 30 minutes (overtime only once per started).
State lives in d["_seen"]: loop_wakes, started_at, load.
"""

import os
import re
import subprocess
import time

ONCE_S = 30 * 60
DEFAULT_EST_MIN = 54
LOAD_FACTOR = 1.5
LOAD_FOR_S = 5 * 60
UNIT_MIN = {"m": 1, "h": 60, "d": 1440}  # wall-clock, like the started→now time it is compared with


def minutes(value):
    """'90' / '90m' / '1.5h' / '2d' -> minutes; anything else -> None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([mhd]?)\s*", str(value or "").lower())
    return round(float(m.group(1)) * UNIT_MIN[m.group(2) or "m"]) if m else None


def once(d, key, clock):
    """True at most once per ONCE_S for the same key."""
    sent = d["_seen"].setdefault("loop_wakes", {})
    for k, at in list(sent.items()):
        if clock - at >= ONCE_S:
            sent.pop(k)
    if key in sent:
        return False
    sent[key] = clock
    return True


def loop_wake(d, t, agent, summary, label, wake, clock=None):
    clock = time.time() if clock is None else clock
    if once(d, f"loop:{t['k']}:{agent}", clock):
        wake.append(("now", f"loop {label} | {agent}：{summary} → 建議：herdr agent read {agent} 看它在繞什麼；"
                            f"給它換做法或拆小，問題在環境就請它 report.sh blocked，沒進展就停掉"))


# ---------- overtime ----------


def epoch(ts):
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(ts)).timestamp()
    except (TypeError, ValueError):
        return None


def remember(d, card_k, ev):
    """started opens a round for that agent on that card; its done/pr-open closes it."""
    n, kind = ev.get("agent"), ev.get("kind")
    if not n:
        return
    rounds = d["_seen"].setdefault("started_at", {}).setdefault(str(card_k), {})
    if kind == "started":
        rounds[n] = {"ts": ev.get("ts", "")}
    elif kind in ("done", "pr-open") and n in rounds:
        rounds.pop(n)
    if not rounds:
        d["_seen"]["started_at"].pop(str(card_k), None)


def overtime_wakes(d, live, wake, label, split_a, clock=None):
    clock = time.time() if clock is None else clock
    seen = d["_seen"].setdefault("started_at", {})
    cards = {str(t["k"]): t for t in d["tasks"]}
    for k, rounds in list(seen.items()):
        t = cards.get(k)
        if not t or t["s"] == "done":
            seen.pop(k)
            continue
        if t["s"] != "prog":
            continue
        est = minutes(t.get("est"))
        limit = 2 * (est or DEFAULT_EST_MIN)
        for n, r in rounds.items():
            start = epoch(r.get("ts"))
            if r.get("sent") or start is None or n not in split_a(t) or n not in (live or {}):
                continue
            took = (clock - start) / 60
            if took <= limit:
                continue
            r["sent"] = True
            basis = f"估時 {est} 分鐘的兩倍" if est else f"{limit} 分鐘（沒估時）"
            wake.append(("now", f"overtime {label(t)} | {n}：從開始已 {int(took)} 分鐘，超過{basis} → 建議：先讀它的畫面，"
                                f"在繞圈就換做法，太大就拆工，等人就幫它解掉；需要更久就 bp set K{k} est=…"))


# ---------- load ----------


def load_now():
    return os.getloadavg()[0], os.cpu_count() or 1


def agent_of(pid):
    try:
        if os.path.exists(f"/proc/{pid}/environ"):
            with open(f"/proc/{pid}/environ", "rb") as f:
                env = f.read().decode(errors="replace").replace("\0", " ")
        else:
            env = subprocess.run(["ps", "-E", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                                 timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.search(r"(?:^|\s)ORCH_AGENT=([\w.-]+)", env)
    return m.group(1) if m else ""


def top_processes(n=3):
    try:
        out = subprocess.run(["ps", "-Ao", "pid=,pcpu=,comm="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            try:
                rows.append({"pid": int(parts[0]), "cpu": float(parts[1]), "name": os.path.basename(parts[2])})
            except ValueError:
                continue
    rows.sort(key=lambda r: -r["cpu"])
    return [{**r, "agent": agent_of(r["pid"])} for r in rows[:n]]


def load_wakes(d, wake, clock=None):
    clock = time.time() if clock is None else clock
    state = d["_seen"].setdefault("load", {})
    try:
        load, cpus = load_now()
    except OSError:
        return
    limit = cpus * LOAD_FACTOR
    if load <= limit:
        state.pop("since", None)
        return
    since = state.setdefault("since", clock)
    if clock - since < LOAD_FOR_S or not once(d, "load", clock):
        return
    procs = "、".join(f"{p['name']}（{p['cpu']:.0f}%，{p['agent'] or '不是小弟的'}）" for p in top_processes())
    wake.append(("now", f"load 機器負載 {load:.1f}，超過 {cpus} 核 ×1.5 已 {int((clock - since) // 60)} 分鐘；"
                        f"最吃 CPU：{procs or '查不到'} → 建議：叫最吃的小弟先停重測試（用 with-test-lock.sh），"
                        f"或暫停派新工"))
