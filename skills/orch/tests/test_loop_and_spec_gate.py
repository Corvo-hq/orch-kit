"""Wake orch when an agent goes round in circles, and gate large dev cards behind a user-approved spec.

Throwaway boards, fake clocks, fake ps/herdr only. Nothing touches the real board, watcher or event log.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from python_runtime_env import child_env
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402
from test_worker_events_routing import Sandbox  # noqa: E402

spec = importlib.util.spec_from_file_location("orch_turn_hook_loop", SCRIPTS / "hooks/orch-turn-hook.py")
turn_hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(turn_hook)

SPEC_OK = """# K9 規格
## 目標
讓 user 少等。
## 驗收條件
- 打開頁面三秒內看到資料。
## 哪些行為不能變
- 舊連結照樣能開。
## 不做什麼
- 不改後端。
"""


ORCH_PANE = "w1:p1"  # cfg.orch_pane: board.py treats only this pane, with no ORCH_AGENT at all, as orch
AGENT_PANE = "w1:p7"


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("ORCH_AGENT", "ORCH_CARD", "ORCH_EVENTS", "ORCH_BOARD", "HERDR_PANE_ID", "HERDR_SOCKET_PATH")}
    env.update(PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


class HookLoop(unittest.TestCase):
    """Same agent, same command, same error three times in a row -> one `loop` event."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="loop-hook-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.events = self.base / "events.jsonl"
        self.env = clean_env(ORCH_AGENT="dev-x", ORCH_CARD="K9", ORCH_EVENTS=str(self.events),
                             ORCH_STATE_DIR=str(self.base / "state"), ORCH_BOARD=str(self.base / "none.json"))

    def fail(self, cmd="pnpm test", err="Exit code 1\nError: Cannot find module 'express' (took 4187 ms)"):
        h = {"hook_event_name": "PostToolUseFailure", "session_id": "s1", "cwd": str(self.base), "tool_name": "Bash",
             "tool_input": {"command": cmd}, "error": err}
        subprocess.run([sys.executable, str(SCRIPTS / "hooks/orch-turn-hook.py")], input=json.dumps(h),
                       capture_output=True, text=True, env=self.env, timeout=10)

    def loops(self):
        if not self.events.exists():
            return []
        return [json.loads(x) for x in self.events.read_text().splitlines() if '"loop"' in x]

    def test_third_identical_failure_writes_one_loop_event(self):
        self.fail()
        self.fail(err="Exit code 1\nError: Cannot find module 'express' (took 5012 ms)")  # numbers vary, same error
        self.assertEqual(self.loops(), [])
        self.fail()
        evs = self.loops()
        self.assertEqual(len(evs), 1)
        self.assertEqual((evs[0]["agent"], evs[0]["card"], evs[0]["kind"]), ("dev-x", "K9", "loop"))
        self.assertIn("pnpm test", evs[0]["summary"])
        self.assertIn("3 次", evs[0]["summary"])

    def test_a_different_error_or_command_restarts_the_count(self):
        self.fail()
        self.fail()
        self.fail(err="Exit code 1\nTypeError: x is undefined")
        self.fail(cmd="pnpm lint")
        self.fail()
        self.assertEqual(self.loops(), [])

    def test_failures_spread_over_more_than_thirty_minutes_do_not_count(self):
        state, hit = {}, False
        for at in (0, 1000, 2000):
            state, hit = turn_hook.loop_step(state, "sig", at)
        self.assertFalse(hit)
        state, hit = {}, False
        for at in (0, 600, 1200):
            state, hit = turn_hook.loop_step(state, "sig", at)
        self.assertTrue(hit)

    def test_hook_lines_are_not_the_agent_reporting(self):
        # A turn whose only line is the hook's loop event still ends as idle-unreported.
        self.assertIn("loop", turn_hook.HOOK_KINDS)

    def test_settings_wire_the_failure_hook_for_bash(self):
        r = subprocess.run([str(SCRIPTS / "hooks/settings-for.sh"), "dev-x", "K9", str(self.events)],
                           capture_output=True, text=True, env=self.env, timeout=10)
        settings = json.loads(Path(r.stdout.strip()).read_text())
        hook = settings["hooks"]["PostToolUseFailure"][0]
        self.assertEqual(hook["matcher"], "Bash")
        self.assertIn("orch-turn-hook.py", hook["hooks"][0]["command"])


class WatchBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="loop-watch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.events = self.base / "events.jsonl"
        env = patch.dict(os.environ, {
            "ORCH_BOARD": str(self.base / "board.json"), "ORCH_EVENTS": str(self.events),
            "ORCH_STATE_DIR": str(self.base / "state"), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        self.clock = 1_800_000_000.0
        self.card = {"k": 9, "s": "prog", "t": "打轉測試", "a": "dev-x"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [self.card],
                                     "cfg": {"events": str(self.events), "orch_pane": "orch-pane"},
                                     "_seen": {"ev_path": str(self.events), "ev_off": 0}})
        self.live = {"dev-x": {"st": "working", "stage": "dev", "sum": "處理中", "cwd": str(self.base),
                               "pane": "p1", "q": ""}}
        quiet = patch.object(board, "sh", side_effect=lambda *a, **kw: subprocess.CompletedProcess([], 1, "", ""))
        quiet.start()
        self.addCleanup(quiet.stop)
        calm = patch.object(board.stuck_watch, "load_now", return_value=(1.0, 14))
        self.load = calm.start()
        self.addCleanup(calm.stop)

    def report(self, kind, summary="有回報", agent="dev-x", ts=None):
        ev = orch_events.make(kind, summary, agent=agent, card="K9", src="hook" if kind == "loop" else "agent")
        if ts is not None:
            ev["ts"] = ts
        orch_events.append(str(self.events), ev)

    def sync(self, advance=0, prefix=None):
        self.clock += advance
        wakes = []
        with patch.object(board.time, "time", return_value=self.clock):
            board.sync(self.data, None, self.live, wakes, machine=True)
        return [w for w in wakes if prefix is None or w[1].startswith(prefix)]


class LoopWake(WatchBase):
    def test_loop_event_wakes_with_advice_once_per_thirty_minutes(self):
        self.report("started")
        self.sync()
        before = dict(self.card.get("ev") or {})
        self.report("loop", "同一指令同一錯誤連續 3 次：pnpm test")
        wakes = self.sync(prefix="loop ")
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][0], "now")
        self.assertIn("dev-x", wakes[0][1])
        self.assertIn("建議", wakes[0][1])
        self.assertEqual(self.card.get("ev"), before)  # the hook's line is not the agent's own report
        self.report("loop", "同一指令同一錯誤連續 3 次：pnpm test")
        self.assertEqual(self.sync(600, prefix="loop "), [])
        self.report("loop", "同一指令同一錯誤連續 3 次：pnpm test")
        self.assertEqual(len(self.sync(1300, prefix="loop ")), 1)


class OvertimeWake(WatchBase):
    def started(self, minutes_ago):
        self.report("started", ts=orch_events.datetime.fromtimestamp(self.clock - minutes_ago * 60,
                                                                      orch_events.TPE).isoformat(timespec="seconds"))

    def test_no_estimate_uses_108_minutes(self):
        self.started(107)
        self.assertEqual(self.sync(prefix="overtime "), [])
        wakes = self.sync(120, prefix="overtime ")
        self.assertEqual(len(wakes), 1)
        self.assertIn("108", wakes[0][1])
        self.assertIn("建議", wakes[0][1])
        self.assertEqual(self.sync(3600, prefix="overtime "), [])

    def test_twice_the_card_estimate(self):
        self.card["est"] = "30m"
        self.started(59)
        self.assertEqual(self.sync(prefix="overtime "), [])
        self.assertEqual(len(self.sync(120, prefix="overtime ")), 1)

    def test_an_agent_that_reported_done_is_not_overtime(self):
        self.started(200)
        self.report("done")
        self.assertEqual(self.sync(prefix="overtime "), [])

    def test_estimate_parsing(self):
        self.assertEqual(board.stuck_watch.minutes("90"), 90)
        self.assertEqual(board.stuck_watch.minutes("1.5h"), 90)
        self.assertEqual(board.stuck_watch.minutes("2d"), 2880)
        self.assertIsNone(board.stuck_watch.minutes("soon"))


class LoadWake(WatchBase):
    def test_load_over_one_and_a_half_cpus_for_five_minutes_names_the_top_process_and_agent(self):
        self.load.return_value = (22.0, 14)
        top = patch.object(board.stuck_watch, "top_processes",
                           return_value=[{"pid": 42, "cpu": 380.0, "name": "node", "agent": "dev-x"}])
        top.start()
        self.addCleanup(top.stop)
        self.assertEqual(self.sync(prefix="load "), [])
        self.assertEqual(self.sync(299, prefix="load "), [])
        wakes = self.sync(1, prefix="load ")
        self.assertEqual(len(wakes), 1)
        self.assertIn("node", wakes[0][1])
        self.assertIn("dev-x", wakes[0][1])
        self.assertIn("建議", wakes[0][1])
        self.assertEqual(self.sync(600, prefix="load "), [])
        self.assertEqual(len(self.sync(1200, prefix="load ")), 1)

    def test_a_test_board_never_reads_the_machine_load(self):
        self.load.return_value = (99.0, 1)
        wakes = []
        for step in (0, 400):
            with patch.object(board.time, "time", return_value=self.clock + step):
                board.sync(self.data, None, self.live, wakes)
        self.assertEqual([w for w in wakes if w[1].startswith("load ")], [])
        self.assertFalse(board.is_primary_board(os.environ["ORCH_BOARD"]))

    def test_a_dip_below_the_threshold_restarts_the_five_minutes(self):
        self.load.return_value = (22.0, 14)
        self.sync()
        self.sync(200)
        self.load.return_value = (10.0, 14)
        self.sync(50)
        self.load.return_value = (22.0, 14)
        self.assertEqual(self.sync(60, prefix="load "), [])
        self.assertEqual(self.sync(240, prefix="load "), [])


class SpecGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="loop-spec-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "board.json"
        self.path.write_text(json.dumps({"repo": "o/r", "tasks": [], "asks": [], "rules": [], "usage": [], "log": [],
                                         "cfg": {"repo_dir": str(self.base), "orch_pane": ORCH_PANE},
                                         "_seen": {"tpl": "x"}}))
        self.spec = self.base / "K1-spec.md"
        self.spec.write_text(SPEC_OK)

    def bp(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.path), "--out",
                               str(self.base / "o.html"), *args],
                              capture_output=True, text=True,
                              env=clean_env(HERDR_PANE_ID=ORCH_PANE, ORCH_STATE_DIR=str(self.base / "state")), timeout=60)

    def card(self, k=1):
        return next(t for t in json.loads(self.path.read_text())["tasks"] if t["k"] == k)

    def test_add_large_card_asks_for_a_spec(self):
        r = self.bp("add", "todo", "大改版", "一句話", "--size", "L")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("spec", r.stdout)

    def test_large_card_refuses_dev_until_the_approved_spec_and_never_blocks_errands(self):
        self.bp("add", "todo", "大改版", "一句話", "--size", "L")
        r = self.bp("spec-check", "K1", "dev-big")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("spec", r.stdout + r.stderr)
        self.assertEqual(self.bp("spec-check", "K1", "--role", "errand").returncode, 0)
        self.assertEqual(self.bp("set", "K1", f"spec={self.spec}").returncode, 0)
        r = self.bp("spec-check", "K1", "dev-big")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("核准", r.stdout + r.stderr)
        r = self.bp("decide", "K1", "spec 核准：照驗收條件做", "--spec")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.bp("spec-check", "K1", "dev-big").returncode, 0)
        self.spec.write_text(SPEC_OK + "- 也不改 API。\n")  # changed after approval: approve again
        self.assertNotEqual(self.bp("spec-check", "K1", "dev-big").returncode, 0)

    def test_small_card_needs_no_spec(self):
        self.bp("add", "todo", "小修", "一句話", "--size", "S")
        self.assertEqual(self.bp("spec-check", "K1", "dev-small").returncode, 0)

    def test_long_estimate_or_two_workspaces_make_a_large_card(self):
        self.bp("add", "todo", "很久", "一句話", "--est", "2d")
        self.bp("add", "todo", "跨區", "一句話", "--ws", "apps/web,apps/api", "--new-scope", "不同範圍")
        self.bp("add", "todo", "一天內", "一句話", "--est", "20h", "--new-scope", "不同範圍")
        self.assertNotEqual(self.bp("spec-check", "K1", "dev-a").returncode, 0)
        self.assertNotEqual(self.bp("spec-check", "K2", "dev-b").returncode, 0)
        self.assertEqual(self.bp("spec-check", "K3", "dev-c").returncode, 0)

    def test_spec_file_must_exist_and_cover_the_four_parts(self):
        self.bp("add", "todo", "大改版", "一句話", "--size", "L")
        self.assertNotEqual(self.bp("set", "K1", f"spec={self.base / 'nope.md'}").returncode, 0)
        thin = self.base / "thin.md"
        thin.write_text("## 目標\n快。\n## 驗收條件\n- 快。\n")
        r = self.bp("set", "K1", f"spec={thin}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("不能變", r.stderr)
        self.assertNotIn("spec", self.card())

    def test_spec_approval_needs_a_spec(self):
        self.bp("add", "todo", "大改版", "一句話", "--size", "L")
        self.assertNotEqual(self.bp("decide", "K1", "spec 核准", "--spec").returncode, 0)

    def test_check_lists_large_cards_without_an_approved_spec(self):
        self.bp("add", "todo", "大改版", "一句話", "--size", "L")
        r = self.bp("check")
        self.assertIn("K1", r.stdout)
        self.assertIn("是大卡（size=L），還沒有核准的 spec", r.stdout)


class LaunchSpecGate(Sandbox):
    def launch(self, name, size):
        data = json.loads(self.board_path.read_text())
        data["tasks"][0].update(e=board.EFFORT[size], a=name)
        self.board_path.write_text(json.dumps(data))
        brief = self.base / "brief.json"
        brief.write_text(json.dumps({"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": "K7",
                                     "status": ".orch/status.md", "events": str(self.board_events)}))
        return subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), name, "feat/x", "x", "go",
                               "--card", "K7", "--brief", str(brief), "--dry-run"],
                              capture_output=True, text=True, env=self.env(), timeout=60)

    def test_dev_on_a_large_card_without_spec_is_refused(self):
        r = self.launch("dev-big", "l")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("spec", r.stdout)
        self.assertNotIn("[dry-run] herdr", r.stdout)

    def test_dev_on_a_small_card_launches(self):  # errand/review now pass by the brief's role: LaunchRoleAndCardNone
        r = self.launch("dev-small", "m")
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)


class SpecGateBypass(unittest.TestCase):
    """Security review probes: an agent must not be able to talk its way past the spec gate."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="spec-bypass-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "board.json"
        self.path.write_text(json.dumps({"repo": "o/r", "tasks": [], "asks": [], "rules": [], "usage": [], "log": [],
                                         "v": 4, "next_k": 9, "cfg": {"repo_dir": str(self.base), "orch_pane": ORCH_PANE},
                                         "_seen": {"tpl": "x"}}))
        self.spec = self.base / "K9-spec.md"
        self.spec.write_text(SPEC_OK)
        r = self.bp("add", "todo", "大改版", "一句話", "--size", "L", "--est", "3d", "--ws", "apps/web,apps/api")
        self.assertIn("added K9", r.stdout, r.stderr)

    def bp(self, *args, agent=None, pane=None):
        """agent=None: orch's pane (unless pane= says otherwise; pane=False: no HERDR_PANE_ID); agent="dev-1": an agent."""
        extra = {"HERDR_PANE_ID": pane or (ORCH_PANE if agent is None else AGENT_PANE)}
        if pane is False:
            extra = {}
        if agent is not None:
            extra["ORCH_AGENT"] = agent
        env = clean_env(ORCH_STATE_DIR=str(self.base / "state"), **extra)
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.path), "--out",
                               str(self.base / "o.html"), *args],
                              capture_output=True, text=True, env=env, timeout=60)

    def card(self):
        return next(t for t in json.loads(self.path.read_text())["tasks"] if t["k"] == 9)

    def test_probe_agent_cannot_shrink_a_large_card(self):
        # probe: ORCH_AGENT=dev-1 bp set K9 size=S ; bp spec-check K9 dev-1
        before = self.card()
        for args in (("set", "K9", "size=S"), ("set", "K9", "e=s"), ("set", "K9", "est="), ("set", "K9", "ws="),
                     ("set", "K9", "size="), ("set", "K9", f"spec={self.spec}"),
                     ("move", "K9", "prog", "--size", "S"), ("move", "K9", "prog", "--est", "1h"),
                     ("add", "todo", "另一張", "一句話", "--size", "S", "--new-scope", "不同")):
            with self.subTest(args=args):
                r = self.bp(*args, agent="dev-1")
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("不是 orch 的 pane", r.stderr)
        self.assertEqual(self.card(), before)
        self.assertNotEqual(self.bp("spec-check", "K9", agent="dev-1").returncode, 0)

    def test_probe_env_u_orch_agent_is_still_an_agent(self):
        # probe: ORCH_AGENT=dev-x env -u ORCH_AGENT python3 board.py set K9 est= ws= ; bp spec-check K9
        before = self.card()
        for pane in (AGENT_PANE, False):  # another pane, or no HERDR_PANE_ID at all
            with self.subTest(pane=pane):
                r = self.bp("set", "K9", "est=", "ws=", pane=pane)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("不是 orch 的 pane", r.stderr)
                self.assertNotEqual(self.bp("spec-check", "K9", "--role", "errand", pane=pane).returncode, 0)
                self.assertNotEqual(self.bp("is-orch", pane=pane).returncode, 0)
        self.assertEqual(self.card(), before)
        self.assertNotEqual(self.bp("spec-check", "K9").returncode, 0)

    def test_empty_orch_agent_in_orchs_pane_counts_as_an_agent(self):
        r = self.bp("set", "K9", "size=S", agent="", pane=ORCH_PANE)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotEqual(self.bp("spec-check", "K9", "--role", "errand", agent="", pane=ORCH_PANE).returncode, 0)
        self.assertNotEqual(self.bp("is-orch", agent="", pane=ORCH_PANE).returncode, 0)
        self.assertEqual(self.bp("is-orch").returncode, 0)

    def test_probe_a_card_an_agent_opens_is_large_until_orch_says_otherwise(self):
        # probe: ORCH_AGENT=dev-x bp add prog "大卡實作" "做 K9" --new-scope x ; bp spec-check K10
        for agent, pane in (("dev-x", None), (None, AGENT_PANE)):
            with self.subTest(agent=agent, pane=pane):
                r = self.bp("add", "prog", "大卡實作", "做 K9", "--new-scope", "x", agent=agent, pane=pane)
                self.assertEqual(r.returncode, 0, r.stderr)
                k = json.loads(self.path.read_text())["next_k"] - 1
                gate = self.bp("spec-check", f"K{k}")
                self.assertNotEqual(gate.returncode, 0)
                self.assertIn("開的卡", gate.stderr)
                self.assertNotEqual(self.bp("set", f"K{k}", "by_agent=", agent=agent, pane=pane).returncode, 0)
                self.assertEqual(self.bp("set", f"K{k}", "by_agent=").returncode, 0)
                self.assertEqual(self.bp("spec-check", f"K{k}").returncode, 0)
        self.assertNotIn("by_agent", self.card())  # orch's own card is sized by size/est/ws only

    def test_an_agent_cannot_make_its_own_pane_orch(self):
        r = self.bp("config", f"orch_pane={AGENT_PANE}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("orch_pane", r.stderr)
        self.bp("use", str(self.path), str(self.base / "o.html"), agent="dev-x")
        self.assertEqual(json.loads(self.path.read_text())["cfg"]["orch_pane"], ORCH_PANE)

    def test_orch_can_still_resize_and_agents_can_set_other_fields(self):
        self.assertEqual(self.bp("set", "K9", "do=寫測試", agent="dev-1").returncode, 0)
        r = self.bp("set", "K9", "size=S", "est=", "ws=")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.bp("spec-check", "K9").returncode, 0)

    def test_probe_agent_name_prefix_no_longer_exempts(self):
        # probe: bp spec-check K9 errand-impl (the old name prefix exemption)
        self.assertNotEqual(self.bp("spec-check", "K9", "errand-impl").returncode, 0)
        self.assertNotEqual(self.bp("spec-check", "K9", "rev-x").returncode, 0)

    def test_role_from_the_brief_exempts_only_outside_an_agent(self):
        for role in ("errand", "review"):
            with self.subTest(role=role):
                self.assertEqual(self.bp("spec-check", "K9", "--role", role).returncode, 0)
                r = self.bp("spec-check", "K9", "--role", role, agent="dev-1")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("spec", r.stderr)
        self.assertNotEqual(self.bp("spec-check", "K9", "--role", "dev").returncode, 0)
        r = self.bp("spec-check", "K9", "--role", "boss")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("role", r.stderr)


class GuardSpecFields(unittest.TestCase):
    def run_guard(self, command, agent="dev-1"):
        env = child_env({"PATH": os.environ["PATH"], **({"ORCH_AGENT": agent} if agent else {})})
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "hooks/pane-guard.py")], input=payload,
                              capture_output=True, text=True, env=env, timeout=10)

    def test_probe_agent_resizing_a_card_is_blocked(self):
        # probe: ORCH_AGENT=dev-1 bp set K9 size=S
        for cmd in ("bp set K9 size=S", "bp set K9 e=s", "bp set K9 est=", "bp set K9 ws=", "bp set K9 spec=/tmp/s.md",
                    "python3 ~/.claude/skills/orchestrator/scripts/board.py set K9 'size=S'",
                    "bp set K9 do=x --size=S", "bp move K9 prog --size S", "bp move K9 prog --est 1h",
                    "bp add todo t d --ws apps/web", 'KV=size=S; bp set K9 "$KV"', "bp set K9 $KV",
                    "env -u ORCH_AGENT bp set K9 est=", "ORCH_AGENT= bp set K9 ws=", "bp set K10 by_agent=",
                    "bp use /tmp/b.json", "bp config orch_pane=w1:p7"):
            with self.subTest(cmd=cmd):
                r = self.run_guard(cmd)
                self.assertEqual(r.returncode, 2, f"not blocked: {cmd}")
                self.assertIn("pane-guard 擋下", r.stderr)
                self.assertIn("report.sh question", r.stderr)

    def test_other_fields_and_orch_pass(self):
        for cmd in ("bp set K9 do=寫測試", "bp set K9 step=3/5 tested=跑過", "bp spec-check K9", "bp set K9 d='size=S 的說明'", "bp config",
                    "bp is-orch"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_guard(cmd).returncode, 0, cmd)
        self.assertEqual(self.run_guard("bp set K9 size=S", agent=None).returncode, 0)


class LaunchRoleAndCardNone(Sandbox):
    def launch(self, name, role=None, card="K7", agent=None, pane=ORCH_PANE):
        """Orch's pane by default; agent= adds ORCH_AGENT (even ""), pane= another pane id or None for none."""
        data = json.loads(self.board_path.read_text())
        data["cfg"]["orch_pane"] = ORCH_PANE
        data["tasks"][0].update(e=board.EFFORT["l"], a=name)
        self.board_path.write_text(json.dumps(data))
        brief = self.base / "brief.json"
        events = self.board_events if card != "none" else self.other_events
        b = {"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": card,
             "status": ".orch/status.md", "events": str(events)}
        if role:
            b["role"] = role
        brief.write_text(json.dumps(b))
        extra = {"HERDR_PANE_ID": pane} if pane else {}
        if agent is not None:
            extra["ORCH_AGENT"] = agent
        env = self.env(**extra)
        return subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), name, "feat/x", "x", "go",
                               "--card", card, "--brief", str(brief), "--dry-run"],
                              capture_output=True, text=True, env=env, timeout=60)

    def test_probe_errand_named_dev_on_a_large_card_is_refused(self):
        # probe: launch.sh <repo> errand-impl feat/x x go --card K7 --brief <brief without role> (large card, no spec)
        r = self.launch("errand-impl")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("spec", r.stdout)
        self.assertNotIn("[dry-run] herdr agent prompt", r.stdout)

    def test_brief_role_errand_from_orch_launches(self):
        r = self.launch("research", role="errand")
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)

    def test_brief_role_errand_from_inside_an_agent_is_refused(self):
        r = self.launch("errand-helper", role="errand", agent="dev-1", pane=AGENT_PANE)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("spec", r.stdout)
        self.assertNotIn("[dry-run] herdr agent prompt", r.stdout)

    def test_unknown_role_is_a_brief_error(self):
        r = self.launch("research", role="boss")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("role", r.stdout + r.stderr)

    def test_probe_card_none_from_inside_an_agent_is_refused(self):
        # probe: ORCH_AGENT=dev-1 launch.sh <repo> helper feat/x x go --card none --brief <brief>
        r = self.launch("helper", card="none", agent="dev-1", pane=AGENT_PANE)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--card none", r.stdout)
        self.assertNotIn("[dry-run] herdr", r.stdout)

    def test_probe_env_u_orch_agent_launch_is_still_an_agent(self):
        # probe: ORCH_AGENT=dev-x env -u ORCH_AGENT launch.sh … --card K9 (role errand) / --card none
        for pane in (AGENT_PANE, None):
            with self.subTest(pane=pane):
                r = self.launch("errand-x", role="errand", pane=pane)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("spec", r.stdout)
                r = self.launch("helper", card="none", pane=pane)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("--card none", r.stdout)
                self.assertNotIn("[dry-run] herdr", r.stdout)

    def test_empty_orch_agent_launch_is_an_agent(self):
        r = self.launch("errand-x", role="errand", agent="")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = self.launch("helper", card="none", agent="")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_without_a_board_the_caller_is_an_agent(self):
        # CI and fresh machines have no board: nothing names orch's pane, so --card none and an errand role are refused
        env = self.env(HERDR_PANE_ID=ORCH_PANE, ORCH_BOARD=str(self.base / "no-board.json"))
        brief = self.base / "brief-none.json"
        brief.write_text(json.dumps({"task": "t", "allowed": "a", "forbidden": "f", "outputs": "o", "card": "none",
                                     "status": ".orch/status.md", "events": str(self.other_events)}))
        r = subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), "helper", "feat/x", "x", "go",
                            "--card", "none", "--brief", str(brief), "--dry-run"],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--card none 只有 orch 的 pane 能用", r.stdout)
        self.assertNotIn("[dry-run] herdr", r.stdout)
        r = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "is-orch"], capture_output=True, text=True,
                           env=env, timeout=60)
        self.assertNotEqual(r.returncode, 0)

    def test_card_none_from_orch_still_launches(self):
        r = self.launch("helper", card="none")
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
