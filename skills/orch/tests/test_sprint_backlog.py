"""Offline: backlog is a card status shown in the folded Backlog section (K numbers, sprint tags), and the sprint bar
counts only cards tagged with the current sprint.

Uses a throwaway repo dir and board; never the live board or the real sprint24.md.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

CARDS = [
    {"k": 1, "s": "done", "t": "做完的", "d": "x", "sp": "s24", "who": "codex"},
    {"k": 2, "s": "done", "t": "別的 sprint 做完的", "d": "x", "who": "codex"},
    {"k": 3, "s": "prog", "t": "正在做", "d": "x", "sp": "s24", "who": "codex"},
    {"k": 4, "s": "todo", "t": "還沒標 sprint 的待辦", "d": "x", "who": "codex", "dep": "沒有依賴"},
    {"k": 5, "s": "backlog", "t": "手機推播", "d": "已開 issue #1290，不排 sprint。後面還有", "sp": "s25", "who": "codex"},
    {"k": 6, "s": "backlog", "t": "等 user 決定", "d": "要先問", "sp": "s24", "who": "codex"},
    {"k": 7, "s": "backlog", "t": "沒排的", "d": "之後再說", "who": "codex"},
]


def render(base, out):
    """Run the built page's script with a DOM stub; return what the sprint bar, backlog and columns show."""
    html = Path(out).read_text(encoding="utf-8")
    script = re.search(r"<script>([\s\S]*?)</script>", html).group(1)
    js = base / "page.js"
    js.write_text(script, encoding="utf-8")
    stub = (
        "const els={};const mk=()=>({addEventListener(){},querySelectorAll:()=>[],classList:{toggle(){}}});"
        "global.localStorage={getItem:()=>null,setItem(){}};global.setInterval=()=>0;"
        "global.document={getElementById:id=>els[id]||(els[id]=mk()),querySelectorAll:()=>[],addEventListener(){},visibilityState:'visible'};"
        "eval(require('fs').readFileSync(process.argv[1],'utf8').replace(/const /g,'var '));"
        "console.log(JSON.stringify({hidden:els.backlog.hidden,open:!!els.backlog.open,sum:els.backlogSum.textContent,"
        "list:els.blist.innerHTML,sprint:els.sprint.innerHTML,board:els.board.innerHTML}))"
    )
    run = subprocess.run(["node", "-e", stub, str(js)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    return html, json.loads(run.stdout.strip().splitlines()[-1])


class SprintBacklog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sprint-backlog-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        (self.base / "repo" / ".orch").mkdir(parents=True)
        for n in (23, 24):
            (self.base / "repo" / ".orch" / f"sprint{n}.md").write_text("# 大盤\n", encoding="utf-8")
        self.board = self.base / "board.json"
        env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(self.base / "state"),
            "ORCH_BOARD": str(self.board),
            "ORCH_EVENTS": str(self.base / "events.jsonl"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.d = board.normalize({"v": 4, "repo": "fixture", "tasks": json.loads(json.dumps(CARDS))})
        self.d["cfg"]["repo_dir"] = str(self.base / "repo")

    def bp(self, *args):
        self.board.write_text(json.dumps(self.d, ensure_ascii=False), encoding="utf-8")
        run = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.board), *args],
                             capture_output=True, text=True, env=os.environ.copy())
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return json.loads(self.board.read_text(encoding="utf-8"))

    def test_sprint_bar_counts_only_current_sprint_cards(self):
        board.fill_sprint(self.d)
        sp = board.page_data(self.d)["sprint"]
        # current sprint = highest sprint<N>.md; K4 (todo, untagged) joins s24; K2, K5, K7 stay out
        self.assertEqual(sp["sp"], "s24")
        self.assertEqual((sp["done"], sp["total"]), (1, 5))
        self.assertEqual(sp["cols"], {"backlog": 2, "todo": 1, "prog": 1, "rev": 0, "done": 1})
        self.assertEqual(sum(sp["cols"].values()), sp["total"])

    def test_backlog_card_never_becomes_todo(self):
        self.assertEqual(board.coerce("s", "backlog"), "backlog")
        d = board.normalize({"v": 4, "tasks": [{"k": 9, "s": "backlog", "t": "x"}]})
        self.assertEqual(d["tasks"][0]["s"], "backlog")

    def test_bp_add_backlog_and_recount_on_every_change(self):
        d = self.bp("add", "backlog", "新的 backlog", "之後再排", "--sp", "s25", "--who", "codex")
        card = next(t for t in d["tasks"] if t["t"] == "新的 backlog")
        self.assertEqual((card["s"], card["sp"]), ("backlog", "s25"))
        self.d = d
        d = self.bp("move", "K7", "todo")
        k7 = next(t for t in d["tasks"] if t["k"] == 7)
        self.assertEqual((k7["s"], k7["sp"]), ("todo", "s24"))
        self.assertEqual(board.sprint_progress(board.normalize(d))["total"], 5)

    def test_sprint_tag_must_look_like_s24(self):
        with self.assertRaises(SystemExit):
            board.coerce("sp", "24")

    def test_page_shows_backlog_cards_with_k_and_sprint(self):
        board.fill_sprint(self.d)
        out = str(self.base / "kanban.html")
        board.build(self.d, out)
        html, got = render(self.base, out)
        tag = re.search(r"<details[^>]*id=\"backlog\"[^>]*>", html)
        self.assertIsNotNone(tag, "backlog <details> missing")
        self.assertNotIn(" open", tag.group(0), "backlog must start collapsed")
        self.assertFalse(got["hidden"])
        self.assertFalse(got["open"])
        self.assertEqual(got["sum"], "Backlog（3）")
        self.assertEqual(got["list"].count('class="card"'), 3)
        self.assertIn("K5", got["list"])
        self.assertIn('<span class="sp">s25</span>', got["list"])
        self.assertIn("已開 issue #1290，不排 sprint", got["list"])
        self.assertNotIn("S24-", got["list"])
        self.assertIn("Sprint 24", got["sprint"])
        self.assertIn("<b>1／5</b>", got["sprint"])
        self.assertIn("Backlog 2", got["sprint"])
        # four columns stay; backlog cards are not in any of them
        self.assertEqual(got["board"].count('class="col"'), 4)
        self.assertNotIn("手機推播", got["board"])
        self.assertIn('<span class="sp">s24</span>', got["board"])

    def test_no_backlog_hides_section(self):
        self.d["tasks"] = [t for t in self.d["tasks"] if t["s"] != "backlog"]
        out = str(self.base / "kanban.html")
        board.build(self.d, out)
        _, got = render(self.base, out)
        self.assertTrue(got["hidden"])


if __name__ == "__main__":
    unittest.main()
