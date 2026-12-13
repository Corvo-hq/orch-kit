"""A card's state, its agents' tags and its line are computed, and every card fits the fixed shape."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

HOUR = 3600
REMOVED = ("筆電結果", "做到", "舊補充", "目前等", "依賴", "小弟")


def iso(ago=0):
    return board.datetime.fromtimestamp(time.time() - ago, board.TPE).isoformat()


def card(k=1, s="prog", **kw):
    return {"k": k, "s": s, "t": f"卡 {k}", "d": "說明", "at": "2026-01-01 10:00", **kw}


def view_of(d, t):
    return board.card_view(d, t, board.card_facts(d, t))


def state(tasks, live=None, asks=None):
    return board.normalize({"tasks": tasks, "log": [], "asks": asks or [], "_live": live or {}}, [])


class StateTests(unittest.TestCase):
    def status(self, t, live=None, others=(), asks=None):
        d = state([t, *others], live, asks)
        return board.card_status(d, t)

    def test_a_working_agent_means_running(self):
        t = card(a="dev-a,dev-b")
        live = {"dev-a": {"st": "idle"}, "dev-b": {"st": "working"}}
        self.assertEqual(self.status(t, live), ("在跑", []))

    def test_running_outranks_a_question_for_the_user(self):
        t = card(a="dev-a")
        ask = {"h": 1, "k": "要你看", "t": "看這個", "card": "K1"}
        self.assertEqual(self.status(t, {"dev-a": {"st": "working"}}, asks=[ask])[0], "在跑")

    def test_an_ask_on_the_card_means_the_user_has_to_act(self):
        ask = {"h": 1, "k": "要你看", "t": "看這個", "card": "K1"}
        self.assertEqual(self.status(card(), asks=[ask])[0], "等你")

    def test_a_review_request_means_the_user_has_to_act(self):
        t = card(s="rev", review_question={"text": "這樣可以嗎"})
        self.assertEqual(self.status(t)[0], "等你")

    def test_an_open_pr_is_for_orch_to_confirm(self):
        t = card(prs=[5], prci={"5": "CI 綠"})
        self.assertEqual(self.status(t)[0], "等 orch")

    def test_an_unanswered_blocked_report_is_for_orch(self):
        t = card(a="dev-a", ev={"kind": "blocked", "summary": "卡了", "ts": iso()})
        self.assertEqual(self.status(t, {"dev-a": {"st": "idle"}})[0], "等 orch")

    def test_a_herdr_blocked_agent_is_for_orch(self):
        self.assertEqual(self.status(card(a="dev-a"), {"dev-a": {"st": "blocked"}})[0], "等 orch")

    def test_dep_on_an_unfinished_card_shows_its_number(self):
        other = card(k=7, s="prog")
        d = state([card(s="todo", dep="等 K7 上線"), other])
        t = d["tasks"][0]
        self.assertEqual(board.card_status(d, t), ("等別的卡", [7]))
        self.assertEqual(view_of(d, t)["status_text"], "等別的卡 K7")

    def test_a_card_number_right_after_chinese_counts(self):
        d = state([card(s="todo", dep="併K7"), card(k=7)])
        self.assertEqual(board.blocking_cards(d, d["tasks"][0]), [7])

    def test_dep_on_a_done_card_blocks_nothing(self):
        d = state([card(s="todo", dep="K7"), card(k=7, s="done")])
        self.assertEqual(board.card_status(d, d["tasks"][0]), ("沒人在做", []))

    def test_dep_on_a_merged_pr_blocks_nothing(self):
        d = state([card(s="todo", dep="#9"), card(k=7, prs=[9], prst={"9": "merged"})])
        self.assertEqual(board.blocking_cards(d, d["tasks"][0]), [])

    def test_free_text_dep_is_not_shown_as_waiting_on_a_card(self):
        self.assertEqual(self.status(card(s="todo", dep="等 user 回覆"))[0], "沒人在做")

    def test_prose_in_after_is_not_a_dependency(self):
        self.assertEqual(self.status(card(s="backlog", after="順便發現的問題"))[0], "沒人在做")

    def test_a_card_stacked_on_another_cards_pr_waits_for_it(self):
        d = state([card(s="todo", on=9), card(k=7, prs=[9])])
        self.assertEqual(board.card_status(d, d["tasks"][0]), ("等別的卡", [7]))

    def test_a_live_card_whose_dependency_cannot_be_named_goes_to_orch(self):
        self.assertEqual(self.status(card(after="順便發現的問題"))[0], "等 orch")

    def test_a_text_dependency_with_a_check_ahead_waits_for_the_date(self):
        due = board.datetime(2026, 11, 19, 9, 0, tzinfo=board.TPE).timestamp()
        d = state([card(after="用量 11-19 滿 14 天", next_check_ts=due)])
        t = d["tasks"][0]
        with mock.patch.object(board.time, "time", return_value=due - 7 * 24 * HOUR):
            self.assertEqual(board.card_status(d, t), ("等日期", []))
            self.assertEqual(view_of(d, t)["status_text"], "等日期 11-19")
        d = state([card(s="rev", after="等外部回覆", next_check_ts=time.time() + HOUR)])
        self.assertEqual(board.card_status(d, d["tasks"][0])[0], "等日期")

    def test_a_check_time_already_passed_goes_back_to_orch(self):
        d = state([card(after="等外部回覆", next_check_ts=time.time() - 1)])
        self.assertEqual(board.card_status(d, d["tasks"][0]), ("等 orch", []))
        self.assertEqual(view_of(d, d["tasks"][0])["status_text"], "等 orch")

    def test_a_check_time_does_not_hide_a_card_it_waits_on(self):
        d = state([card(after="K7", next_check_ts=time.time() + HOUR), card(k=7)])
        self.assertEqual(board.card_status(d, d["tasks"][0]), ("等別的卡", [7]))
        self.assertEqual(view_of(d, d["tasks"][0])["status_text"], "等別的卡 K7")

    def test_a_check_time_does_not_hide_orch_work(self):
        t = card(a="dev-a", after="等外部回覆", next_check_ts=time.time() + HOUR)
        self.assertEqual(self.status(t, {"dev-a": {"st": "blocked"}})[0], "等 orch")
        self.assertEqual(self.status(card(prs=[5], prci={"5": "CI 紅"}, next_check_ts=time.time() + HOUR))[0], "等 orch")

    def test_a_check_time_on_a_card_not_started_changes_nothing(self):
        self.assertEqual(self.status(card(s="todo", after="等外部回覆", next_check_ts=time.time() + HOUR))[0], "沒人在做")

    def test_nobody_on_it(self):
        self.assertEqual(self.status(card(a="dev-a"), {"dev-a": {"st": "idle"}})[0], "沒人在做")
        self.assertEqual(self.status(card(s="todo"))[0], "沒人在做")

    def test_a_done_card_has_no_state_even_with_a_working_agent_still_named(self):
        self.assertEqual(self.status(card(s="done", a="dev-a"), {"dev-a": {"st": "working"}}), ("", []))

    def test_every_unfinished_card_has_a_state(self):
        for s in ("backlog", "todo", "prog", "rev"):
            self.assertIn(self.status(card(s=s))[0], board.CARD_STATES)

    def test_the_states_are_exactly_these_six(self):
        self.assertEqual(set(board.CARD_STATES), {"在跑", "等 orch", "等你", "等別的卡", "等日期", "沒人在做"})

    def test_the_old_word_for_orch_is_gone_from_every_state(self):
        self.assertFalse([s for s in board.CARD_STATES if "等我" in s])


def tags(t, live=None, others=()):
    return [(x["tool"], x["st"], x["n"]) for x in board.card_agents(state([t, *others], live), t)]


class AgentTagTests(unittest.TestCase):
    def test_one_tag_per_agent_herdr_lists_with_its_herdr_state(self):
        t = card(a="dev-a,dev-b,dev-c,dev-d", tools={"dev-b": "claude-spare", "dev-c": "claude-main"})
        live = {"dev-a": {"st": "working", "kind": "codex"}, "dev-b": {"st": "done", "kind": "claude"},
                "dev-c": {"st": "idle", "kind": "claude"}, "dev-d": {"st": "blocked", "kind": "cursor"}}
        self.assertEqual(tags(t, live), [("cursor", "blocked", 1), ("codex", "working", 1), ("claude-spare", "done", 1),
                                         ("claude-main", "idle", 1)])

    def test_an_agent_herdr_does_not_list_shows_nothing(self):
        t = card(a="dev-a,dev-gone", tools={"dev-gone": "codex"})
        self.assertEqual(tags(t, {"dev-a": {"st": "idle", "kind": "agy"}}), [("agy", "idle", 1)])

    def test_same_tool_and_state_merge_and_keep_the_names(self):
        t = card(a="dev-a,dev-b,dev-c")
        live = {n: {"st": "working", "kind": "codex"} for n in ("dev-a", "dev-b")}
        live["dev-c"] = {"st": "idle", "kind": "codex"}
        shown = board.card_agents(state([t], live), t)
        self.assertEqual([(x["tool"], x["st"], x["n"]) for x in shown], [("codex", "working", 2), ("codex", "idle", 1)])
        self.assertEqual(shown[0]["names"], ["dev-a", "dev-b"])

    def test_an_unanswered_blocked_report_is_a_warning_even_when_herdr_says_idle(self):
        t = card(a="dev-a", ev={"kind": "blocked", "ts": iso()})
        self.assertEqual(tags(t, {"dev-a": {"st": "idle", "kind": "codex", "stage": "blocked"}}), [("codex", "blocked", 1)])
        t["ev"]["resolved_at"] = iso()
        self.assertEqual(tags(t, {"dev-a": {"st": "idle", "kind": "codex", "stage": "blocked"}}), [("codex", "idle", 1)])

    def test_an_unknown_herdr_state_is_shown_as_idle(self):
        self.assertEqual(tags(card(a="dev-a"), {"dev-a": {"st": "?", "kind": "agy"}}), [("agy", "idle", 1)])

    def test_recorded_at_launch_not_read_from_who(self):
        t = card(a="dev-a", who="codex", tools={"dev-a": "claude-spare"})
        self.assertEqual(tags(t, {"dev-a": {"st": "idle", "kind": "claude"}}), [("claude-spare", "idle", 1)])

    def test_live_kind_beats_the_record(self):
        t = card(a="dev-a", tools={"dev-a": "claude-spare"})
        self.assertEqual(tags(t, {"dev-a": {"st": "idle", "kind": "cursor"}}), [("cursor", "idle", 1)])

    def test_a_tool_outside_the_fixed_set_is_blank_never_who_or_a_name(self):
        t = card(a="dev-a,dev-b", who="codex", tools={"dev-a": "我（claude）"})
        live = {"dev-a": {"st": "idle", "kind": "claude"}, "dev-b": {"st": "idle", "kind": "pi"}}
        self.assertEqual(tags(t, live), [("", "idle", 2)])


class StatusWordsTests(unittest.TestCase):
    """The card says its state in words only when the tags cannot."""

    def text(self, t, live=None, others=(), asks=None):
        d = state([t, *others], live, asks)
        return view_of(d, d["tasks"][0])["status_text"]

    def test_running_is_the_spinner_not_words(self):
        self.assertEqual(self.text(card(a="dev-a"), {"dev-a": {"st": "working", "kind": "codex"}}), "")

    def test_an_agent_waiting_on_orch_is_the_warning_not_words(self):
        self.assertEqual(self.text(card(a="dev-a"), {"dev-a": {"st": "blocked", "kind": "codex"}}), "")

    def test_orch_work_no_agent_shows_is_in_words(self):
        self.assertEqual(self.text(card(prs=[5], prci={"5": "CI 紅"})), "等 orch")

    def test_states_that_are_not_about_agents_are_in_words(self):
        ask = {"h": 1, "k": "要你看", "t": "看", "card": "K1"}
        self.assertEqual(self.text(card(), asks=[ask]), "等你")
        self.assertEqual(self.text(card(s="todo", dep="K7"), others=[card(k=7)]), "等別的卡 K7")
        self.assertEqual(self.text(card(a="dev-a"), {"dev-a": {"st": "idle", "kind": "codex"}}), "沒人在做")

    def test_a_done_card_has_no_words_but_keeps_its_tags(self):
        d = state([card(s="done", a="dev-a")], {"dev-a": {"st": "done", "kind": "agy"}})
        shown = view_of(d, d["tasks"][0])
        self.assertEqual((shown["status_text"], [x["st"] for x in shown["agents"]]), ("", ["done"]))


class LineTests(unittest.TestCase):
    def test_30_full_width_is_the_limit(self):
        self.assertEqual(board.line_problem("字" * 30), "")
        self.assertIn("超過 30", board.line_problem("字" * 31))

    def test_half_width_counts_half(self):
        self.assertEqual(board.line_problem("a" * 60), "")
        self.assertIn("超過 30", board.line_problem("a" * 61))

    def test_agent_names_and_removed_labels_are_refused(self):
        self.assertIn("小弟名稱", board.line_problem("dev-foo 修安全審查"))
        self.assertIn("小弟名稱", board.line_problem("orchbot 修", {"a": "orchbot"}))
        self.assertIn("欄位字樣", board.line_problem("目前等：CI"))

    def test_wait_then_do(self):
        self.assertEqual(board.card_line(card(wait="等 CI", do="合併")), "等 CI")
        self.assertEqual(board.card_line(card(do="合併")), "合併")

    def test_old_long_text_shows_nothing_but_falls_through(self):
        self.assertEqual(board.card_line(card(wait="字" * 40)), "")
        self.assertEqual(board.card_line(card(wait="字" * 40, do="合併")), "合併")

    def test_a_note_older_than_the_last_report_is_dropped(self):
        t = card(wait="等 CI", note_at=iso(600), ev={"kind": "done", "ts": iso()})
        self.assertEqual(board.card_line(t), "")

    def test_a_note_written_just_before_the_launch_stays(self):
        t = card(wait="修登入", note_at=iso(600), ev={"kind": "started", "ts": iso()})
        self.assertEqual(board.card_line(t), "修登入")

    def test_the_action_text_is_not_repeated(self):
        self.assertEqual(board.card_line(card(do="看結果"), "看結果"), "")

    def test_done_cards_have_no_line(self):
        self.assertEqual(board.card_line(card(s="done", wait="等 CI")), "")


class OutputTests(unittest.TestCase):
    """The mechanical check the user asked for: run against every card of a board with one of everything."""

    def varied_board(self):
        tasks = [
            card(1, a="dev-a", tools={"dev-a": "codex"}, wait="修登入流程", note_at=iso(60)),
            card(2, a="dev-b", tools={"dev-b": "claude-spare"}, ev={"kind": "stage", "ts": iso(4 * HOUR)}),
            card(3, s="rev", prs=[10], prst={}, prci={"10": "CI 綠"}, review_request={"kind": "release", "prs": [10]}),
            card(4, prs=[11], prci={"11": "CI 紅"}),
            card(5, s="todo", dep="K1"),
            card(6, s="backlog", wait="長" * 50, do="dev-x 去做"),
            card(7, s="done", w=board.now("%m-%d"), l="/opt/u/someone/report.md", res_path="/opt/u/someone/report.md"),
            card(8, s="done", w="01-01", who="我（claude）"),
            card(9, ev={"kind": "stage", "ts": iso(9 * HOUR)}),
            card(10, a="gone-agent", dep="#999"),
            card(11, a="dev-c,dev-d,dev-e,dev-f", tools={"dev-e": "claude-main"}),
            card(12, after="用量滿 14 天再看", next_check_ts=time.time() + 7 * 24 * HOUR),
        ]
        live = {"dev-a": {"st": "working", "kind": "codex", "stage": "dev"},
                "dev-b": {"st": "working", "kind": "claude", "stage": "qa"},
                "dev-c": {"st": "working", "kind": "codex"}, "dev-d": {"st": "working", "kind": "codex"},
                "dev-e": {"st": "blocked", "kind": "claude"}, "dev-f": {"st": "done", "kind": "pi"}}
        d = state(tasks, live)
        d["usage"] = []
        return d

    def test_mixed_agents_on_one_card(self):
        data = board.page_data(self.varied_board())
        c = next(c for c in data["tasks"] if c["k"] == 11)
        self.assertEqual([(x["tool"], x["st"], x["n"]) for x in c["agents"]],
                         [("claude-main", "blocked", 1), ("codex", "working", 2), ("", "done", 1)])
        self.assertEqual(c["status_text"], "")

    def test_every_card_fits(self):
        data = board.page_data(self.varied_board())
        self.assertEqual(len(data["tasks"]), 12)
        self.assertIn("等日期", [c["status"] for c in data["tasks"]])
        for c in data["tasks"]:
            with self.subTest(k=c["k"]):
                self.assertIn(c["status"], ("",) if c["s"] == "done" else board.CARD_STATES)
                self.assertTrue(c["status_text"] == "" or c["status_text"].startswith(c["status"]))
                self.assertNotIn("在跑", c["status_text"])
                if c["status"] in ("等你", "等別的卡", "等日期", "沒人在做"):
                    self.assertTrue(c["status_text"])
                for tag in c["agents"]:
                    self.assertIn(tag["tool"], ("", *board.TOOLS))
                    self.assertIn(tag["st"], board.AGENT_STATES)
                    self.assertEqual(tag["n"], len(tag["names"]))
                keys = [(x["tool"], x["st"]) for x in c["agents"]]
                self.assertEqual(len(keys), len(set(keys)))
                self.assertLessEqual(board.line_width(c["line"]), board.LINE_MAX)
                shown = " ".join([c["status_text"], c["line"], *(x["tool"] for x in c["agents"])])
                for word in REMOVED:
                    self.assertNotIn(word, shown)
                self.assertNotRegex(shown, board.AGENT_NAME)

    def test_only_the_card_view_is_added(self):
        data = board.page_data(self.varied_board())
        self.assertNotIn("overview", data)
        for c in data["tasks"]:
            for key in ("since", "stuck", "zone", "state_mark"):
                self.assertNotIn(key, c)

    def test_check_lists_the_cards_that_do_not_fit(self):
        d = self.varied_board()
        items = [x for t in d["tasks"] for x in board.card_problems(d, t)]
        self.assertEqual(sum("K6" in x and "wait" in x for x in items), 1)
        self.assertEqual(sum("K6" in x and "do" in x for x in items), 1)
        self.assertTrue(all(x.startswith("卡片不合格 ") for x in items))
        self.assertEqual(board.group_check(items[0]), "noise")
        self.assertIn("K6", " ".join(board.check(d, None, None)))

    def test_check_flags_running_without_a_known_tool(self):
        t = card(a="dev-a")
        d = state([t], {"dev-a": {"st": "working", "kind": "claude"}})
        self.assertTrue(any("工具不明" in x for x in board.card_problems(d, t)))

    def test_check_flags_a_recorded_tool_outside_the_set(self):
        t = card(a="dev-a", tools={"dev-a": "old agent"})
        self.assertTrue(any("不在固定集合" in x for x in board.card_problems(state([t]), t)))

    def test_flips_between_working_and_idle_are_not_news(self):
        t = card(a="dev-a")
        d = state([t], {"dev-a": {"st": "working", "stage": "dev"}})
        before = board.visible_hash(d)
        d["_live"]["dev-a"]["st"] = "idle"
        self.assertEqual(board.visible_hash(d), before)


class CliTests(unittest.TestCase):
    """The real commands on a throwaway board: refused text never lands, and launch's record does."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.board = self.dir / "board.json"
        self.board.write_text(json.dumps({"v": 4, "tasks": [card(1), card(2, s="todo")], "log": [], "asks": [], "cfg": {}}), encoding="utf-8")
        for name, value in (("STATE_DIR", str(self.dir / "state")), ("TEMPLATE", str(self.dir / "none.html"))):
            patcher = mock.patch.object(board, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.dir / "none.html").write_text(Path(SCRIPTS.parent / "templates" / "kanban.html").read_text(encoding="utf-8"), encoding="utf-8")
        env = mock.patch.dict(os.environ, {"ORCH_BOARD": str(self.board), "ORCH_EVENTS": str(self.dir / "events.jsonl")})
        env.start()
        self.addCleanup(env.stop)

    def bp(self, *args):
        with mock.patch.object(sys, "argv", ["board.py", *args]), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                board.main()
            except SystemExit as exc:
                if exc.code not in (0, None):
                    return str(exc.code)
        return out.getvalue() + err.getvalue()  # warnings go to stderr

    def card(self, k=1):
        return next(t for t in json.loads(self.board.read_text(encoding="utf-8"))["tasks"] if t["k"] == k)

    def test_set_writes_long_text_with_a_warning(self):
        # User 11-09: too long or a laptop path warns and is written as asked (the page hides paths anyway).
        said = self.bp("set", "K1", "wait=" + "字" * 31)
        self.assertIn("照寫了", said)
        self.assertIn("超過 30 個全形字", said)
        self.assertIn("建議改成", said)
        self.assertEqual(self.card()["wait"], "字" * 31)

    def test_set_takes_short_text(self):
        self.bp("set", "K1", "wait=" + "字" * 30)
        self.assertEqual(self.card()["wait"], "字" * 30)

    def test_set_can_clear_old_long_text(self):
        with open(self.board, encoding="utf-8") as f:
            data = json.load(f)
        data["tasks"][0]["wait"] = "字" * 50
        self.board.write_text(json.dumps(data), encoding="utf-8")
        self.bp("set", "K1", "wait=")
        self.assertNotIn("wait", self.card())

    def test_move_writes_long_text_with_a_warning(self):
        said = self.bp("move", "K2", "prog", "--do", "字" * 31)
        self.assertIn("照寫了", said)
        self.assertEqual(self.card(2)["s"], "prog")

    def test_add_writes_long_text_with_a_warning(self):
        self.assertIn("照寫了", self.bp("add", "todo", "新卡", "說明", "--wait", "字" * 31, "--new-scope", "測試"))

    def test_agent_names_are_refused_at_write(self):
        self.assertIn("小弟名稱", self.bp("set", "K1", "wait=dev-foo 修"))

    def test_claim_records_what_launch_started(self):
        self.bp("claim", "K1", "dev-a", "--who", "claude-spare")
        self.bp("claim", "K1", "dev-b", "--who", "codex")
        self.assertEqual(self.card()["tools"], {"dev-a": "claude-spare", "dev-b": "codex"})

    def test_claim_does_not_record_a_who_outside_the_tools(self):
        self.bp("claim", "K1", "dev-a", "--who", "我（claude）")
        self.assertNotIn("tools", self.card())

    def test_writes_add_no_clock_to_the_card(self):
        self.bp("set", "K1", "wait=短")
        self.assertNotIn("state_mark", self.card())


if __name__ == "__main__":
    unittest.main()
