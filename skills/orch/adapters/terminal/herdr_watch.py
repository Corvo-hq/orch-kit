#!/usr/bin/env python3
"""herdr's event stream as wake hints for orch. Never the source of truth: events.jsonl and `herdr agent list` are.

The background updater (board.py watch_daemon) runs one Tap thread:
  - subscribes pane.agent_status_changed for every named agent pane (not orch's), plus pane.agent_detected,
    pane.exited and pane.closed (herdr requires a pane id for status changes; global pane.updated misses them);
  - after every (re)subscribe re-reads agent.list and reconciles: herdr events are not durable, events_lost and a
    dropped connection reconnect with backoff; a new named agent (seen on the 60 s agent.list refresh) resubscribes;
  - hands alerts to board.py, which keeps only agents with a live card and queues the wake:
      blocked  status blocked for BLOCKED_AFTER s (an approval or question dialog)
      exited   a named agent's pane exited or closed, or its CLI left the pane
      idle     a cursor/agy agent idle or done for IDLE_AFTER s after working (they have no turn hook); board.py drops
               it when the agent reported done/blocked/question/pr-open since it started working.
    Claude/codex idle or done never alerts: their turn hook reports, and a Claude turn that ends with background
    tasks shows done although it will wake again (the hook's waiting-bg).
  - writes <board dir>/orch-watch/herdr-tap.json {ok, beat, ...}. While it is not ok (herdr down, `bp config
    herdr_tap=off`), tick applies the same rules to its 60 s `agent list` instead (board.py herdr_poll_wakes).

CLI (watch.sh):  herdr_watch.py monitor name=worktree-dir [...]   print a line when an agent's herdr status, its
                 .orch/status.md stage or .orch/questions.md changes (status pushed by herdr, files checked every 20 s).
"""

import hashlib
import json
import os
import select
import socket
import sys
import threading
import time
import traceback
from datetime import datetime

BLOCKED_AFTER = 30.0
IDLE_AFTER = 30.0
NO_HOOK_KINDS = ("cursor", "agy")
REPORTED = ("done", "blocked", "question", "pr-open")
REFRESH = 60.0  # seconds between agent.list reads that find newly named agents
SOON = 15.0  # after pane.agent_detected: launch.sh names the agent once its CLI is ready
HEALTH_EVERY = 15.0
TICK = 1.0  # select timeout: how often thresholds are checked
HEALTHY_FOR = 90.0  # a health beat older than this counts as down
BACKOFF = (1, 2, 5, 10, 30, 60)
GLOBAL_SUBS = ("pane.agent_detected", "pane.exited", "pane.closed")
TAIL_BYTES = 512 * 1024


class HerdrError(Exception):
    def __init__(self, code, message=""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


def socket_path(env=None):
    env = os.environ if env is None else env
    if env.get("HERDR_SOCKET_PATH"):
        return env["HERDR_SOCKET_PATH"]
    base = os.path.expanduser("~/.config/herdr")
    if env.get("HERDR_SESSION"):
        return os.path.join(base, "sessions", env["HERDR_SESSION"], "herdr.sock")
    return os.path.join(base, "herdr.sock")


def _send(conn, method, params):
    rid = f"orch-{method}-{time.time_ns()}"
    conn.sendall((json.dumps({"id": rid, "method": method, "params": params}) + "\n").encode())


def _first_line(conn):
    buf = b""
    while b"\n" not in buf:
        chunk = conn.recv(65536)
        if not chunk:
            raise HerdrError("closed", "herdr closed the connection")
        buf += chunk
    line, rest = buf.split(b"\n", 1)
    return json.loads(line), rest


def _result(msg):
    if "error" in msg:
        err = msg.get("error") or {}
        raise HerdrError(err.get("code") or "error", err.get("message") or "")
    return msg.get("result") or {}


def request(path, method, params=None, timeout=5.0):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        _send(conn, method, params or {})
        msg, _ = _first_line(conn)
    return _result(msg)


def observe(state, pane, name, kind, st, ts):
    """Record one status sample for a pane. A new status starts a new episode (since, no sent flag).
    worked = when the current stretch of work began; a short idle blip or an answered dialog keeps it."""
    s = state.get(pane)
    if s and s.get("name") != name:
        s = None
    if s and s.get("st") == st:
        if kind:
            s["kind"] = kind
        return s
    worked = s.get("worked") if s else None
    if st == "working":
        resumed = s and worked and (
            s["st"] in ("blocked", "unknown") or (s["st"] in ("idle", "done") and ts - s["since"] < IDLE_AFTER)
        )
        if not resumed:
            worked = ts
    new = {"name": name, "kind": kind or (s or {}).get("kind", ""), "st": st, "since": ts, "worked": worked}
    state[pane] = new
    return new


def due(state, clock):
    """Episodes that crossed a threshold and were not handled yet; marks them handled (one alert per episode)."""
    out = []
    for pane, s in state.items():
        if s.get("sent"):
            continue
        age = clock - s["since"]
        if s["st"] == "blocked" and age >= BLOCKED_AFTER:
            kind = "blocked"
        elif s["st"] in ("idle", "done") and s.get("kind") in NO_HOOK_KINDS and s.get("worked") and age >= IDLE_AFTER:
            kind = "idle"
        else:
            continue
        s["sent"] = True
        out.append({"kind": kind, "pane": pane, "name": s["name"], "agent": s.get("kind", ""),
                    "secs": int(age), "worked": s.get("worked")})
    return out


def gone(pane, s, why):
    return {"kind": "exited", "pane": pane, "name": s["name"], "agent": s.get("kind", ""), "why": why}


def _epoch(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return None


def reported_since(path, agent, since):
    """True when events.jsonl has a done/blocked/question/pr-open from this agent at or after `since` (epoch s)."""
    if not since:
        return False
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return False
    for raw in data.split(b"\n"):
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("agent") != agent or e.get("kind") not in REPORTED:
            continue
        t = _epoch(e.get("ts"))
        if t is not None and t >= since - 2:  # event times have second resolution
            return True
    return False


class Lost(Exception):
    """herdr dropped events (events_lost): resubscribe and reconcile at once."""


class Tap:
    """One subscription connection, reopened whenever it fails or the set of named agent panes changes."""

    def __init__(self, sock, on_alerts, health=None, skip=None, names=None, on_change=None, log=None):
        self.sock, self.on_alerts, self.health = sock, on_alerts, health
        self.skip = skip or (lambda pane, name: False)
        self.names = set(names) if names else None
        self.on_change = on_change
        self.log = log or (lambda text: print(f"[herdr-tap] {text}", file=sys.stderr, flush=True))
        self.state = {}
        self.subscribed = set()
        self._stop = threading.Event()
        self._thread = None
        self._beat_at = 0.0
        self._connected_at = None
        self._soon = None
        self.lost = self.errors = 0  # since start: the stop condition (`bp config herdr_tap=off`) reads these

    def start(self):
        self._thread = threading.Thread(target=self.run, name="herdr-tap", daemon=True)
        self._thread.start()
        return self

    def stop(self, wait=3.0):
        self._stop.set()
        if self._thread:
            self._thread.join(wait)

    def run(self):
        fails = 0
        while not self._stop.is_set():
            try:
                self._session()
                fails = 0
            except Lost:
                self.lost += 1
                self.log("events_lost: resubscribing")
                fails = 0
            except (OSError, ValueError, HerdrError) as e:
                fails += 1
                self.errors += 1
                self._write_health(False, f"{type(e).__name__}: {e}")
            except Exception:  # a bug here must not kill the daemon's other work
                fails += 1
                self.errors += 1
                self.log(traceback.format_exc())
                self._write_health(False, "tap error")
            self._connected_at = None
            self._stop.wait(BACKOFF[min(fails, len(BACKOFF)) - 1] if fails else 0.2)
        self._write_health(False, "stopped")

    def _named(self):
        out = {}
        for a in request(self.sock, "agent.list").get("agents") or []:
            name, pane = a.get("name"), a.get("pane_id")
            if not name or not pane or self.skip(pane, name) or (self.names is not None and name not in self.names):
                continue
            out[pane] = a
        return out

    def _session(self):
        named = self._named()
        subs = [{"type": t} for t in GLOBAL_SUBS]
        subs += [{"type": "pane.agent_status_changed", "pane_id": p} for p in sorted(named)]
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(5.0)
            conn.connect(self.sock)
            _send(conn, "events.subscribe", {"subscriptions": subs})
            ack, buf = _first_line(conn)
            _result(ack)
            self.subscribed = set(named)
            fresh = self._named()  # herdr: subscribe first, then read the authoritative state
            self._reconcile(fresh)
            if set(fresh) != self.subscribed:
                return  # an agent came or went in between: subscribe again with the current panes
            self._connected_at = time.time()
            self._write_health(True)
            next_refresh = time.time() + REFRESH
            while not self._stop.is_set():
                ready, _, _ = select.select([conn], [], [], TICK)
                if ready:
                    chunk = conn.recv(65536)
                    if not chunk:
                        raise HerdrError("closed", "herdr closed the subscription")
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        if line.strip():
                            self._handle(json.loads(line))
                self._emit(due(self.state, time.time()))
                now = time.time()
                if now >= next_refresh or (self._soon and now >= self._soon):
                    self._soon = None
                    fresh = self._named()
                    self._reconcile(fresh)
                    if set(fresh) != self.subscribed:
                        return
                    next_refresh = now + REFRESH
                if now - self._beat_at >= HEALTH_EVERY:
                    self._write_health(True)

    def _reconcile(self, named):
        now, alerts = time.time(), []
        names_now = {a.get("name") for a in named.values()}
        for pane in [p for p in self.state if p not in named]:
            s = self.state.pop(pane)
            if s["name"] not in names_now:  # the same name on another pane is a move, not an exit
                alerts.append(gone(pane, s, "missing"))
        for pane, a in named.items():
            self._observe(pane, a.get("name"), a.get("agent") or "", a.get("agent_status") or "unknown", now)
        self._emit(alerts)

    def _observe(self, pane, name, kind, st, ts):
        old = (self.state.get(pane) or {}).get("st")
        s = observe(self.state, pane, name, kind, st, ts)
        if self.on_change and old != st:
            self.on_change(name, st)
        return s

    def _handle(self, msg):
        if "error" in msg:
            code = (msg.get("error") or {}).get("code") or "error"
            if code == "events_lost":
                raise Lost()
            raise HerdrError(code, (msg.get("error") or {}).get("message") or "")
        ev = str(msg.get("event") or "").replace(".", "_")
        data = msg.get("data") or {}
        pane, now = data.get("pane_id"), time.time()
        if ev == "pane_agent_status_changed":
            s = self.state.get(pane)
            if s and data.get("agent_status"):
                self._observe(pane, s["name"], data.get("agent") or s.get("kind", ""), data["agent_status"], now)
        elif ev in ("pane_exited", "pane_closed") or (ev == "pane_agent_detected" and not data.get("agent")):
            s = self.state.pop(pane, None)
            if s:
                self._emit([gone(pane, s, ev if ev != "pane_agent_detected" else "agent_left")])
                if self.on_change:
                    self.on_change(s["name"], "gone")
            self._soon = now + 2
        elif ev == "pane_agent_detected":
            self._soon = now + SOON

    def _emit(self, alerts):
        if not alerts:
            return
        try:
            self.on_alerts(alerts)
        except Exception:
            self.log("on_alerts failed\n" + traceback.format_exc())

    def _write_health(self, ok, err=""):
        self._beat_at = time.time()
        if not self.health:
            return
        data = {"ok": ok, "beat": self._beat_at, "panes": len(self.subscribed) if ok else 0,
                "lost": self.lost, "errors": self.errors}
        if ok and self._connected_at:
            data["since"] = self._connected_at
        if err:
            data["err"] = err[:200]
        tmp = f"{self.health}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.health)
        except OSError:
            pass


def healthy(path, clock=None):
    try:
        with open(path) as f:
            h = json.load(f)
    except (OSError, ValueError):
        return False
    return bool(h.get("ok")) and (clock or time.time()) - float(h.get("beat") or 0) < HEALTHY_FOR


def _md5(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    return hashlib.md5(data).hexdigest() if data else ""


def _stage(path):
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("stage:"):
                    return line[6:].strip()
    except OSError:
        pass
    return ""


def monitor(pairs, every=20.0, rounds=None):
    dirs = dict(p.split("=", 1) for p in pairs)
    status, prev, lock = {n: "gone" for n in dirs}, {}, threading.Lock()

    def report(n):
        orch = os.path.join(dirs[n], ".orch")
        stage, q = _stage(os.path.join(orch, "status.md")), _md5(os.path.join(orch, "questions.md"))
        key = (status[n], stage, q)
        with lock:
            if n in prev and prev[n] != key:
                print(f"{n} agent={status[n]} stage={stage or '?'}{' questions-changed' if q else ''}", flush=True)
            prev[n] = key

    def changed(n, st):
        if n in status:
            status[n] = st
            report(n)

    tap = Tap(socket_path(), lambda alerts: None, names=dirs, on_change=changed, log=lambda text: None)
    health = os.path.join(os.environ.get("ORCH_STATE_DIR") or os.path.expanduser("~/.cache/orchestrator"),
                          f"herdr-monitor-{os.getpid()}.json")
    os.makedirs(os.path.dirname(health), exist_ok=True)
    tap.health = health
    tap.start()
    try:
        n = 0
        while rounds is None or n < rounds:
            n += 1
            if not healthy(health):  # herdr's push is down: poll agent list like the old watch.sh
                try:
                    listed = {a.get("name"): a.get("agent_status") for a in request(socket_path(), "agent.list").get("agents") or []}
                except (OSError, ValueError, HerdrError):
                    listed = {}
                for name in dirs:
                    status[name] = listed.get(name) or "gone"
            for name in dirs:
                report(name)
            time.sleep(every)
    finally:
        tap.stop()
        try:
            os.remove(health)
        except OSError:
            pass


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "monitor":
        try:
            monitor(sys.argv[2:])
        except KeyboardInterrupt:
            pass
        sys.exit(0)
    print(__doc__.split("CLI (watch.sh):", 1)[1].strip(), file=sys.stderr)
    sys.exit(2)
