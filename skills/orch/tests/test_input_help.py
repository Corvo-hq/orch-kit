"""bp set wait/do and bp ask say every problem at once and give one line that passes as written.

A disposable board only; bp runs in-process with the page build and banners patched out.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

HOME_FILE = "/" + "Users" + "/someone/notes.md"


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-input-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.path = str(base / "board.json")
        env = patch.dict(os.environ, {"ORCH_BOARD": self.path, "ORCH_EVENTS": str(base / "events.jsonl"),
                                      "ORCH_STATE_DIR": str(base / "state"), "HERDR_PANE_ID": "orch-pane"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        data = board.normalize({"v": 4, "repo": "fixture", "cfg": {"orch_pane": "orch-pane"},
                                "tasks": [{"k": 30, "s": "prog", "t": "測試", "a": "dev-alpha", "prs": [7]}]})
        Path(self.path).write_text(json.dumps(data))
        with board.Board(self.path):
            pass

    def cli(self, *args):
        """(exit message or '', stdout) of one bp call."""
        out = io.StringIO()
        with patch.object(sys, "argv", ["board.py", "-b", self.path, *args]), \
             patch.object(board, "build", return_value="fixture chars"), \
             patch.object(board, "watch_banner", return_value=""), \
             patch.object(board, "state_banner", return_value=""), \
             patch.object(board, "pr_gate", return_value=("", "abc123")), \
             patch.object(board, "queue_cleanup_intent"), \
             contextlib.redirect_stdout(out):
            try:
                board.main()
            except SystemExit as e:
                return (str(e.code) if e.code not in (None, 0) else ""), out.getvalue()
        return "", out.getvalue()

    def card(self):
        return json.loads(Path(self.path).read_text())["tasks"][0]

    def suggested(self, message):
        line = next(x for x in message.splitlines() if x.startswith(("改成這樣就會過：", "照這樣寫：")))
        return shlex.split(line.split("：", 1)[1])[1:]  # drop "bp"


class SetLine(Fixture):
    def test_every_problem_at_once_and_the_suggestion_passes(self):
        long = "等 dev-alpha 跑完" + "整套測試再看結果" * 4 + " " + HOME_FILE + "\n第二行"
        err, _ = self.cli("set", "K30", f"wait={long}")
        for part in ("筆電路徑", "超過 30 個全形字", "只能一行", "不寫小弟名稱"):
            self.assertIn(part, err)
        args = self.suggested(err)
        self.assertEqual(args[:2], ["set", "K30"])
        err2, _ = self.cli(*args)
        self.assertEqual(err2, "")
        wait = self.card()["wait"]
        self.assertNotIn("dev-alpha", wait)
        self.assertNotIn("/Users", wait)
        self.assertLessEqual(board.line_width(wait), board.LINE_MAX)

    def test_a_removed_label_is_dropped_in_the_suggestion(self):
        err, _ = self.cli("set", "K30", "do=目前等：CI 綠")
        self.assertIn("已拿掉的欄位字樣", err)
        self.assertEqual(self.cli(*self.suggested(err))[0], "")
        self.assertEqual(self.card()["do"], "CI 綠")

    def test_a_secret_gets_no_example_that_would_leak_it(self):
        token = "ghp_" + "a" * 20
        err, _ = self.cli("set", "K30", f"wait=用 {token}")
        self.assertIn("機密", err)
        self.assertNotIn(token, err)

    def test_a_good_line_is_written_as_before(self):
        self.assertEqual(self.cli("set", "K30", "wait=等 CI 綠")[0], "")
        self.assertEqual(self.card()["wait"], "等 CI 綠")


class Ask(Fixture):
    def test_a_decision_missing_everything_lists_it_all(self):
        err, _ = self.cli("ask", "決定", "要不要換資料庫")
        for part in ("--needs-user", "--a", "--b", "--rec"):
            self.assertIn(part, err)
        self.assertIn("照這樣寫：bp ask 決定 '要不要換資料庫' --a '<選 A 會怎樣>'", err)
        self.assertIn("--needs-user '<prod|", err)  # quoted: pasted as is, the | must not become a pipe

    def test_the_example_keeps_what_was_given_and_passes_once_filled(self):
        err, _ = self.cli("ask", "決定", "要不要換資料庫", "--a", "換：快", "--rec", "不換")
        args = self.suggested(err)
        self.assertIn("換：快", args)
        self.assertIn("不換", args)
        args[args.index("<選 B 會怎樣>")] = "不換：穩"
        args[next(i for i, x in enumerate(args) if x.startswith("<prod|"))] = "money"
        self.assertEqual(self.cli(*args)[0], "")
        ask = json.loads(Path(self.path).read_text())["asks"][-1]
        self.assertEqual((ask["a"], ask["b"], ask["rec"], ask["needs_user"]), ("換：快", "不換：穩", "不換", "money"))

    def test_a_merge_request_without_card_and_purpose(self):
        err, _ = self.cli("ask", "確認", "可以合併 #7 嗎")
        self.assertIn("--card K… 和 --purpose merge", err)
        self.assertIn("照這樣寫：bp ask 確認 '可以合併 #7 嗎' --card K<n> --purpose merge", err)

    def test_a_pr_not_on_the_card_names_the_ones_that_are(self):
        err, _ = self.cli("ask", "確認", "可以合併嗎", "--card", "K30", "--purpose", "merge", "--pr", "9")
        self.assertIn("PR 9 不在 K30 上（卡上有：#7）", err)

    def test_wrong_kind_and_path_together(self):
        err, _ = self.cli("ask", "問", "看 " + HOME_FILE)
        self.assertIn("種類要是", err)
        self.assertIn("筆電路徑", err)
        self.assertNotIn("/Users", err.split("照這樣寫：", 1)[1])

    def test_review_requests_are_still_refused_outright(self):
        err, _ = self.cli("ask", "看", "請 review #7")
        self.assertIn("請 review／lgtm 不開 H", err)

    def test_a_complete_merge_request_is_added(self):
        err, _ = self.cli("ask", "確認", "可以合併嗎", "--card", "K30", "--purpose", "merge")
        self.assertEqual(err, "")
        ask = json.loads(Path(self.path).read_text())["asks"][-1]
        self.assertEqual((ask["purpose"], ask["prs"], ask["heads"]), ("merge", [7], {"7": "abc123"}))


if __name__ == "__main__":
    unittest.main()
