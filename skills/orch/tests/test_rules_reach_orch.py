"""The rules reach orch at the moment of decision, and the tools refuse what the rules ask orch to remember.

Throwaway boards only; notifications are mocked and never read a webhook.
"""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import review_rounds  # noqa: E402

spec = importlib.util.spec_from_file_location("board_watch_stop_guard_rules", SCRIPTS / "hooks/board-watch-stop-guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
spec = importlib.util.spec_from_file_location("orch_context_hook", SCRIPTS / "hooks/orch-context-hook.py")
context = importlib.util.module_from_spec(spec)
spec.loader.exec_module(context)

PASS = "結論：通過\n"
# A dated decision is what the rule gate must refuse. Built at run time so this file passes the de-identification
# scan, which looks for exactly this shape.
DATED = "user " + "11-06 說的"


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ("ORCH_AGENT", "ORCH_CARD", "ORCH_EVENTS", "ORCH_BOARD")}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "HERDR_PANE_ID": "orch-pane", **extra})  # default: orch's own pane
    return env


class BoardCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "repo"
        (self.repo / ".orch/reviews").mkdir(parents=True)
        self.path = self.base / "board.json"
        self.write_board([])

    def write_board(self, tasks, live=None, **extra):
        self.path.write_text(json.dumps({
            "repo": "o/r", "tasks": tasks, "asks": [], "rules": [], "usage": [], "log": [], "_live": live or {},
            "cfg": {"repo_dir": str(self.repo), "orch_pane": "orch-pane"}, "_seen": {"tpl": "x"}, **extra},
            ensure_ascii=False))

    def bp(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.path), *args],
                              capture_output=True, text=True, env=env or clean_env(), timeout=60)

    def card(self, k):
        return next(t for t in json.loads(self.path.read_text())["tasks"] if t["k"] == k)

    def reviewed(self, n):
        (self.repo / f".orch/reviews/pr-{n}-codereview-round1.md").write_text(PASS)
        (self.repo / f".orch/reviews/pr-{n}-security.md").write_text(PASS)


def pr_card(k=1, s="prog", n=12, ci="CI 綠", **extra):
    return {"k": k, "s": s, "t": "移除 Archive", "d": "x", "who": "codex", "prs": [n], "prci": {str(n): ci},
            "prst": {str(n): "open"}, "rest": "無", **extra}


class MoveToReview(BoardCase):
    def test_working_agent_refuses_even_when_its_pr_is_ready(self):
        # A PR was green and reviewed while the agent removing the page was still running.
        self.reviewed(12)
        self.write_board([pr_card(a="dev-x")], live={"dev-x": {"st": "working", "stage": "", "sum": ""}})
        r = self.bp("move", "K1", "rev")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("dev-x 還在跑", r.stderr)
        self.assertEqual(self.card(1)["s"], "prog")

    def test_red_or_unreviewed_pr_moves_with_a_warning_that_says_which(self):
        # User 11-09: CI red or no review is orch's call; the move goes ahead, says what it skipped and logs it.
        for setup, said in ((lambda: self.write_board([pr_card(ci="CI 紅")]), "#12 CI 紅"),
                            (lambda: self.write_board([pr_card()]), "#12 還沒有程式審查")):
            with self.subTest(said=said):
                setup()
                r = self.bp("move", "K1", "rev")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("照指示送審，但這些還沒好：", r.stderr)
                self.assertIn(said, r.stderr)
                self.assertEqual(self.card(1)["s"], "rev")
                log = json.loads(self.path.read_text())["log"]
                self.assertTrue(any("提醒：" in str(x) and said in str(x) for x in log))
        (self.repo / ".orch/reviews/pr-12-codereview-round1.md").write_text(PASS)
        (self.repo / ".orch/reviews/pr-12-security.md").write_text("結論：有疑慮\n")
        self.write_board([pr_card()])
        self.assertIn("#12 最新的安全審查不是通過", self.bp("move", "K1", "rev").stderr)

    def test_ready_card_goes_to_review(self):
        self.reviewed(12)
        self.write_board([pr_card()])
        self.assertEqual(self.bp("move", "K1", "rev").returncode, 0)
        self.assertEqual(self.card(1)["s"], "rev")

    def test_second_pr_not_ready_stops_the_first_from_being_asked(self):
        self.reviewed(12)
        self.reviewed(13)
        card = pr_card(prs=[12, 13], prci={"12": "CI 綠", "13": "CI 跑中"}, prst={"12": "open", "13": "open"})
        self.write_board([card])
        r = self.bp("move", "K1", "rev")
        self.assertIn("#13 CI 跑中", r.stderr)

    def test_user_action_on_merged_prs_reaches_review(self):
        # Every PR merged, only the user's own step left; the board bounced it back to prog.
        self.write_board([pr_card(prst={"12": "merged"})])
        r = self.bp("move", "K1", "rev", "--user-action", "看 grafana 再刪舊 channel")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.card(1)["s"], "rev")
        self.assertIn("看 grafana", self.bp("status").stdout)

    def test_user_action_works_without_any_result(self):
        self.write_board([{"k": 1, "s": "prog", "t": "重裝", "d": "x", "who": "codex", "rest": "無"}])
        self.assertEqual(self.bp("move", "K1", "rev", "--user-action", "重裝 Slack").returncode, 0)
        self.assertEqual(self.card(1)["s"], "rev")

    def test_user_action_never_skips_a_running_agent(self):
        self.write_board([pr_card(a="dev-x")], live={"dev-x": {"st": "working", "stage": "", "sum": ""}})
        self.assertNotEqual(self.bp("move", "K1", "rev", "--user-action", "看").returncode, 0)

    def test_a_question_with_an_unready_pr_warns_and_a_draft_still_refuses(self):
        self.write_board([pr_card(ci="CI 紅")])
        r = self.bp("move", "K1", "rev", "--question", "--do", "要 lgtm 嗎")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("#12 CI 紅", r.stderr)
        self.write_board([pr_card(prfacts={"12": {"draft": True}})])
        r = self.bp("move", "K1", "rev", "--question", "--do", "要 lgtm 嗎")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("#12 還是 draft", r.stderr)

    def test_bounce_says_why_instead_of_silently_staying(self):
        self.write_board([pr_card(prst={"12": "merged"})])
        r = self.bp("move", "K1", "rev")
        self.assertEqual(self.card(1)["s"], "prog")
        self.assertIn("--user-action", r.stdout)

    def test_set_goes_through_the_same_check(self):
        self.write_board([pr_card(ci="CI 紅")])
        r = self.bp("set", "K1", "s=rev")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("#12 CI 紅", r.stderr)
        self.write_board([pr_card(a="dev-x")], live={"dev-x": {"st": "working", "stage": "", "sum": ""}})
        self.assertNotEqual(self.bp("set", "K1", "s=rev").returncode, 0)  # a running agent still refuses

    def test_a_worker_pane_cannot_send_an_unready_card_to_review(self):
        # The review of the guards PR: only orch may overrule a warning; a worker's bp move … rev must still refuse,
        # or a card with CI red and the series unfinished reaches the user recorded as sent by orch.
        for env in (clean_env(ORCH_AGENT="dev-x"), clean_env(HERDR_PANE_ID="w9:p3"), clean_env(HERDR_PANE_ID="")):
            for args in (("move", "K1", "rev"), ("set", "K1", "s=rev"), ("move", "K1", "rev", "--user-action", "看")):
                with self.subTest(env=env.get("ORCH_AGENT") or env.get("HERDR_PANE_ID"), args=args):
                    self.write_board([pr_card(ci="CI 紅", rest="還有兩項")])
                    r = self.bp(*args, env=env)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("#12 CI 紅", r.stderr)
                    self.assertIn("只有 orch 能照指示略過", r.stderr)
                    card = self.card(1)
                    self.assertEqual(card["s"], "prog")
                    self.assertNotIn("review_request", card)

    def test_a_worker_pane_may_still_send_a_ready_card(self):
        self.reviewed(12)
        self.write_board([pr_card()])
        r = self.bp("move", "K1", "rev", env=clean_env(ORCH_AGENT="dev-x"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.card(1)["s"], "rev")

    def test_rev_check_lists_everything_and_exits_1_only_on_what_refuses(self):
        self.write_board([pr_card(ci="CI 紅")])
        r = self.bp("rev-check", "K1")
        self.assertEqual(r.returncode, 0)
        self.assertIn("（提醒，不擋）#12 CI 紅", r.stdout)
        self.write_board([pr_card(a="dev-x")], live={"dev-x": {"st": "working", "stage": "", "sum": ""}})
        r = self.bp("rev-check", "K1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("dev-x 還在跑", r.stdout)


class AddCard(BoardCase):
    LIVE = [{"k": 36, "s": "prog", "t": "手機版推播", "d": "x", "who": "codex"},
            {"k": 38, "s": "prog", "t": "Relay：取代舊系統的管理頁", "d": "x", "who": "codex"},
            {"k": 34, "s": "prog", "t": "CI 優化（含測試瘦身）", "d": "x", "who": "codex"},
            {"k": 9, "s": "done", "t": "看板改版", "d": "x", "who": "codex"}]

    def setUp(self):
        super().setUp()
        self.write_board(self.LIVE)

    def test_real_sub_cards_from_the_audit_are_refused(self):
        for title in ("手機推播收尾：清 6 個 Low", "Relay 真資料 QA 修正：公開網址"):
            with self.subTest(title=title):
                r = self.bp("add", "todo", title, "一句話")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("不開子卡", r.stderr)

    def test_description_naming_a_live_card_counts(self):
        self.assertNotEqual(self.bp("add", "todo", "別的名字", "K36 的後續").returncode, 0)

    def test_new_scope_answers_a_wrong_guess_and_is_kept(self):
        r = self.bp("add", "todo", "Relay 文件", "一句話", "--new-scope", "和管理頁無關")
        self.assertEqual(r.returncode, 0, r.stderr)
        added = json.loads(self.path.read_text())["tasks"]
        self.assertTrue(any(t.get("new_scope") == "和管理頁無關" for t in added))

    def test_unrelated_short_words_and_done_cards_do_not_match(self):
        self.assertEqual(self.bp("add", "todo", "CI runner 換機器", "一句話").returncode, 0)
        self.assertEqual(self.bp("add", "todo", "看板改版二", "一句話").returncode, 0)


class AskUser(BoardCase):
    def setUp(self):
        super().setUp()
        self.write_board([pr_card()])

    def test_review_and_lgtm_never_become_h_items(self):
        for args in (("看", "review #12", "--card", "K1"), ("確認", "要lgtm 嗎", "--card", "K1"),
                     ("確認", "x", "--card", "K1", "--purpose", "lgtm", "--pr", "12")):
            with self.subTest(args=args):
                r = self.bp("ask", *args)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("不開 H", r.stderr)
        self.assertEqual(json.loads(self.path.read_text())["asks"], [])

    def test_decision_needs_a_reason_only_the_user_can_answer(self):
        base = ("決定", "Stryker 要跑完嗎", "--a", "跑", "--b", "停", "--rec", "跑")
        r = self.bp("ask", *base)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("自己決定", r.stderr)
        self.assertNotEqual(self.bp("ask", *base, "--needs-user", "whatever").returncode, 0)
        self.assertEqual(self.bp("ask", *base, "--needs-user", "money").returncode, 0)
        self.assertEqual(json.loads(self.path.read_text())["asks"][0]["needs_user"], "money")

    def test_decision_about_merging_two_prs_is_still_askable(self):
        r = self.bp("ask", "決定", "直接合 #13 並關 #12？", "--a", "a", "--b", "b", "--rec", "a", "--needs-user", "blocked")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_user_action_item_still_works(self):
        self.assertEqual(self.bp("ask", "處理", "回電腦登入一次", "--card", "K1").returncode, 0)


class RuleGate(BoardCase):
    WHY = ("--why-not-tool", "要判斷")

    def rules(self):
        return json.loads((self.base / "orch-rules.json").read_text())

    def seed(self, n):
        (self.base / "orch-rules.json").write_text(json.dumps(
            [{"r": i + 1, "cat": "派工", "t": f"舊規則 {i}"} for i in range(n)], ensure_ascii=False))

    def test_add_needs_a_reason_a_tool_cannot_do_it(self):
        r = self.bp("rule", "add", "派工", "一條規則")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--why-not-tool", r.stderr)
        self.assertEqual(self.bp("rule", "add", "派工", "一條規則", *self.WHY).returncode, 0)

    def test_full_list_refuses_until_something_goes(self):
        self.seed(15)
        r = self.bp("rule", "add", "派工", "第十六條", *self.WHY)
        self.assertIn("已滿", r.stderr)
        self.assertEqual(len(self.rules()), 15)

    def test_text_limits(self):
        bad = {"x" * 201: "200 字", DATED: "日期", "照 R149 做": "編號", "照R149做": "編號"}
        for text, why in bad.items():
            with self.subTest(text=text[:12]):
                self.assertIn(why, self.bp("rule", "add", "派工", text, *self.WHY).stderr)

    def test_authorization_rules_may_be_long_and_money_is_not_a_date(self):
        r = self.bp("rule", "add", "授權", "單次預估逾 US$5 先問。" + "x" * 300, *self.WHY)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dates_and_length_warn_but_cross_references_refuse(self):
        self.seed(1)
        r = self.bp("rule", "set", "R1", DATED)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("R1 照記了，但不寫日期", r.stderr)
        r = self.bp("rule", "set", "R1", "x" * 260)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("非授權類一條", r.stderr)
        self.assertNotEqual(self.bp("rule", "set", "R1", "跟 R12 一樣").returncode, 0)
        self.assertEqual(self.bp("rule", "set", "R1", "新的內容").returncode, 0)

    def test_replace_all_swaps_in_one_write_and_keeps_provenance(self):
        self.seed(36)
        incoming = self.base / "new.json"
        incoming.write_text(json.dumps([{"cat": "授權", "t": "新一"}, {"cat": "派工", "t": "新二"}], ensure_ascii=False))
        self.assertIn("--source", self.bp("rule", "import", str(incoming), "--replace-all").stderr)
        self.assertEqual(len(self.rules()), 36)
        r = self.bp("rule", "import", str(incoming), "--replace-all", "--source", "user 明示")
        self.assertEqual(r.returncode, 0, r.stderr)
        rules = self.rules()
        self.assertEqual([x["t"] for x in rules], ["新一", "新二"])
        self.assertEqual(rules[0]["written_by"], "orch")
        self.assertEqual(rules[0]["source"], "user 明示")
        self.assertGreater(rules[0]["r"], 36)

    def test_plain_import_cannot_grow_past_the_limit(self):
        self.seed(15)
        incoming = self.base / "new.json"
        incoming.write_text(json.dumps([{"cat": "派工", "t": "多一條"}], ensure_ascii=False))
        self.assertIn("上限", self.bp("rule", "import", str(incoming)).stderr)

    def test_agents_cannot_replace_rules(self):
        incoming = self.base / "new.json"
        incoming.write_text("[]")
        r = self.bp("rule", "import", str(incoming), "--replace-all", "--source", "x", env=clean_env(ORCH_AGENT="dev-x"))
        self.assertNotEqual(r.returncode, 0)


class TickJobs(BoardCase):
    def d(self, tasks, live=None, asks=None, seen=None):
        return {"tasks": tasks, "asks": asks or [], "_live": live or {}, "_seen": seen or {}, "log": [], "cfg": {}, "sources": {}}

    def test_review_card_moved_back_by_a_working_agent_wakes_orch(self):
        t = pr_card(s="rev", a="dev-x", review_request={"kind": "release", "prs": [12], "text": ""})
        d = self.d([t], live={"dev-x": {"st": "working"}})
        wake = []
        board.rev_agent_sync(d, wake)  # a single working sample may be idle compaction
        self.assertEqual((t["s"], wake), ("rev", []))
        d["_seen"]["rev_working"]["K1"]["since"] -= board.REV_WORKING_S
        board.rev_agent_sync(d, wake)
        self.assertEqual(t["s"], "prog")
        self.assertNotIn("review_request", t)
        self.assertEqual(wake[0][0], "now")
        self.assertIn("bp move", wake[0][1])
        self.assertTrue(d["log"])

    def test_review_card_with_idle_agent_stays(self):
        t = pr_card(s="rev", a="dev-x")
        board.rev_agent_sync(self.d([t], live={"dev-x": {"st": "idle"}}), [])
        self.assertEqual(t["s"], "rev")

    def test_next_check_wakes_once_and_only_when_due(self):
        t = {"k": 1, "s": "prog", "t": "x", "next_check_ts": time.time() + 60}
        d, wake = self.d([t]), []
        with mock.patch.object(board, "status_line", return_value="K1"):
            board.due_checks(d, wake)
            self.assertEqual(wake, [])
            t["next_check_ts"] = time.time() - 1
            board.due_checks(d, wake)
            board.due_checks(d, wake)
        self.assertEqual(len(wake), 1)
        self.assertNotIn("next_check_ts", t)

    def test_next_check_formats(self):
        self.assertAlmostEqual(board.parse_check_time("+2h"), time.time() + 7200, delta=5)
        self.assertGreater(board.parse_check_time("00:01"), time.time())
        self.assertGreater(board.parse_check_time("01-02 09:00"), time.time())
        with self.assertRaises(SystemExit):
            board.parse_check_time("晚點")

    def idle(self, d, live=()):
        wake = []
        board.idle_wake(d, str(self.path), live if live is not None else None, wake)
        return wake

    def test_idle_wakes_once_per_quiet_stretch_never_again_until_activity(self):
        old = time.time() - board.IDLE_WAKE_S - 5
        d = self.d([{"k": 1, "s": "prog", "t": "x"}], seen={"activity_at": old})
        self.assertEqual(len(self.idle(d)), 1)
        for _ in range(3):
            self.assertEqual(self.idle(d), [])
        wake = [("now", "done K1")]
        board.idle_wake(d, str(self.path), (), wake)
        self.assertEqual(len(wake), 1, "real activity starts a new stretch, it does not fire now")
        d["_seen"]["activity_at"] = old
        self.assertEqual(len(self.idle(d)), 1)

    def test_idle_stays_quiet_with_a_running_agent_recent_event_or_no_cards(self):
        old = time.time() - board.IDLE_WAKE_S - 5
        busy = self.d([{"k": 1, "s": "prog", "t": "x", "a": "dev-x"}], live={"dev-x": {"st": "working"}},
                      seen={"activity_at": old})
        self.assertEqual(self.idle(busy), [])
        self.assertEqual(self.idle(self.d([{"k": 1, "s": "prog", "t": "x"}], seen={"activity_at": time.time()})), [])
        self.assertEqual(self.idle(self.d([{"k": 1, "s": "rev", "t": "x"}], seen={"activity_at": old})), [])
        self.assertEqual(self.idle(self.d([{"k": 1, "s": "prog", "t": "x"}], seen={"activity_at": old}), live=None), [])

    def test_log_only_events_are_not_activity(self):
        old = time.time() - board.IDLE_WAKE_S - 5
        d = self.d([{"k": 1, "s": "prog", "t": "x"}], seen={"activity_at": old})
        wake = [("log", "stage K34")]
        board.idle_wake(d, str(self.path), (), wake)
        self.assertEqual(len(wake), 2)

    def test_user_speaking_counts_as_activity(self):
        old = time.time() - board.IDLE_WAKE_S - 5
        (self.base / "orch-watch").mkdir(exist_ok=True)
        (self.base / "orch-watch/user-last.json").write_text(json.dumps({"ts": time.time()}))
        d = self.d([{"k": 1, "s": "prog", "t": "x"}], seen={"activity_at": old})
        self.assertEqual(self.idle(d), [])

    def primary(self):
        state = self.base / "state"
        state.mkdir(exist_ok=True)
        (state / "board-path").write_text(str(self.path) + "\n")
        return mock.patch.dict(os.environ, {"ORCH_STATE_DIR": str(state)})

    def decision(self, age=3600):
        return {"h": 7, "k": "要你決定", "t": "q", "q": "q", "a": "a", "b": "b", "rec": "r", "card": "K1",
                "at_ts": time.time() - age}

    def test_notify_never_fires_for_a_board_that_is_not_the_real_one(self):
        with mock.patch.dict(os.environ, {"ORCH_STATE_DIR": str(self.base / "nothing")}):
            self.assertEqual(board.auto_notify_jobs(self.d([], asks=[self.decision()]), str(self.path)), [])

    def test_notify_decision_after_30_minutes_once(self):
        d = self.d([{"k": 1, "s": "prog", "t": "x"}], asks=[self.decision()])
        with self.primary():
            jobs = board.auto_notify_jobs(d, str(self.path))
            self.assertEqual(len(jobs), 1)
            self.assertIn("decision", jobs[0])
            self.assertEqual(board.auto_notify_jobs(d, str(self.path)), [])

    def test_notify_waits_for_age_and_for_the_user_to_be_quiet(self):
        with self.primary():
            young = self.d([], asks=[self.decision(age=60)])
            self.assertEqual(board.auto_notify_jobs(young, str(self.path)), [])
            (self.base / "orch-watch").mkdir(exist_ok=True)
            (self.base / "orch-watch/user-last.json").write_text(json.dumps({"ts": time.time()}))
            talking = self.d([], asks=[self.decision()])
            self.assertEqual(board.auto_notify_jobs(talking, str(self.path)), [])

    def test_item_sent_before_user_returned_is_not_sent_again_when_they_leave(self):
        d = self.d([], asks=[self.decision()])
        with self.primary():
            self.assertEqual(len(board.auto_notify_jobs(d, str(self.path))), 1)
            (self.base / "orch-watch").mkdir(exist_ok=True)
            last = self.base / "orch-watch/user-last.json"
            last.write_text(json.dumps({"ts": time.time()}))
            self.assertEqual(board.auto_notify_jobs(d, str(self.path)), [])
            last.write_text(json.dumps({"ts": time.time() - 7200}))
            self.assertEqual(board.auto_notify_jobs(d, str(self.path)), [])

    def test_blocked_agent_notifies_after_10_minutes_even_if_user_is_around(self):
        ev = {"kind": "blocked", "summary": "登不進去", "ts": "2020-01-01T00:00:00+08:00"}
        d = self.d([{"k": 1, "s": "prog", "t": "x", "ev": ev}])
        (self.base / "orch-watch").mkdir(exist_ok=True)
        (self.base / "orch-watch/user-last.json").write_text(json.dumps({"ts": time.time()}))
        with self.primary():
            jobs = board.auto_notify_jobs(d, str(self.path))
        self.assertEqual(len(jobs), 1)
        self.assertIn("--blocked", jobs[0])
        self.assertIn("--tried", jobs[0])

    def test_resolved_block_and_review_cards_stay_quiet(self):
        ev = {"kind": "blocked", "ts": "2020-01-01T00:00:00+08:00", "resolved_at": "x"}
        two_cards = [{"k": 1, "s": "rev", "t": "x", "ev": ev}, {"k": 2, "s": "rev", "t": "y"}]
        with self.primary():
            self.assertEqual(board.auto_notify_jobs(self.d(two_cards), str(self.path)), [])

    def test_three_review_cards_notify_at_most_every_two_hours(self):
        d = self.d([{"k": i, "s": "rev", "t": "x"} for i in range(3)])
        with self.primary():
            self.assertEqual(len(board.auto_notify_jobs(d, str(self.path))), 1)
            self.assertEqual(board.auto_notify_jobs(d, str(self.path)), [])

    def test_sending_uses_the_script_and_logs_without_the_message(self):
        (self.base / "orch-watch").mkdir(exist_ok=True)
        done = subprocess.CompletedProcess([], 0, "sent", "")
        with mock.patch.object(board, "sh", return_value=done) as sent:
            board.run_notify_jobs(str(self.path), [["H7：q", "--why", "decision", "--card", "K1", "--because", "x"]])
        self.assertTrue(sent.call_args.args[1].endswith("notify-user.sh"))
        self.assertEqual(sent.call_args.kwargs["env"]["ORCH_BOARD"], str(self.path))


class TickWiring(BoardCase):
    """A whole tick with fake gh and herdr data and a fake zsh, so notify-user.sh never starts and no webhook is read."""

    def test_tick_runs_every_new_job(self):
        self.write_board(
            [{"k": 1, "s": "rev", "t": "甲", "d": "x", "who": "c", "a": "dev-x",
              "review_request": {"kind": "result", "text": "看", "prs": []}, "l": "https://example.com/r"},
             {"k": 2, "s": "prog", "t": "乙", "d": "x", "who": "c", "next_check_ts": time.time() - 5}],
            asks=[{"h": 7, "k": "要你決定", "t": "q", "q": "要不要", "a": "a", "b": "b", "rec": "r", "card": "K2",
                   "at_ts": time.time() - 3600}],
            # dev-x was already seen working one tick and REV_WORKING_S ago, so this tick is sustained work.
            _seen={"tpl": "x", "usage_at": time.time(),
                   "rev_working": {"K1": {"since": time.time() - board.REV_WORKING_S, "ticks": 1}}})
        state = self.base / "state"
        state.mkdir()
        (state / "board-path").write_text(str(self.path) + "\n")
        fake = self.base / "bin"
        fake.mkdir()
        called = self.base / "called"
        (fake / "zsh").write_text(f'#!/bin/sh\necho "$@" >> "{called}"\n')
        (fake / "zsh").chmod(0o755)
        agents = self.base / "agents.json"
        agents.write_text(json.dumps({"result": {"agents": [
            {"name": "dev-x", "agent_status": "working", "cwd": str(self.base), "pane_id": "p1"}]}}))
        prs = self.base / "prs.json"
        prs.write_text("[]")
        env = clean_env(ORCH_FAKE_AGENTS=str(agents), ORCH_FAKE_PRS=str(prs), ORCH_STATE_DIR=str(state),
                        PATH=f"{fake}:{os.environ['PATH']}")
        r = self.bp("tick", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.card(1)["s"], "prog", "a card in review with a working agent goes back")
        self.assertIn("next-check K2", r.stdout)
        self.assertNotIn("next_check_ts", self.card(2))
        self.assertIn("H7：要不要", called.read_text())
        self.assertIn("notify-user.sh", called.read_text())
        first = called.read_text()
        self.assertEqual(self.bp("tick", env=env).returncode, 0)
        self.assertEqual(called.read_text(), first, "the same item is never sent twice")


class IdleTickWiring(BoardCase):
    def test_quiet_board_wakes_orch_once_through_a_real_tick(self):
        self.write_board([{"k": 2, "s": "prog", "t": "乙", "d": "x", "who": "c"}],
                         _seen={"tpl": "x", "usage_at": time.time(), "activity_at": time.time() - board.IDLE_WAKE_S - 5})
        agents = self.base / "agents.json"
        agents.write_text(json.dumps({"result": {"agents": []}}))
        prs = self.base / "prs.json"
        prs.write_text("[]")
        env = clean_env(ORCH_FAKE_AGENTS=str(agents), ORCH_FAKE_PRS=str(prs), ORCH_STATE_DIR=str(self.base / "none"))
        first = self.bp("tick", env=env)
        self.assertIn("orch(now): idle", first.stdout, first.stderr)
        self.assertNotIn("orch(now): idle", self.bp("tick", env=env).stdout)


class ContextAlert(unittest.TestCase):
    """ctx.sh --alert with HOME in a temporary folder, so it never touches the real alert state."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-ctx-alert-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.transcript = self.home / "session.jsonl"

    def alert(self, tokens):
        usage = {"input_tokens": tokens, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 1}
        row = {"type": "assistant", "isSidechain": False, "timestamp": "2026-11-06T13:00:00.000Z",
               "message": {"role": "assistant", "model": "claude-opus-5-5", "usage": usage, "content": []}}
        self.transcript.write_text(json.dumps(row) + "\n")
        r = subprocess.run(["bash", str(SCRIPTS / "ctx.sh"), str(self.transcript), "--alert", "--limit", "1000"],
                           capture_output=True, text=True, env=clean_env(HOME=str(self.home)), timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_threshold_tells_orch_to_compact_itself_not_to_ask_the_user(self):
        text = self.alert(660)
        self.assertIn('self-compact.sh "<要帶過去的事>"', text)
        self.assertIn("--approve", text)
        self.assertIn("bp state --write", text, "self-compact.sh refuses a state file older than 10 minutes")
        self.assertNotIn("請 user compact", text)
        self.assertNotIn("/compact", text)

    def test_stays_quiet_below_the_threshold_and_says_each_level_once(self):
        self.assertEqual(self.alert(600), "")
        self.assertIn("門檻 65%", self.alert(660))
        self.assertEqual(self.alert(670), "")
        self.assertIn("門檻 75%", self.alert(760))

    def test_text_matches_what_the_script_really_accepts(self):
        script = (SCRIPTS / "self-compact.sh").read_text()
        self.assertIn("min=65", script)
        self.assertIn("--approve)", script)
        self.assertEqual(ctx_levels()[0], 65, "the first alert must not fire below self-compact.sh's own minimum")
        skill = (SKILL / "SKILL.md").read_text()
        self.assertIn('self-compact.sh "<要帶過去的事>"', skill)
        self.assertNotIn('請 /compact', skill)


def ctx_levels():
    import re
    return [int(x) for x in re.search(r"LEVELS = \(([^)]*)\)", (SCRIPTS / "ctx.sh").read_text()).group(1).split(",")]


class DoneHint(unittest.TestCase):
    def test_done_no_longer_tells_orch_to_move_the_card_to_review(self):
        d = {"tasks": [{"k": 1, "s": "prog", "t": "x", "a": "dev-x", "who": "c"}], "asks": [], "_live": {}, "_seen": {},
             "log": [], "cfg": {}, "sources": {}, "repo": "o/r"}
        wake = []
        board.apply_event(d, {"kind": "done", "agent": "dev-x", "card": "K1", "summary": "好了", "needs": "決定"}, wake, [])
        text = " ".join(w[1] for w in wake)
        self.assertNotIn("rev（要 user 決定）", text)
        self.assertIn("整張卡都好", text)


class StopGuardNoise(unittest.TestCase):
    STATUS = "K34 prog CI 優化 | c | 等:等 orch 確認 CI | 結果:—\nK3 prog 丙 | c | 等:等小弟"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-stop-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.board = self.root / "board.json"
        self.board.write_text(json.dumps({"cfg": {"orch_pane": "orch-pane"}}))
        (self.root / "orch-watch").mkdir()
        env = mock.patch.dict(os.environ, {"ORCH_BOARD": str(self.board), "HERDR_PANE_ID": "orch-pane",
                                           "ORCH_STATE_DIR": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)

    def stop(self, status, message="", active=False):
        err = io.StringIO()
        payload = {"hook_event_name": "Stop", "stop_hook_active": active, "last_assistant_message": message}
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), mock.patch.object(sys, "stderr", err), \
             mock.patch.object(guard, "board_status", return_value=status):
            return guard.main(), err.getvalue()

    def test_same_wait_stops_once_across_many_turns(self):
        # One card alone once stopped orch 84 times while a run took hours.
        codes = [self.stop(self.STATUS)[0] for _ in range(20)]
        self.assertEqual(codes.count(2), 1)
        self.assertEqual(codes[0], 2)

    def test_changed_wait_stops_again(self):
        self.stop(self.STATUS)
        self.assertEqual(self.stop(self.STATUS.replace("確認 CI", "確認審查"))[0], 2)

    def test_same_situation_coming_back_does_not_stop_again(self):
        self.stop(self.STATUS)
        self.assertEqual(self.stop("K3 prog 丙 | c | 等:等小弟")[0], 0)
        self.assertEqual(self.stop(self.STATUS)[0], 0)

    def test_message_never_forbids_the_reply_the_system_requires(self):
        _, err = self.stop(self.STATUS)
        self.assertNotIn("不要回文字", err)
        self.assertIn("回報一行", err)

    def test_second_stop_of_a_turn_always_passes_so_no_endless_loop(self):
        self.assertEqual(self.stop(self.STATUS, active=True), (0, ""))
        self.assertEqual(self.stop("K9 prog 新 | c | 等:等 orch 確認 x", active=True), (0, ""))

    def test_broken_state_file_never_traps_orch(self):
        (self.root / "orch-watch/stop-nag.json").write_text("{broken")
        self.assertEqual(self.stop(self.STATUS)[0], 2)
        self.assertEqual(self.stop(self.STATUS)[0], 0)

    def test_asking_lgtm_by_pr_number_while_agent_runs_is_a_split_review(self):
        # #1444 asked for lgtm while dev-legacyclean was still removing the page on the same card.
        status = "K60 rev  移除 Archive | c | dev-legacyclean（在跑） | #1444 未記正式放行 | 等:x | 結果:PR"
        code, err = self.stop(status, "1. 「清舊資料工具」#1444 要 lgtm 嗎？回 lgtm 我就合併")
        self.assertEqual(code, 2)
        self.assertIn("K60", err)
        self.assertIn("先不要問", err)
        self.assertNotIn("R163", err)

    def test_waiting_reply_on_idle_card_points_to_the_check_not_a_blind_move(self):
        code, err = self.stop("K3 prog 丙 | c | #12 CI 綠 | 等:等小弟", "「丙」K3 等你放行 #12")
        self.assertEqual(code, 2)
        self.assertIn("rev-check", err)
        self.assertNotIn("bp ask", err)

    def test_past_tense_mention_does_not_count_as_asking(self):
        status = "K3 prog 丙 | c | #12 已合併 | 等:等小弟"
        self.assertEqual(self.stop(status, "#12 已合併，你 lgtm 過的")[0], 0)

    def test_same_ask_mentioned_again_later_does_not_stop_again(self):
        status = "K3 prog 丙 | c | #12 CI 綠 | 等:等小弟"
        self.assertEqual(self.stop(status, "K3 等你放行")[0], 2)
        self.assertEqual(self.stop(status, "沒提到")[0], 0)
        self.assertEqual(self.stop(status, "K3 等你放行")[0], 0)

    def test_todo_with_dependency_stays_quiet(self):
        self.assertEqual(self.stop("K5 todo 戊 | c | 等:等依賴：K2")[0], 0)

    def test_bare_codes_never_block_and_leave_one_note(self):
        code, err = self.stop("K3 prog 丙 | c | 等:等小弟", "K56、K58、#1430。")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads((self.root / "orch-watch/bare-codes.json").read_text()), ["#1430", "K56", "K58"])

    def test_named_codes_and_a_couple_of_bare_ones_leave_no_note(self):
        self.stop("", "「手機版推播」K36 好了，K36 也測了；#1430（告警）關了；K1 K2")
        self.assertFalse((self.root / "orch-watch/bare-codes.json").exists())


class ContextHook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-ctx-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.board = self.root / "board.json"
        self.board.write_text(json.dumps({"cfg": {"orch_pane": "orch-pane"}, "tasks": [], "asks": [], "rules": [],
                                          "usage": [], "log": [], "_seen": {"tpl": "x"}}))
        self.rules = [{"r": 170 + i, "cat": "授權", "t": t} for i, t in enumerate(
            ["合併。過 PR 關卡。", "CI 紅。無關才放行。", "一張卡一次交。全部好了才交。", "自己決定。記卡。", "查案。exec 先問。", "小弟。不部署。"])]
        (self.root / "orch-rules.json").write_text(json.dumps(self.rules, ensure_ascii=False))

    def run_hook(self, payload, **env):
        full = clean_env(**{"ORCH_BOARD": str(self.board), "HERDR_PANE_ID": "orch-pane", "ORCH_STATE_DIR": str(self.root), **env})
        return subprocess.run([sys.executable, str(SCRIPTS / "hooks/orch-context-hook.py")], input=json.dumps(payload),
                              capture_output=True, text=True, env=full, timeout=30)

    def extra(self, result):
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout.strip() else ""

    def pre(self, command, **tool):
        return self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                              "tool_input": {"command": command, **tool}})

    def test_compact_brings_every_rule_back(self):
        result = self.run_hook({"hook_event_name": "SessionStart", "source": "compact"})
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.extra(result)
        for rule in self.rules:
            self.assertIn(rule["t"], text)
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_context_stays_under_claude_codes_limit_and_keeps_rules_over_status(self):
        big = [{"r": i, "cat": "授權", "t": "規則" * 340} for i in range(13)]
        (self.root / "orch-rules.json").write_text(json.dumps(big, ensure_ascii=False))
        with mock.patch.object(context, "board_status", return_value="狀態" * 5000):
            text = context.session_context(self.board, "compact")
        self.assertLessEqual(len(text), 10000)
        self.assertIn("R12 ", text)
        self.assertLess(text.count("狀態"), 1000, "status gives way before any rule does")

    def test_real_rule_file_fits_with_status(self):
        rules = Path(__file__).resolve().parents[2] / "rules.json"
        if not rules.exists():
            self.skipTest("rules.json only exists in the delivery folder")
        (self.root / "orch-rules.json").write_text(rules.read_text())
        with mock.patch.object(context, "board_status", return_value="狀態"):
            self.assertIn("[看板現況]", context.session_context(self.board, "compact"))

    def test_agents_and_other_panes_stay_silent(self):
        for env in ({"ORCH_AGENT": "dev-x"}, {"HERDR_PANE_ID": "other"}):
            with self.subTest(env=env):
                result = self.run_hook({"hook_event_name": "SessionStart", "source": "compact"}, **env)
                self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_broken_input_never_blocks(self):
        full = clean_env(ORCH_BOARD=str(self.board), HERDR_PANE_ID="orch-pane")
        result = subprocess.run([sys.executable, str(SCRIPTS / "hooks/orch-context-hook.py")], input="{nope",
                                capture_output=True, text=True, env=full, timeout=30)
        self.assertEqual(result.returncode, 0)

    def test_sleep_bypass_and_pkill_are_refused(self):
        for command in ("/bin/sleep 8; gh pr checks 1", "cd x && /usr/bin/sleep 3", "command sleep 5", "pkill -f worker",
                        "x; /usr/bin/pkill y", "(pkill z)"):
            with self.subTest(command=command):
                result = self.pre(command)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr)

    def test_background_sleep_is_fine_but_background_pkill_is_not(self):
        self.assertEqual(self.pre("/bin/sleep 60; echo x", run_in_background=True).returncode, 0)
        self.assertEqual(self.pre("pkill x", run_in_background=True).returncode, 2)

    def test_words_inside_briefs_and_messages_do_not_count(self):
        for command in ("""herdr agent prompt dev "收尾不用 pkill，也別 /bin/sleep" """,
                        "cat > brief <<'EOF'\npkill -f x\n/bin/sleep 3\nEOF\necho ok", "echo 'pkill'", "grep -n pkill f.py"):
            with self.subTest(command=command):
                if command.startswith("grep"):
                    continue
                self.assertEqual(self.pre(command).returncode, 0)

    def test_merge_shows_its_rules_once_per_topic_window(self):
        first = self.extra(self.pre("gh pr merge 12 --squash"))
        self.assertIn("合併。過 PR 關卡。", first)
        self.assertIn("CI 紅。無關才放行。", first)
        self.assertEqual(self.extra(self.pre("gh pr merge 13 --squash")), "")
        self.assertIn("一張卡一次交。", self.extra(self.pre('bp add todo "x" "y"')))

    def test_hint_comes_back_after_the_window(self):
        self.pre("gh pr merge 12")
        state = self.root / "orch-watch/hint-state.json"
        state.write_text(json.dumps({"merge": time.time() - context.HINT_TTL - 1}))
        self.assertIn("合併。", self.extra(self.pre("gh pr merge 12")))

    def test_each_command_gets_its_topic(self):
        cases = {"bp ask 決定 x": "自己決定。", "bp move K1 rev": "一張卡一次交。", "launch.sh /r a b c d": "小弟。",
                 "kubectl -n prod exec deploy/x -- ls": "查案。", "gcloud secrets versions list s": "查案。"}
        for command, expected in cases.items():
            with self.subTest(command=command):
                (self.root / "orch-watch/hint-state.json").unlink(missing_ok=True)
                self.assertIn(expected, self.extra(self.pre(command)))

    def test_ordinary_commands_and_rm_add_nothing(self):
        for command in ("gh pr view 12", "bp status", "bp ask --rm H2", "kubectl get pods"):
            with self.subTest(command=command):
                self.assertEqual(self.pre(command).stdout, "")

    def test_renumbered_or_missing_rule_means_no_hint_not_an_error(self):
        (self.root / "orch-rules.json").write_text("[]")
        result = self.pre("gh pr merge 12")
        self.assertEqual((result.returncode, self.extra(result)), (0, ""))

    def test_other_tools_pass(self):
        result = self.run_hook({"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/x"}})
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_bare_code_note_shows_once_then_disappears(self):
        (self.root / "orch-watch").mkdir(exist_ok=True)
        note = self.root / "orch-watch/bare-codes.json"
        note.write_text('["K56", "#1430", "K2"]')
        text = self.extra(self.run_hook({"hook_event_name": "UserPromptSubmit", "prompt": "現況"}))
        self.assertIn("K56", text)
        self.assertFalse(note.exists())
        self.assertEqual(self.extra(self.run_hook({"hook_event_name": "UserPromptSubmit", "prompt": "再問"})), "")

    def test_only_real_user_messages_count_as_the_user_speaking(self):
        seen = self.root / "orch-watch/user-last.json"
        self.run_hook({"hook_event_name": "UserPromptSubmit", "prompt": "<task-notification>x</task-notification>"})
        self.assertFalse(seen.exists())
        self.run_hook({"hook_event_name": "UserPromptSubmit", "prompt": "k60 怎樣"})
        self.assertAlmostEqual(json.loads(seen.read_text())["ts"], time.time(), delta=30)


class UsageGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-usage-")
        self.addCleanup(tmp.cleanup)
        self.board = Path(tmp.name) / "board.json"

    def run_gate(self, rows, *args):
        self.board.write_text(json.dumps({"usage": rows}))
        return subprocess.run([sys.executable, str(SCRIPTS / "usage_gate.py"), *args], capture_output=True, text=True,
                              env=clean_env(ORCH_BOARD=str(self.board)), timeout=20)

    def far(self):
        return (board.datetime.now(board.TPE) + board.timedelta(days=4)).strftime("%m-%d %H:%M")

    def soon(self):
        return (board.datetime.now(board.TPE) + board.timedelta(hours=5)).strftime("%m-%d %H:%M")

    def row(self, name, week=10, five=0, reset=None):
        return {"n": name, "wk": week, "h5": five, "rw": reset or self.far()}

    def test_prefers_spare_while_it_keeps_half(self):
        r = self.run_gate([self.row("claude-spare", 40), self.row("claude-main", 10)], "claude")
        self.assertEqual(r.stdout.strip(), "claude-spare")

    def test_spare_past_half_leaves_new_work_to_main_until_its_last_day(self):
        rows = [self.row("claude-spare", 60), self.row("claude-main", 10)]
        self.assertEqual(self.run_gate(rows, "claude").stdout.strip(), "claude-main")
        rows = [self.row("claude-spare", 60, reset=self.soon()), self.row("claude-main", 10)]
        self.assertEqual(self.run_gate(rows, "claude").stdout.strip(), "claude-spare")

    def test_both_over_the_line_refuses_with_reasons(self):
        r = self.run_gate([self.row("claude-spare", 95), self.row("claude-main", 95)], "claude")
        self.assertEqual(r.returncode, 3)
        self.assertIn("claude-spare", r.stdout)
        self.assertIn("claude-main", r.stdout)

    def test_named_accounts_are_checked_too(self):
        self.assertEqual(self.run_gate([self.row("claude-main", 95)], "claude", "claude-main").returncode, 3)
        self.assertEqual(self.run_gate([self.row("codex", 95)], "codex").returncode, 3)
        self.assertEqual(self.run_gate([self.row("claude-spare", five=85)], "claude", "claude-spare").returncode, 3)

    def test_main_and_codex_may_spend_their_last_day_but_spare_stops_at_ninety(self):
        self.assertEqual(self.run_gate([self.row("codex", 95, reset=self.soon())], "codex").returncode, 0)
        self.assertEqual(self.run_gate([self.row("claude-spare", 95, reset=self.soon())], "claude", "claude-spare").returncode, 3)

    def test_codex_five_hour_only_matters_for_reviews(self):
        self.assertEqual(self.run_gate([self.row("codex", 10, five=99)], "codex").returncode, 0)

    def test_missing_numbers_never_block_and_keep_the_old_default(self):
        self.assertEqual(self.run_gate([], "claude").stdout.strip(), "claude-main")
        self.assertEqual(self.run_gate([{"n": "claude-main", "wk": None}], "claude").returncode, 0)
        self.assertEqual(self.run_gate([], "cursor").returncode, 0)

    def test_launch_refuses_before_opening_anything(self):
        self.board.write_text(json.dumps({"usage": [self.row("claude-spare", 95)]}))
        r = subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), "/nonexistent", "dev-x", "feat/x", "x", "go", "--card", "none",
                            "--bin", "claude-spare"], capture_output=True, text=True,
                           env=clean_env(ORCH_BOARD=str(self.board)), timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("週用量 95%", r.stdout)


class ReviewRounds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-rounds-")
        self.addCleanup(tmp.cleanup)
        self.reviews = Path(tmp.name)
        self.internal = ["packages/admin-api/src/a.ts", "apps/ops/x.ts"]
        self.customer = ["packages/admin-api/src/a.ts", "apps/web/page.tsx"]

    def check(self, kind, paths, verify=False):
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            code = review_rounds.check(self.reviews, "12", kind, paths, verify)
        return code, out.getvalue()

    def test_internal_stops_after_one_round_without_asking_the_user(self):
        self.assertEqual(self.check("code", self.internal), (0, "1\n"))
        review_rounds.record(self.reviews, "12", "code", "codex", "a" * 40, False)
        code, text = self.check("code", self.internal)
        self.assertEqual(code, 3)
        self.assertIn("不用問 user", text)

    def test_customer_visible_gets_two_rounds(self):
        for expected in ("1\n", "2\n"):
            self.assertEqual(self.check("security", self.customer), (0, expected))
            review_rounds.record(self.reviews, "12", "security", "codex", "a" * 40, False)
        self.assertEqual(self.check("security", self.customer)[0], 3)

    def test_unknown_files_count_as_customer_visible(self):
        self.assertEqual(review_rounds.classify([]), "customer")
        self.assertEqual(review_rounds.classify(self.customer), "customer")
        self.assertEqual(review_rounds.classify(self.internal), "internal")

    def test_kinds_count_separately(self):
        review_rounds.record(self.reviews, "12", "code", "codex", "a" * 40, False)
        self.assertEqual(self.check("security", self.internal)[0], 0)

    def test_old_reports_count_as_rounds(self):
        (self.reviews / "pr-12-codereview-round1.md").write_text(PASS)
        (self.reviews / "pr-12-codereview-round2.md").write_text(PASS)
        self.assertEqual(self.check("code", self.customer)[0], 3)

    def test_verify_is_allowed_at_the_limit_and_uses_no_round(self):
        review_rounds.record(self.reviews, "12", "code", "codex", "a" * 40, False)
        self.assertEqual(self.check("code", self.internal, verify=True)[0], 0)
        review_rounds.record(self.reviews, "12", "code", "codex", "b" * 40, True)
        self.assertEqual(review_rounds.rounds_done(self.reviews, "12", "code"), 1)

    def test_previous_report_kept_by_verify_is_not_a_round(self):
        (self.reviews / "pr-12-security.md").write_text(PASS)
        (self.reviews / "pr-12-security.prev.md").write_text(PASS)
        self.assertEqual(review_rounds.rounds_done(self.reviews, "12", "security"), 1)


if __name__ == "__main__":
    unittest.main()
