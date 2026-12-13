"""A done whose status file still lists scope left keeps the card in progress and tells orch what is left.

report.sh copies the 尚餘 scope line of the agent's status file into the done event; the board reads it. Only temporary
boards, repos and events files; never the live board.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402


class StatusRestParsing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-parse-")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        (self.cwd / ".orch").mkdir()

    def write(self, text, name="status.md"):
        (self.cwd / ".orch" / name).write_text(text, encoding="utf-8")

    def test_plain_line(self):
        self.write("# K1\n- 階段：dev\n- 尚餘 scope：第二張 PR 還沒開\n")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "dev-k1"), "第二張 PR 還沒開")

    def test_none_and_its_spellings(self):
        for text in ("尚餘 scope：無", "- **尚餘 scope**: 無。", "尚餘範圍: none", "尚餘 Scope：`無`"):
            self.write(text + "\n")
            rest = orch_events.status_rest(str(self.cwd), "a")
            self.assertTrue(orch_events.rest_done(rest), (text, rest))

    def test_not_none(self):
        for rest in ("", None, "無法完成的部分：部署", "還有 無障礙 的修正"):
            self.assertFalse(orch_events.rest_done(rest), rest)

    def test_empty_line_takes_the_list_under_it(self):
        self.write("- 尚餘 scope：\n  - 部署驗證\n  - 文件\n- 下一步：等 CI\n")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "a"), "部署驗證；文件")

    def test_last_line_wins(self):
        self.write("尚餘 scope：全部\n...\n尚餘 scope：無\n")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "a"), "無")

    def test_own_file_before_the_shared_one(self):
        self.write("尚餘 scope：別人的\n")
        self.write("尚餘 scope：無\n", "status-dev-k1.md")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "dev-k1"), "無")

    def test_shared_file_uses_the_agents_section(self):
        self.write("## dev-k1\n尚餘 scope：無\n## dev-k2\n尚餘 scope：前端\n")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "dev-k2"), "前端")

    def test_missing_line_and_missing_file(self):
        self.assertIsNone(orch_events.status_rest(str(self.cwd), "a"))
        self.write("stage: dev\n")
        self.assertEqual(orch_events.status_rest(str(self.cwd), "a"), "")


# The other three fields a done needs.
FIELDS = "- 狀態：做完\n- 驗證：單元測試 OK\n- 風險：無\n"


class ReportCarriesRest(unittest.TestCase):
    """The real report.sh, run from a worker's checkout."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-report-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cwd = self.base / "wt"
        (self.cwd / ".orch").mkdir(parents=True)
        self.events = self.base / "events.jsonl"

    def report(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "HERDR_"))}
        env.update(ORCH_AGENT="worker", ORCH_EVENTS=str(self.events), ORCH_STATE_DIR=str(self.base / "state"),
                   PATH=f"{self.base}:{os.environ['PATH']}", PYTHONDONTWRITEBYTECODE="1")
        (self.base / "herdr").write_text("#!/bin/sh\nexit 1\n")
        (self.base / "herdr").chmod(0o755)
        return subprocess.run(["bash", str(SCRIPTS / "report.sh"), *args], cwd=self.cwd, capture_output=True,
                              text=True, env=env, timeout=30)

    def last(self):
        return json.loads(self.events.read_text().splitlines()[-1])

    def test_scope_left_is_copied_and_the_worker_is_told(self):
        (self.cwd / ".orch" / "status.md").write_text(FIELDS + "- 尚餘 scope：部署後驗證\n")
        r = self.report("done", "這輪做完", "--card", "K7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last()["rest"], "部署後驗證")
        self.assertIn("留在進行中", r.stdout)

    def test_none_is_copied_quietly(self):
        (self.cwd / ".orch" / "status.md").write_text(FIELDS + "- 尚餘 scope：無\n")
        r = self.report("done", "全部做完", "--card", "K7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last()["rest"], "無")
        self.assertNotIn("留在進行中", r.stdout)

    def test_no_scope_line_is_refused(self):
        # A done without 尚餘 scope is sent back instead of being written with rest="".
        (self.cwd / ".orch" / "status.md").write_text(FIELDS)
        r = self.report("done", "做完", "--card", "K7")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("缺：尚餘 scope", r.stderr)
        self.assertFalse(self.events.exists())

    def test_other_kinds_and_bp_events_carry_nothing(self):
        (self.cwd / ".orch" / "status.md").write_text("- 尚餘 scope：全部\n")
        self.report("stage", "寫測試", "--card", "K7", "--stage", "test")
        self.assertNotIn("rest", self.last())
        self.report("done", "orch 自己記", "--card", "K7", "--src", "bp")
        self.assertNotIn("rest", self.last())


class BoardKeepsTheCard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-board-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"ORCH_STATE_DIR": str(base / "state"), "ORCH_BOARD": str(base / "board.json"),
                                      "ORCH_EVENTS": str(base / "events.jsonl")})
        env.start()
        self.addCleanup(env.stop)
        for name in ("prepare_done", "queue_cleanup_intent"):
            p = patch.object(board, name, lambda *a, **k: None)
            p.start()
            self.addCleanup(p.stop)
        card = {"k": 50, "s": "prog", "t": "系列卡", "a": "dev-k50", "d": "後端與前端",
                "prs": [10], "prst": {"10": "open"}, "l": "https://example.test/r"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [card]})
        self.card = self.data["tasks"][0]

    def send(self, kind="done", agent="dev-k50", **extra):
        wakes, logs = [], []
        board.apply_event(self.data, {"kind": kind, "agent": agent, "card": "K50", "summary": "這輪好了",
                                      "ts": "2026-11-09T10:00:00+08:00", **extra}, wakes, logs)
        return wakes, logs

    def test_scope_left_keeps_prog_and_tells_orch(self):
        self.card["s"] = "rev"
        wakes, logs = self.send(rest="前端還沒做")
        self.assertEqual(self.card["s"], "prog")
        self.assertNotIn("odone", self.card)
        self.assertEqual(self.card["rest"], "前端還沒做")
        self.assertTrue(any("尚餘 scope 不是「無」（前端還沒做）" in w[1] and "卡留進行中" in w[1] for w in wakes), wakes)
        self.assertTrue(any("留進行中" in x for x in logs), logs)

    def test_scope_left_blocks_the_pr_rule(self):
        self.card["prst"]["10"] = "merged"
        wakes, _ = self.send(rest="前端還沒做")
        self.assertEqual(self.card["s"], "prog")
        self.assertTrue(any("尚餘 scope：前端還沒做" in w[1] for w in wakes), wakes)
        self.assertTrue(any(x.startswith("同系列還沒做完") for x in board.rev_blockers(self.data, self.card)))

    def test_unwritten_scope_counts_as_left(self):
        self.card["prst"]["10"] = "merged"
        wakes, _ = self.send(rest="")
        self.assertEqual(self.card["s"], "prog")
        self.assertNotIn("rest", self.card)
        self.assertTrue(any("狀態檔沒寫尚餘 scope" in w[1] for w in wakes), wakes)

    def test_none_closes_as_before_and_clears_an_earlier_rest(self):
        self.send(rest="前端還沒做")
        self.card["prst"]["10"] = "merged"
        self.send(rest="無")
        self.assertEqual(self.card["rest"], "無")
        self.assertEqual(self.card["s"], "done")

    def test_a_helpers_none_does_not_end_the_owners_scope(self):
        self.send(rest="前端還沒做")
        self.card["prst"]["10"] = "merged"
        self.send(agent="dev-k50-helper", rest="無")
        self.assertEqual(self.card["rest"], "前端還沒做")
        self.assertEqual(self.card["s"], "prog")

    def test_braces_in_the_scope_do_not_break_the_message(self):
        wakes, _ = self.send(rest="改 {k} 的模板")
        self.assertTrue(any("改 {k} 的模板" in w[1] for w in wakes), wakes)

    def test_events_without_rest_behave_as_before(self):
        self.card["prst"]["10"] = "merged"
        self.send()
        self.assertEqual(self.card["s"], "done")


if __name__ == "__main__":
    unittest.main()
