"""The Stop hook blocks only for action, stranded cards wake orch, the delivery gate, resources, metrics.

Disposable boards only; gh is a stub on PATH. ORCH_EVENTS, ORCH_AGENT and ORCH_CARD never come from the pane running the tests.
"""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def board_source():
    """board.py is a shell that runs core/board/*.py in its namespace: a source scan must read the shell and every part."""
    parts = sorted((SCRIPTS.parent / "core/board").glob("*.py"))
    assert parts, "core/board/*.py not found"
    return "".join(p.read_text(encoding="utf-8") for p in [SCRIPTS / "board.py", *parts])
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import rev_gate  # noqa: E402
import stop_metrics  # noqa: E402


def load_hook(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / "hooks" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = load_hook("board-watch-stop-guard")
context = load_hook("orch-context-hook")
HEAD = "a" * 40
OTHER = "b" * 40
GREEN = [{"status": "COMPLETED", "conclusion": "SUCCESS", "name": "test"}]


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="k411t-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "board.json"
        self.events = self.base / "events.jsonl"
        self.events.write_text("")
        self.root = self.base / "main"
        (self.root / ".orch/reviews").mkdir(parents=True)
        self.reviews = self.root / ".orch/reviews"
        self.fake_agents = self.base / "agents.json"
        self.fake_agents.write_text(json.dumps({"result": {"agents": []}}))
        env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(self.base / "state"), "ORCH_BOARD": str(self.path), "ORCH_EVENTS": str(self.events),
            "ORCH_FAKE_AGENTS": str(self.fake_agents), "ORCH_FAKE_HERDR": str(self.base), "ORCH_CARD": "",
            "HERDR_PANE_ID": "orch-pane",  # orch's own pane: no ORCH_AGENT at all, the pane cfg.orch_pane names
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)

    def write(self, tasks, **extra):
        data = board.normalize({"v": 4, "repo": "acme/app", "tasks": tasks,
                                "cfg": {"repo_dir": str(self.root), "events": str(self.events), "orch_pane": "orch-pane"},
                                **extra})
        self.path.write_text(json.dumps(data))
        return data

    def bp(self, *args, gh=None):
        stubs = self.base / "stubs"
        stubs.mkdir(exist_ok=True)
        answer = self.base / "gh.json"
        answer.write_text(json.dumps(gh) if gh is not None else "")
        (stubs / "gh").write_text(f'#!/bin/sh\n[ -s "{answer}" ] || exit 1\ncat "{answer}"\n')
        (stubs / "gh").chmod(0o755)
        env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.path), "--out", str(self.base / "o.html"), *args],
                              capture_output=True, text=True, env=env, timeout=120, check=False)

    def review(self, name, verdict="結論：通過", head=HEAD):
        (self.reviews / name).write_text(f"{verdict}\n說明\n" + (f"受審 head：{head}\n" if head else ""))


class StopHook(Case):
    STATUS = "K1 prog 甲 | c | 等:orch 處理：停了沒回報"

    def test_idle_worker_does_not_block(self):
        board_data = {"tasks": [{"k": 1, "ev": {"kind": "idle-unreported", "ts": "2026-11-06T10:00:00+08:00"}}]}
        self.assertEqual(guard.pending_work(self.STATUS, "", {}, guard.quiet_cards(board_data)), "")

    def test_a_real_question_still_blocks(self):
        board_data = {"tasks": [{"k": 1, "ev": {"kind": "question", "ts": "2026-11-06T10:00:00+08:00"}}]}
        self.assertIn("K1", guard.pending_work(self.STATUS, "", {}, guard.quiet_cards(board_data)))

    def test_wait_orch_wrote_after_the_event_does_not_block(self):
        card = {"k": 1, "wait": "等 3090 跑完", "note_at": "2026-11-06T11:00:00+08:00", "ev": {"kind": "question", "ts": "2026-11-06T10:00:00+08:00"}}
        self.assertEqual(guard.quiet_cards({"tasks": [card]}), {"K1"})

    def test_wait_written_before_a_newer_event_still_blocks(self):
        card = {"k": 1, "wait": "舊的", "note_at": "2026-11-06T09:00:00+08:00", "ev": {"kind": "question", "ts": "2026-11-06T10:00:00+08:00"}}
        self.assertEqual(guard.quiet_cards({"tasks": [card]}), set())

    def test_written_dependency_does_not_block_a_todo(self):
        status = "K2 todo 乙 | c | 等:尚未開始"
        self.assertEqual(guard.pending_work(status, "", {}, guard.quiet_cards({"tasks": [{"k": 2, "dep": "等 K1"}]})), "")

    def test_same_event_does_not_block_twice_even_after_going_away(self):
        seen = {}
        self.assertTrue(guard.pending_work(self.STATUS, "", seen))
        self.assertEqual(guard.pending_work("K1 prog 甲 | c | 等:等小弟", "", seen), "")
        self.assertEqual(guard.pending_work(self.STATUS, "", seen), "")

    def test_premature_ask_of_the_user_still_blocks(self):
        status = "K3 prog 丙 | c | dev-x（在跑） | 等:等小弟"
        self.assertIn("先不要問", guard.pending_work(status, "K3 等你決定", {}))

    def test_message_does_not_forbid_a_visible_reply(self):
        message = guard.pending_work(self.STATUS, "", {})
        self.assertNotIn("不要回文字", message)
        self.assertNotIn("不用回文字", board_source())

    def test_only_waiting_means_exit_zero_through_main(self):
        self.write([{"k": 1, "s": "prog", "t": "甲", "d": "x", "who": "c", "wait": "等 3090", "note_at": "2026-11-06T11:00:00+08:00",
                     "ev": {"kind": "idle-unreported", "ts": "2026-11-06T10:00:00+08:00"}}])
        watch = self.base / "orch-watch"
        watch.mkdir()
        self.assertEqual(guard.work_message(self.path, ""), "")

    def test_block_is_logged_for_metrics_and_still_prints(self):
        (self.base / "orch-watch").mkdir()
        self.assertEqual(guard.block(self.path, {"transcript_path": "/t.jsonl"}, "等 orch 處理：K1"), 2)
        row = json.loads((self.base / "orch-watch/stop-log.jsonl").read_text())
        self.assertEqual(row["transcript"], "/t.jsonl")


class Stranded(Case):
    def card(self, **extra):
        return dict({"k": 5, "s": "prog", "t": "沒人卡", "d": "x", "who": "c", "a": "dev-x",
                     "ev": {"kind": "done", "summary": "做完第一輪", "ts": "2026-11-06T10:00:00+08:00"}}, **extra)

    def run_wake(self, data, live=None, elapsed=16 * 60):
        wake = []
        board.stranded_wake(data, live or {}, wake)
        for row in data["_seen"]["stranded"].values():
            row["since"] -= elapsed
        wake2 = []
        board.stranded_wake(data, live or {}, wake2)
        return wake + wake2

    def test_wakes_once_with_card_and_last_action(self):
        data = self.write([self.card()])
        wake = self.run_wake(data)
        self.assertEqual(len(wake), 1)
        self.assertEqual(wake[0][0], "now")
        self.assertIn("K5", wake[0][1])
        self.assertIn("做完第一輪", wake[0][1])
        again = []
        board.stranded_wake(data, {}, again)
        self.assertEqual(again, [])

    def test_quiet_for_less_than_fifteen_minutes(self):
        self.assertEqual(self.run_wake(self.write([self.card()]), elapsed=14 * 60), [])

    def test_working_or_background_worker_is_not_stranded(self):
        for a in ({"st": "working"}, {"st": "blocked"}, {"st": "idle", "bg": True}):
            self.assertEqual(self.run_wake(self.write([self.card()]), {"dev-x": a}), [], a)

    def test_waiting_on_user_or_another_card_is_not_stranded(self):
        cases = ({"after": "K9"}, {"dep": "等 K9"}, {"wait": "等 user 測登入"}, {"wait": "等 #12 合併"},
                 {"review_question": {"text": "q", "prs": []}})
        for extra in cases:
            self.assertEqual(self.run_wake(self.write([self.card(**extra)])), [], extra)

    def test_a_stale_note_that_waits_on_nobody_is_caught(self):
        self.assertEqual(len(self.run_wake(self.write([self.card(wait="dev-x 跑完整檢查")]))), 1)

    def test_only_cards_in_progress(self):
        for col in ("backlog", "todo", "rev", "done"):
            self.assertEqual(self.run_wake(self.write([self.card(s=col)])), [], col)

    def test_new_event_starts_a_new_situation(self):
        data = self.write([self.card()])
        self.assertEqual(len(self.run_wake(data)), 1)
        data["tasks"][0]["ev"]["ts"] = "2026-11-06T12:00:00+08:00"
        self.assertEqual(len(self.run_wake(data)), 1)

    def test_real_tick_queues_the_wake(self):
        self.write([self.card()], _seen={"tpl": "x", "usage_at": time.time(),
                                         "stranded": {"5": {"since": time.time() - 3600, "sig": "2026-11-06T10:00:00+08:00|None"}}})
        r = self.bp("tick", "--events-only")
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        r = self.bp("tick")
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertTrue(json.loads(self.path.read_text())["_seen"]["stranded"]["5"]["told"])


class Resources(Case):
    def home(self):
        home = self.base / "home"
        if home.exists():
            return home
        (home / ".config/acme").mkdir(parents=True)
        (home / ".config/acme/grafana-token").write_text("SECRET-VALUE")
        (home / ".config/acme/.hidden").write_text("x")
        (home / ".ssh").mkdir()
        (home / ".ssh/config").write_text("Host acme-a\n  IdentityFile ~/.ssh/SECRET-KEY\nHost *\n  User SECRET-USER\nhost b1 b2\n")
        (home / ".config/gh").mkdir()
        (home / ".config/gh/hosts.yml").write_text("oauth_token: SECRET-VALUE")
        return home

    def test_lists_names_and_never_contents(self):
        with patch.dict(os.environ, {"HOME": str(self.home())}):
            text = context.resources()
        for name in ("grafana-token", "acme-a", "b1", "b2", "gh"):
            self.assertIn(name, text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn(".hidden", text)
        self.assertNotIn("*", text)

    def test_nothing_on_hand_is_empty(self):
        with patch.dict(os.environ, {"HOME": str(self.base / "nobody")}):
            self.assertEqual(context.resources(), "")

    def test_session_start_carries_it_and_stays_under_the_cap(self):
        (self.base / "orch-rules.json").write_text(json.dumps([{"r": 1, "cat": "x", "t": "規" * 9000}]))
        self.write([])
        with patch.dict(os.environ, {"HOME": str(self.home())}), patch.object(context, "board_status", lambda b: "看板"):
            text = context.session_context(self.path, "開工")
        self.assertLessEqual(len(text), context.CONTEXT_CAP)
        self.write([])
        (self.base / "orch-rules.json").write_text(json.dumps([{"r": 1, "cat": "x", "t": "規則"}]))
        with patch.dict(os.environ, {"HOME": str(self.home())}), patch.object(context, "board_status", lambda b: "看板"):
            self.assertIn("acme-a", context.session_context(self.path, "開工"))


class DeliveryGate(Case):
    OPEN = {"state": "OPEN", "isDraft": False, "headRefOid": HEAD, "statusCheckRollup": GREEN}

    def card(self, **extra):
        return dict({"k": 7, "s": "prog", "t": "Relay 部署", "d": "x", "who": "c", "rest": "無", "l": "https://github.com/acme/relay/pull/9"}, **extra)

    def move(self, *args, gh=None):
        return self.bp("move", "K7", "rev", *args, gh=gh)

    def test_other_repo_pr_with_passing_review_of_its_head_goes_through(self):
        self.review("relay-pr-9-security.md")
        self.write([self.card()])
        r = self.move(gh=self.OPEN)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_other_repo_pr_without_review_warns_and_says_where(self):
        self.write([self.card()])
        r = self.move(gh=self.OPEN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("relay-pr-9-security", r.stderr)

    def test_other_repo_pr_that_cannot_be_found_still_refuses(self):
        self.write([self.card()])
        r = self.move(gh=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("查不到", r.stderr)

    def test_failed_review_is_refused(self):
        self.review("relay-pr-9-security.md", verdict="結論：不通過")
        self.write([self.card()])
        self.assertIn("不是通過", self.move(gh=self.OPEN).stderr)

    def test_head_moved_after_review_is_refused(self):
        self.review("relay-pr-9-security.md", head=OTHER)
        self.write([self.card()])
        self.assertIn("重審", self.move(gh=self.OPEN).stderr)

    def test_review_without_a_head_is_refused(self):
        self.review("relay-pr-9-security.md", head=None)
        self.write([self.card()])
        self.assertIn("沒記受審 head", self.move(gh=self.OPEN).stderr)

    def test_red_running_and_missing_ci_are_refused(self):
        self.review("relay-pr-9-security.md")
        self.write([self.card()])
        red = dict(self.OPEN, statusCheckRollup=[{"status": "COMPLETED", "conclusion": "FAILURE", "name": "build"}])
        running = dict(self.OPEN, statusCheckRollup=[{"status": "IN_PROGRESS", "name": "build"}])
        self.assertIn("CI 紅：build", self.move(gh=red).stderr)
        self.assertIn("CI 跑中", self.move(gh=running).stderr)
        self.assertIn("沒有 CI", self.move(gh=dict(self.OPEN, statusCheckRollup=[])).stderr)

    def test_github_unreachable_refuses(self):
        self.review("relay-pr-9-security.md")
        self.write([self.card()])
        self.assertIn("查不到", self.move(gh=None).stderr)

    def test_user_action_still_says_what_is_missing(self):
        self.write([self.card()])
        r = self.move("--user-action", "去測登入", gh=self.OPEN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("安全審查", r.stderr)

    def test_board_repo_pr_on_an_old_head_warns_even_with_user_action(self):
        # User 11-09: a review missing or on an old head is orch's call; the move goes ahead and says so.
        self.review("pr-12-security.md", head=OTHER)
        self.review("pr-12-codereview-round1.md", head=None)
        self.write([{"k": 7, "s": "prog", "t": "修 bug", "d": "x", "who": "c", "rest": "無", "prs": [12], "prst": {"12": "open"},
                     "prci": {"12": "CI 綠"}, "prfacts": {"12": {"head": HEAD}}}])
        r = self.move("--user-action", "去試", gh=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("重審", r.stderr)

    def test_head_that_only_merged_main_counts_as_reviewed_like_the_merge_gate(self):
        self.review("pr-12-security.md", head=OTHER)
        with patch.object(rev_gate.pr_gate, "same_pr_content", return_value=True) as same:
            self.assertEqual(rev_gate.review_gap(str(self.reviews), "", 12, HEAD, "#12", root=str(self.root)), "")
        same.assert_called_once()
        with patch.object(rev_gate.pr_gate, "same_pr_content", return_value=False):
            self.assertIn("重審", rev_gate.review_gap(str(self.reviews), "", 12, HEAD, "#12", root=str(self.root)))

    def test_other_repo_head_change_is_strict_because_no_checkout_is_known(self):
        self.review("relay-pr-9-security.md", head=OTHER)
        with patch.object(rev_gate.pr_gate, "same_pr_content", side_effect=AssertionError("must not run")):
            self.assertIn("重審", rev_gate.review_gap(str(self.reviews), "relay-", 9, HEAD, "x"))

    def test_only_the_title_makes_a_ui_card(self):
        self.assertEqual(rev_gate.ui_gap({"k": 1, "t": "CI 優化", "d": "web 瘦身等前端重構後處理"}), "")
        self.assertIn("親測", rev_gate.ui_gap({"k": 1, "t": "手機版推播", "d": "x"}))

    def test_github_read_error_refuses_instead_of_skipping(self):
        self.write([{"k": 7, "s": "prog", "t": "修 bug", "d": "x", "who": "c", "rest": "無", "prs": [12], "prst": {"12": "open"}, "prci": {"12": "CI 綠"}}],
                   sources={"github": {"error": "讀取失敗"}})
        self.assertIn("讀不到", self.move(gh=None).stderr)

    def test_merged_other_repo_pr_needs_nothing_more(self):
        self.write([self.card()])
        self.assertEqual(self.move("--user-action", "看結果", gh=dict(self.OPEN, state="MERGED")).returncode, 0)

    def test_board_repo_link_is_not_treated_as_another_repo(self):
        self.assertEqual(rev_gate.other_repo_prs({"l": "https://github.com/acme/app/pull/1"}, "acme/app"), [])

    def test_xprs_field_lists_more_prs_and_a_prefix_per_repo(self):
        found = rev_gate.other_repo_prs({"l": "https://github.com/acme/relay/pull/9", "xprs": "acme/relay#9,acme/login#5"}, "acme/app")
        self.assertEqual(found, [("acme/relay", 9), ("acme/login", 5)])

    def test_ui_card_without_a_hands_on_test_warns(self):
        self.write([{"k": 7, "s": "prog", "t": "管理頁改版", "d": "x", "who": "c", "rest": "無", "l": "https://example.test/r"}])
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('tested="做了什麼"', r.stderr)
        self.write([{"k": 7, "s": "prog", "t": "管理頁改版", "d": "x", "who": "c", "rest": "無", "l": "https://example.test/r",
                     "tested": "手機與桌面都點過一輪"}])
        r = self.move()
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("tested", r.stderr)

    def test_an_unfinished_series_warns_and_user_action_skips_it(self):
        # orch once asked the user to merge a PR while the same series still had three items to do: now a warning.
        self.write([{"k": 7, "s": "prog", "t": "降低花費", "d": "x", "who": "c", "l": "https://example.test/r"}])
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rest=無", r.stderr)
        self.write([{"k": 7, "s": "prog", "t": "降低花費", "d": "x", "who": "c", "l": "https://example.test/r",
                     "rest": "略過重複 alert"}])
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("同系列還沒做完：略過重複 alert", r.stderr)
        self.write([{"k": 7, "s": "prog", "t": "降低花費", "d": "x", "who": "c", "l": "https://example.test/r",
                     "rest": "略過重複 alert"}])
        r = self.move("--user-action", "去看")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("同系列", r.stderr)  # --user-action never stops on the series

    def test_tested_is_a_known_field_and_check_stays_quiet(self):
        self.write([{"k": 7, "s": "prog", "t": "甲", "d": "x", "who": "c", "tested": "t", "xprs": "a/b#1", "new_scope": "n"}])
        self.assertFalse([x for x in board.check(board.load(str(self.path)), None, None) if "不認得" in x])

    def test_tick_quick_look_never_calls_github(self):
        with patch.object(rev_gate, "other_repo_gaps", side_effect=AssertionError("called gh")):
            self.assertEqual(board.rev_blockers({"_live": {}}, self.card(), pr_checks=False), [])

    def test_other_repo_pr_open_event_is_remembered_for_the_gate(self):
        repo = self.base / "relay"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        # The SSH form, split so the de-identification scan does not read it as an email address.
        subprocess.run(["git", "remote", "add", "origin", "git" + "@github.com:acme/relay.git"], cwd=repo, check=True)
        t = {"k": 1}
        board.remember_other_repo_pr(t, {"cwd": str(repo)}, 9)
        board.remember_other_repo_pr(t, {"cwd": str(repo)}, 9)
        self.assertEqual(t["xprs"], "acme/relay#9")


class NewScope(Case):
    def test_check_no_longer_complains(self):
        self.write([])
        r = self.bp("add", "todo", "全新的事", "一句話", "--new-scope", "和別的無關", "--dep", "沒有依賴")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = board.load(str(self.path))
        self.assertTrue(any(t.get("new_scope") == "和別的無關" for t in d["tasks"]))
        self.assertFalse([x for x in board.check(d, None, None) if "new_scope" in x or "不認得" in x])


class Metrics(Case):
    def transcript(self, rows):
        path = self.base / "t.jsonl"
        path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
        return str(path)

    @staticmethod
    def at(epoch):
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(epoch))

    def test_counts_blocks_and_who_acted(self):
        now = time.time()
        t1, t2, t3 = now - 500, now - 300, now - 100
        transcript = self.transcript([
            {"type": "user", "isMeta": True, "timestamp": self.at(t1 + 1), "message": {"content": "hook feedback"}},
            {"type": "assistant", "timestamp": self.at(t1 + 2), "message": {"content": [{"type": "text"}]}},
            {"type": "assistant", "timestamp": self.at(t1 + 3), "message": {"content": [{"type": "tool_use"}]}},
            {"type": "user", "timestamp": self.at(t1 + 4), "message": {"content": [{"type": "tool_result"}]}},
            {"type": "assistant", "timestamp": self.at(t2 + 1), "message": {"content": [{"type": "text"}]}},
            {"type": "user", "timestamp": self.at(t2 + 2), "message": {"content": "真的提問"}},
            {"type": "assistant", "timestamp": self.at(t3 + 1), "message": {"content": [{"type": "text"}]}},
        ])
        log = self.base / "stop-log.jsonl"
        log.write_text("".join(json.dumps({"ts": t, "message": m, "transcript": transcript}) + "\n"
                               for t, m in ((now - 90000, "太舊"), (t1, "等 orch 處理：K1"), (t2, "Todo 未派：K2"), (t3, "等 orch 處理：K3"))))
        text = stop_metrics.report(str(log), 24, now)
        self.assertIn("擋了 3 次", text)
        self.assertIn("有動作 1 次", text)
        self.assertIn("沒動作 2 次", text)
        self.assertIn("33%", text)
        self.assertIn("等 orch 處理：2 次", text)

    def test_missing_transcript_is_unknown_not_zero(self):
        now = time.time()
        log = self.base / "stop-log.jsonl"
        log.write_text(json.dumps({"ts": now - 10, "message": "x", "transcript": "/nope.jsonl"}) + "\n")
        text = stop_metrics.report(str(log), 24, now)
        self.assertIn("看不出來 1 次", text)
        self.assertIn("無法計算", text)

    def test_no_log_yet(self):
        self.assertIn("擋了 0 次", stop_metrics.report(str(self.base / "none"), 24, time.time()))

    def test_cli(self):
        self.write([])
        r = self.bp("metrics", "--hours", "48")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("過去 48 小時", r.stdout)


class NoLeak(Case):
    def test_full_suite_points_events_at_a_temp_file(self):
        self.assertEqual(os.environ["ORCH_EVENTS"], str(self.events))
        self.assertNotIn("ORCH_AGENT", os.environ)  # no real agent identity leaks in; the suite runs as orch's pane


if __name__ == "__main__":
    unittest.main()
