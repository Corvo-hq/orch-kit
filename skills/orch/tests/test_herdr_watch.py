"""herdr event tap (herdr_watch.py) and its board.py wiring, against a fake herdr socket server.

No test talks to the real herdr server, board, watcher or event log. GUARD_SCRIPTS selects another scripts dir.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, os.environ.get("GUARD_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import board  # noqa: E402
import herdr_watch  # noqa: E402


def agent(pane, name, kind="claude", status="working"):
    return {"pane_id": pane, "name": name, "agent": kind, "agent_status": status}


class FakeHerdr:
    """Newline-JSON over a Unix socket, like herdr: agent.list, events.subscribe (kept open for pushes)."""

    def __init__(self, path, agents):
        self.path, self.agents = path, list(agents)
        self.subscribes, self.lists, self.subs = [], 0, []
        self.reject = None
        self.lock = threading.Lock()
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(16)
        self.alive = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self.alive:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        buf = b""
        try:
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    req = json.loads(line)
                    rid, method = req["id"], req["method"]
                    if method == "agent.list":
                        with self.lock:
                            self.lists += 1
                            body = {"type": "agent_list", "agents": [dict(a) for a in self.agents]}
                        conn.sendall((json.dumps({"id": rid, "result": body}) + "\n").encode())
                    elif method == "events.subscribe":
                        with self.lock:
                            self.subscribes.append(req["params"]["subscriptions"])
                        if self.reject:
                            conn.sendall((json.dumps({"id": rid, "error": {"code": self.reject, "message": "x"}}) + "\n").encode())
                            conn.close()
                            return
                        conn.sendall((json.dumps({"id": rid, "result": {"type": "subscription_started"}}) + "\n").encode())
                        with self.lock:
                            self.subs.append((rid, conn))
                        return  # the subscription connection stays open for push()
                    else:
                        conn.sendall((json.dumps({"id": rid, "error": {"code": "unknown_method", "message": method}}) + "\n").encode())
        except OSError:
            pass
        conn.close()

    def push(self, event, **data):
        with self.lock:
            subs = list(self.subs)
        for _, conn in subs:
            try:
                conn.sendall((json.dumps({"event": event, "data": data}) + "\n").encode())
            except OSError:
                pass

    def status(self, pane, st, kind=None):
        with self.lock:
            for a in self.agents:
                if a["pane_id"] == pane:
                    a["agent_status"] = st
                    kind = kind or a["agent"]
        self.push("pane.agent_status_changed", pane_id=pane, workspace_id="w", agent=kind, agent_status=st)

    def lose(self):
        with self.lock:
            subs, self.subs = self.subs, []
        for rid, conn in subs:
            with contextlib.suppress(OSError):
                conn.sendall((json.dumps({"id": rid, "error": {"code": "events_lost", "message": "behind"}}) + "\n").encode())
            conn.close()

    def close(self):
        self.alive = False
        self.lose()
        self.srv.close()


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.sock = str(self.base / "h.sock")
        for name, value in (("BLOCKED_AFTER", 0.3), ("IDLE_AFTER", 0.3), ("TICK", 0.05), ("REFRESH", 60.0),
                            ("SOON", 0.2), ("BACKOFF", (0.1, 0.2))):
            p = patch.object(herdr_watch, name, value)
            p.start()
            self.addCleanup(p.stop)

    def server(self, agents):
        fake = FakeHerdr(self.sock, agents)
        self.addCleanup(fake.close)
        return fake

    def tap(self, **kw):
        self.alerts = []
        lock = threading.Lock()

        def on_alerts(items):
            with lock:
                self.alerts.extend(items)
        t = herdr_watch.Tap(self.sock, on_alerts, health=str(self.base / "tap.json"), log=lambda text: None, **kw)
        t.start()
        self.addCleanup(t.stop)
        return t

    def kinds(self):
        return [(a["kind"], a["name"]) for a in self.alerts]


class RulesTests(unittest.TestCase):
    def test_blocked_alerts_once_per_episode(self):
        state = {}
        herdr_watch.observe(state, "p1", "dev", "claude", "working", 100)
        herdr_watch.observe(state, "p1", "dev", "claude", "blocked", 110)
        self.assertEqual(herdr_watch.due(state, 139), [])
        got = herdr_watch.due(state, 141)
        self.assertEqual([(a["kind"], a["secs"]) for a in got], [("blocked", 31)])
        self.assertEqual(herdr_watch.due(state, 300), [])
        herdr_watch.observe(state, "p1", "dev", "claude", "working", 301)
        herdr_watch.observe(state, "p1", "dev", "claude", "blocked", 302)
        self.assertEqual(len(herdr_watch.due(state, 400)), 1)

    def test_claude_codex_pi_idle_or_done_never_alert(self):
        for kind in ("claude", "codex", "pi"):
            state = {}
            herdr_watch.observe(state, "p", "a", kind, "working", 0)
            herdr_watch.observe(state, "p", "a", kind, "done", 10)
            self.assertEqual(herdr_watch.due(state, 1000), [], kind)

    def test_no_hook_agents_alert_after_work_only(self):
        for kind in ("cursor", "agy"):
            state = {}
            herdr_watch.observe(state, "p", "a", kind, "idle", 0)  # startup idle: nothing worked yet
            self.assertEqual(herdr_watch.due(state, 1000), [])
            herdr_watch.observe(state, "p", "a", kind, "working", 1000)
            herdr_watch.observe(state, "p", "a", kind, "idle", 1010)
            got = herdr_watch.due(state, 1041)
            self.assertEqual([(a["kind"], a["worked"]) for a in got], [("idle", 1000)])

    def test_short_idle_blip_keeps_when_work_began(self):
        state = {}
        herdr_watch.observe(state, "p", "a", "cursor", "working", 100)
        herdr_watch.observe(state, "p", "a", "cursor", "idle", 110)
        herdr_watch.observe(state, "p", "a", "cursor", "working", 115)
        herdr_watch.observe(state, "p", "a", "cursor", "blocked", 120)
        herdr_watch.observe(state, "p", "a", "cursor", "working", 125)
        self.assertEqual(state["p"]["worked"], 100)
        herdr_watch.observe(state, "p", "a", "cursor", "idle", 130)
        herdr_watch.observe(state, "p", "a", "cursor", "working", 200)  # a real pause: new work
        self.assertEqual(state["p"]["worked"], 200)

    def test_rename_starts_fresh(self):
        state = {}
        herdr_watch.observe(state, "p", "old", "cursor", "working", 0)
        herdr_watch.observe(state, "p", "new", "cursor", "idle", 5)
        self.assertIsNone(state["p"]["worked"])

    def test_reported_since_reads_terminal_reports_of_that_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "events.jsonl")
            rows = [{"ts": "2026-11-04T10:00:00+08:00", "agent": "a", "kind": "stage"},
                    {"ts": "2026-11-04T10:00:05+08:00", "agent": "b", "kind": "done"},
                    {"ts": "2026-11-04T10:00:09+08:00", "agent": "a", "kind": "done"}]
            Path(path).write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
            t0 = herdr_watch._epoch("2026-11-04T10:00:00+08:00")
            self.assertTrue(herdr_watch.reported_since(path, "a", t0))
            self.assertFalse(herdr_watch.reported_since(path, "a", t0 + 20))
            self.assertFalse(herdr_watch.reported_since(path, "c", t0))
            self.assertFalse(herdr_watch.reported_since(path + ".missing", "a", t0))

    def test_socket_path_resolution(self):
        self.assertEqual(herdr_watch.socket_path({"HERDR_SOCKET_PATH": "/x.sock", "HERDR_SESSION": "s"}), "/x.sock")
        self.assertTrue(herdr_watch.socket_path({"HERDR_SESSION": "s"}).endswith("/sessions/s/herdr.sock"))
        self.assertTrue(herdr_watch.socket_path({}).endswith("/.config/herdr/herdr.sock"))


class TapTests(Base):
    def test_subscribes_named_agent_panes_and_global_events(self):
        fake = self.server([agent("w1:p1", "dev-1"), agent("w2:p1", "orch"), agent("w3:p1", None),
                            agent("w4:p1", "orchpane")])
        self.tap(skip=lambda pane, name: name == "orch" or pane == "w4:p1")
        self.assertTrue(wait_for(lambda: fake.subscribes))
        subs = fake.subscribes[0]
        self.assertEqual({s["type"] for s in subs if "pane_id" not in s},
                         {"pane.agent_detected", "pane.exited", "pane.closed"})
        self.assertEqual([s["pane_id"] for s in subs if s["type"] == "pane.agent_status_changed"], ["w1:p1"])
        self.assertTrue(wait_for(lambda: herdr_watch.healthy(str(self.base / "tap.json"))))

    def test_blocked_past_threshold_alerts_and_short_block_does_not(self):
        fake = self.server([agent("w1:p1", "dev-1"), agent("w2:p1", "dev-2")])
        self.tap()
        self.assertTrue(wait_for(lambda: fake.subscribes))
        time.sleep(0.1)
        fake.status("w2:p1", "blocked")
        time.sleep(0.05)
        fake.status("w2:p1", "working")
        fake.status("w1:p1", "blocked")
        self.assertTrue(wait_for(lambda: self.alerts))
        time.sleep(0.5)
        self.assertEqual(self.kinds(), [("blocked", "dev-1")])

    def test_cursor_idle_alerts_but_claude_done_does_not(self):
        fake = self.server([agent("w1:p1", "cur", "cursor"), agent("w2:p1", "cl", "claude"),
                            agent("w3:p1", "ag", "agy")])
        self.tap()
        self.assertTrue(wait_for(lambda: fake.subscribes))
        time.sleep(0.1)
        fake.status("w1:p1", "idle")
        fake.status("w2:p1", "done")
        fake.status("w3:p1", "done")
        self.assertTrue(wait_for(lambda: len(self.alerts) >= 2))
        time.sleep(0.5)
        self.assertEqual(sorted(self.kinds()), [("idle", "ag"), ("idle", "cur")])

    def test_pane_end_and_cli_leaving_alert_at_once(self):
        fake = self.server([agent("w1:p1", "dev-1"), agent("w2:p1", "dev-2"), agent("w3:p1", "dev-3")])
        self.tap()
        self.assertTrue(wait_for(lambda: fake.subscribes))
        time.sleep(0.1)
        fake.push("pane_exited", pane_id="w1:p1", workspace_id="w1")
        fake.push("pane_agent_detected", pane_id="w2:p1", workspace_id="w2", agent=None, released=True)
        fake.push("pane_closed", pane_id="w9:p9", workspace_id="w9")  # not an agent we follow
        self.assertTrue(wait_for(lambda: len(self.alerts) >= 2))
        time.sleep(0.2)
        got = sorted((a["name"], a["why"]) for a in self.alerts)
        self.assertEqual(got, [("dev-1", "pane_exited"), ("dev-2", "agent_left")])

    def test_events_lost_resubscribes_and_reconciles_from_agent_list(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        self.tap()
        self.assertTrue(wait_for(lambda: fake.subscribes))
        lists = fake.lists
        with fake.lock:
            fake.agents[0]["agent_status"] = "blocked"  # changed while events were lost
        fake.lose()
        self.assertTrue(wait_for(lambda: len(fake.subscribes) >= 2))
        self.assertGreater(fake.lists, lists)
        self.assertTrue(wait_for(lambda: self.alerts))
        self.assertEqual(self.kinds(), [("blocked", "dev-1")])
        self.assertTrue(wait_for(lambda: json.loads((self.base / "tap.json").read_text()).get("lost") == 1))

    def test_server_gone_marks_health_down_and_reconnects(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        self.tap()
        health = str(self.base / "tap.json")
        self.assertTrue(wait_for(lambda: herdr_watch.healthy(health)))
        fake.close()
        self.assertTrue(wait_for(lambda: not herdr_watch.healthy(health)))
        h = json.loads(Path(health).read_text())
        self.assertIn("err", h)
        self.assertGreaterEqual(h["errors"], 1)
        os.remove(self.sock)
        fake2 = self.server([agent("w1:p1", "dev-1")])
        self.assertTrue(wait_for(lambda: fake2.subscribes and herdr_watch.healthy(health)))

    def test_no_socket_is_reported_not_raised(self):
        self.tap()
        health = str(self.base / "tap.json")
        self.assertTrue(wait_for(lambda: Path(health).exists()))
        h = json.loads(Path(health).read_text())
        self.assertFalse(h["ok"])
        self.assertFalse(herdr_watch.healthy(health))

    def test_rejected_subscription_retries(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        fake.reject = "pane_not_found"
        self.tap()
        self.assertTrue(wait_for(lambda: len(fake.subscribes) >= 2))
        fake.reject = None
        self.assertTrue(wait_for(lambda: herdr_watch.healthy(str(self.base / "tap.json"))))

    def test_new_named_agent_resubscribes(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        self.tap()
        self.assertTrue(wait_for(lambda: fake.subscribes))
        with fake.lock:
            fake.agents.append(agent("w5:p1", "dev-5"))
        fake.push("pane_agent_detected", pane_id="w5:p1", workspace_id="w5", agent="claude")
        self.assertTrue(wait_for(lambda: len(fake.subscribes) >= 2))
        panes = [s["pane_id"] for s in fake.subscribes[-1] if s["type"] == "pane.agent_status_changed"]
        self.assertEqual(panes, ["w1:p1", "w5:p1"])

    def test_agent_moved_to_another_pane_is_not_an_exit(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        with patch.object(herdr_watch, "REFRESH", 0.3):
            self.tap()
            self.assertTrue(wait_for(lambda: fake.subscribes))
            with fake.lock:
                fake.agents[0]["pane_id"] = "w7:p1"
            self.assertTrue(wait_for(lambda: len(fake.subscribes) >= 2))
            time.sleep(0.3)
        self.assertEqual(self.alerts, [])


class BoardTests(Base):
    def setUp(self):
        super().setUp()
        self.events = self.base / "events.jsonl"
        self.events.write_text("")
        self.path = str(self.base / "board.json")
        env = patch.dict(os.environ, {"ORCH_BOARD": self.path, "ORCH_EVENTS": str(self.events),
                                      "ORCH_STATE_DIR": str(self.base / "state"), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        self.d = board.normalize({"v": 4, "repo": "fixture", "tasks": [
            {"k": 1, "s": "prog", "t": "卡一", "a": "dev-1"},
            {"k": 2, "s": "prog", "t": "卡二", "a": "cur"},
            {"k": 3, "s": "done", "t": "做完", "a": "old"}],
            "cfg": {"events": str(self.events), "orch_pane": "orch-pane"},
            "_seen": {"ev_path": str(self.events), "ev_off": 0}})

    def test_wakes_only_for_live_cards_and_drop_reported_idle(self):
        alerts = [{"kind": "blocked", "pane": "w1:p1", "name": "dev-1", "agent": "claude", "secs": 42},
                  {"kind": "blocked", "pane": "w9:p1", "name": "old", "agent": "claude", "secs": 42},
                  {"kind": "blocked", "pane": "orch-pane", "name": "dev-1", "agent": "claude", "secs": 42},
                  {"kind": "exited", "pane": "w1:p1", "name": "dev-1", "agent": "claude", "why": "pane_exited"},
                  {"kind": "idle", "pane": "w2:p1", "name": "cur", "agent": "cursor", "secs": 31, "worked": time.time() - 60}]
        got = board.herdr_wakes(self.d, alerts)
        self.assertEqual([lvl for lvl, _ in got], ["now", "now", "now"])
        texts = [t for _, t in got]
        self.assertTrue(texts[0].startswith("blocked K1 卡一 | dev-1："), texts[0])
        self.assertIn("放行前問 user", texts[0])
        self.assertTrue(texts[1].startswith("pane-exited K1 卡一 | dev-1：pane 結束了"), texts[1])
        self.assertTrue(texts[2].startswith("idle-unreported K2 卡二 | cur：cursor 停下"), texts[2])
        self.d["tasks"][0]["s"] = "rev"  # in review: a closed pane is orch's cleanup, a dialog still matters
        got = board.herdr_wakes(self.d, alerts[:1] + alerts[3:4])
        self.assertEqual([t.split(" ", 1)[0] for _, t in got], ["blocked"])
        ts = board.datetime.now(board.TPE).isoformat(timespec="seconds")
        self.events.write_text(json.dumps({"ts": ts, "agent": "cur", "kind": "done", "card": "K2"}) + "\n")
        self.assertEqual(board.herdr_wakes(self.d, alerts[-1:]), [])

    def test_poll_fallback_applies_the_same_rules_on_tick_samples(self):
        clock = [1_800_000_000.0]
        live = lambda st: {"dev-1": {"st": st, "pane": "w1:p1", "kind": "claude"},
                           "cur": {"st": "working", "pane": "w2:p1", "kind": "cursor"}}
        with patch.object(board.time, "time", lambda: clock[0]):
            wake = []
            board.herdr_poll_wakes(self.d, live("working"), wake)
            clock[0] += 60
            board.herdr_poll_wakes(self.d, live("blocked"), wake)
            self.assertEqual(wake, [])
            clock[0] += 60
            board.herdr_poll_wakes(self.d, live("blocked"), wake)
            clock[0] += 60
            board.herdr_poll_wakes(self.d, live("blocked"), wake)
            self.assertEqual(len(wake), 1)
            self.assertTrue(wake[0][1].startswith("blocked K1 卡一 | dev-1："), wake)
            wake = []
            board.herdr_poll_wakes(self.d, {"dev-1": live("working")["dev-1"]}, wake)
            self.assertEqual(len(wake), 1)
            self.assertTrue(wake[0][1].startswith("pane-exited K2 卡二 | cur："), wake)

    def test_poll_state_dropped_while_tap_is_healthy(self):
        self.d["_seen"]["herdr_poll"] = {"w1:p1": {"name": "dev-1", "st": "blocked", "since": 1, "kind": "claude"}}
        live = {"dev-1": {"st": "blocked", "pane": "w1:p1", "kind": "claude", "stage": "", "sum": "", "cwd": "",
                          "pr": None, "q": "", "co": "", "top": "", "main": "", "misplaced": ""}}
        with patch.object(board, "events_file", return_value=""):
            board.sync(self.d, None, live, [], herdr_poll=False)
        self.assertNotIn("herdr_poll", self.d["_seen"])

    def test_tap_health_controls_the_fallback(self):
        Path(self.path).write_text(json.dumps(self.d))
        self.assertFalse(board.herdr_tap_ok(self.path))
        Path(board.wfile(self.path, "herdr-tap.json")).write_text(json.dumps({"ok": True, "beat": time.time()}))
        self.assertTrue(board.herdr_tap_ok(self.path))
        Path(board.wfile(self.path, "herdr-tap.json")).write_text(json.dumps({"ok": True, "beat": time.time() - 600,
                                                                              "errors": 2, "lost": 1}))
        self.assertFalse(board.herdr_tap_ok(self.path))
        text = board.herdr_tap_text(self.path, self.d)
        self.assertIn("改用每 60 秒輪詢 herdr；這次背景更新以來斷線 2 次、events_lost 1 次", text)
        self.d["cfg"]["herdr_tap"] = "off"
        self.assertIn("關閉（herdr_tap=off）", board.herdr_tap_text(self.path, self.d))

    def test_tap_follows_the_config_switch(self):
        calls = []

        class FakeTap:
            def stop(self):
                calls.append("stop")

        start = lambda b: calls.append("start") or FakeTap()
        with contextlib.redirect_stdout(io.StringIO()):
            tap = board.herdr_tap_step(self.path, self.d, start, None)
            tap = board.herdr_tap_step(self.path, self.d, start, tap)
            self.d["cfg"]["herdr_tap"] = "off"
            tap = board.herdr_tap_step(self.path, self.d, start, tap)
            tap = board.herdr_tap_step(self.path, self.d, start, tap)
        self.assertIsNone(tap)
        self.assertEqual(calls, ["start", "stop"])

    def test_daemon_starts_and_stops_its_tap(self):
        Path(self.path).write_text(json.dumps(self.d))
        calls = []

        class FakeTap:
            def stop(self):
                calls.append("stop")

        def fake_sh(*cmd, **kw):
            Path(board.wfile(self.path, "daemon.stop")).touch()
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(board, "sh", side_effect=fake_sh), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(board.watch_daemon(self.path, herdr_tap=lambda b: calls.append("start") or FakeTap()), 0)
        self.assertEqual(calls, ["start", "stop"])

    def test_live_tap_alerts_reach_the_wake_queue(self):
        Path(self.path).write_text(json.dumps(self.d))
        fake = self.server([agent("w1:p1", "dev-1"), agent("orch-pane", "orch")])
        with patch.object(herdr_watch, "socket_path", return_value=self.sock), \
                contextlib.redirect_stdout(io.StringIO()):
            tap = board.start_herdr_tap(self.path)
            self.addCleanup(tap.stop)
            self.assertTrue(wait_for(lambda: fake.subscribes))
            fake.status("w1:p1", "blocked")
            self.assertTrue(wait_for(lambda: board.read_wake(self.path)))
        texts = [w["t"] for w in board.read_wake(self.path)]
        self.assertEqual(len(texts), 1)
        self.assertTrue(texts[0].startswith("blocked K1 卡一 | dev-1："), texts)
        subs = fake.subscribes[0]
        self.assertNotIn("orch-pane", [s.get("pane_id") for s in subs])
        self.assertIn("herdr 推播：連線中", board.herdr_tap_text(self.path, board.load(self.path)))


class MonitorTests(Base):
    def test_monitor_prints_pushed_status_changes(self):
        fake = self.server([agent("w1:p1", "dev-1")])
        wt = self.base / "wt"
        (wt / ".orch").mkdir(parents=True)
        (wt / ".orch" / "status.md").write_text("stage: dev\n")
        out = io.StringIO()
        with patch.dict(os.environ, {"HERDR_SOCKET_PATH": self.sock, "ORCH_STATE_DIR": str(self.base / "st")}), \
                contextlib.redirect_stdout(out):
            th = threading.Thread(target=herdr_watch.monitor, args=([f"dev-1={wt}"],),
                                  kwargs={"every": 0.2, "rounds": 8}, daemon=True)
            th.start()
            self.assertTrue(wait_for(lambda: fake.subscribes))
            time.sleep(0.3)
            fake.status("w1:p1", "blocked")
            th.join(5)
        self.assertIn("dev-1 agent=blocked stage=dev", out.getvalue())


if __name__ == "__main__":
    unittest.main()
