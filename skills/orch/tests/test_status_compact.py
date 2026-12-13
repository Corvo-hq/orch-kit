"""bp status: one short line per card and the check items one per line; --wide keeps the old full lines.

Pure function calls on an in-memory board; nothing is read from or written to disk.
"""
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

MANY = [f"dev-part-{i}" for i in range(50)]


def fixture():
    d = board.normalize({"v": 4, "repo": "o/r", "cfg": {}, "tasks": [
        {"k": 1, "s": "prog", "t": "一張有很多小弟而且標題非常非常長的卡片", "a": ",".join(MANY), "prs": [11, 12, 13],
         "wait": "等 CI 跑完整套測試之後再請 orch 確認結果是不是都綠的"},
        {"k": 2, "s": "rev", "t": "短卡", "a": "dev-x"},
        {"k": 3, "s": "todo", "t": "還沒開始"},
    ]})
    live = {n: {"st": "idle", "stage": "dev"} for n in MANY[:20]}
    live.update({MANY[0]: {"st": "working", "stage": "dev"}, MANY[1]: {"st": "working", "stage": "test"},
                 MANY[2]: {"st": "working", "stage": "test"}, MANY[3]: {"st": "working", "shells_only": True}})
    d["_live"] = live
    return d


USER_ITEMS = [f"主 checkout 在 branch-{i}，切回 main 前先問 user" for i in range(8)]
ORCH_ITEMS = [f"第 {i} 件要 orch 處理的事" + "，很長的說明" * 12 for i in range(9)]


class Compact(unittest.TestCase):
    def setUp(self):
        self.d = fixture()

    def rows(self, wide=False, items=()):
        return board.status(self.d, list(items), wide=wide).splitlines()

    def card_rows(self, rows):
        return [r for r in rows if r[:2] in ("K1", "K2", "K3")]

    def test_every_card_line_fits(self):
        rows = self.card_rows(self.rows())
        self.assertEqual(len(rows), 3)
        for r in rows:
            self.assertLessEqual(len(r), board.STATUS_ROW_MAX, r)

    def test_many_helpers_become_counts(self):
        row = self.card_rows(self.rows())[0]
        self.assertIn("在跑 dev-part-0、dev-part-1 等 3 個", row)
        self.assertIn("只剩 shell 1", row)
        self.assertIn("停 16", row)
        self.assertIn("不在 30", row)
        self.assertNotIn("dev-part-40", row)

    def test_wide_is_the_old_line(self):
        rows = self.card_rows(self.rows(wide=True))
        self.assertEqual(rows[0], board.status_line(self.d, self.d["tasks"][0]))
        self.assertGreater(len(rows[0]), board.STATUS_ROW_MAX)

    def test_every_user_item_is_listed_and_orch_items_are_counted(self):
        rows = self.rows(items=USER_ITEMS + ORCH_ITEMS)
        self.assertIn(f"check 需要 user {len(USER_ITEMS)} 件（全文：bp check）", rows)
        self.assertIn(f"check 需要 orch {len(ORCH_ITEMS)} 件（全文：bp check）", rows)
        for x in USER_ITEMS:
            self.assertIn("  · " + x, rows)
        shown = [r for r in rows if r.startswith("  · 第 ")]
        self.assertEqual(len(shown), 6)
        self.assertIn(f"  …另 {len(ORCH_ITEMS) - 6} 件", rows)
        for r in rows:
            if r.startswith("  "):
                self.assertLessEqual(len(r), board.STATUS_ROW_MAX)

    def test_nothing_to_check(self):
        self.assertIn("check：沒有遺漏", self.rows())

    def test_wide_check_is_the_old_summary(self):
        rows = self.rows(wide=True, items=ORCH_ITEMS)
        self.assertTrue(any(r.startswith("check 需要 orch 9 件：") for r in rows))


if __name__ == "__main__":
    unittest.main()
