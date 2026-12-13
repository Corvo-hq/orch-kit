#!/usr/bin/env python3
"""pr_gate: review files must pass and be on the PR's current head."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pr_gate  # noqa: E402

CURRENT = "c" * 40
OLD = "a" * 40
BODY = "## Review 回應\n- 程式審查：通過\n"


def fake_pr():
    info = {
        "number": 999, "body": BODY, "state": "OPEN", "isDraft": False,
        "headRefOid": CURRENT, "baseRefOid": "b" * 40, "baseRefName": "main",
        "mergeStateStatus": "CLEAN", "reviewDecision": "",
        "statusCheckRollup": [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}],
    }
    return lambda *args: info


class PrGateReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".orch/reviews").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, verdict, head, mtime):
        f = self.root / ".orch/reviews" / name
        f.write_text(f"{verdict}\n說明\n受審 head：{head}\n", encoding="utf-8")
        os.utime(f, (mtime, mtime))

    def gate(self):
        with mock.patch.object(pr_gate, "gh", fake_pr()):
            return pr_gate.validate(self.root, 999, "o/r")

    def test_pass_on_current_head_is_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", CURRENT, 100)
        self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
        self.assertTrue(self.gate().startswith("READY"))

    def test_failed_conclusion_is_not_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", CURRENT, 100)
        self.write("pr-999-security.md", "結論：不通過，存在尚未修正的阻擋問題", CURRENT, 100)
        with self.assertRaisesRegex(pr_gate.GateError, "pr-999-security.md"):
            self.gate()

    def test_doubtful_conclusion_is_not_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：有疑慮，阻擋項未處理", CURRENT, 100)
        self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
        with self.assertRaisesRegex(pr_gate.GateError, "pr-999-codereview-round1.md"):
            self.gate()

    def test_stale_head_is_not_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", OLD, 100)
        self.write("pr-999-security.md", "結論：通過", OLD, 100)
        with self.assertRaises(pr_gate.GateError) as e:
            self.gate()
        self.assertIn("pr-999-", str(e.exception))
        self.assertIn(OLD, str(e.exception))
        self.assertIn(CURRENT, str(e.exception))

    def test_stale_head_with_only_a_body_note_is_not_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", OLD, 100)
        self.write("pr-999-security.md", "結論：通過", OLD, 100)
        note = f"### 審查後修改 {OLD}..{CURRENT}\n- 修改：x 改了\n- 驗證：測試通過\n"
        info = fake_pr()()
        info["body"] = BODY + note
        with mock.patch.object(pr_gate, "gh", lambda *a: info):
            with self.assertRaisesRegex(pr_gate.GateError, OLD):
                pr_gate.validate(self.root, 999, "o/r")

    def test_stale_review_covered_by_later_review_on_current_head_is_ready(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", OLD, 100)
        self.write("pr-999-security.md", "結論：通過", CURRENT, 200)
        info = fake_pr()()
        info["body"] = BODY + f"### 審查後修改 {OLD}..{CURRENT}\n- 修改：x 改了\n- 驗證：測試通過\n"
        with mock.patch.object(pr_gate, "gh", lambda *a: info):
            self.assertTrue(pr_gate.validate(self.root, 999, "o/r").startswith("READY"))


class ReviewFileForm(unittest.TestCase):
    """Looser on form only: what passes and what is refused is unchanged."""

    setUp, tearDown = PrGateReviewTests.setUp, PrGateReviewTests.tearDown
    write, gate = PrGateReviewTests.write, PrGateReviewTests.gate

    def raw(self, name, text, mtime=100):
        f = self.root / ".orch/reviews" / name
        f.write_text(text, encoding="utf-8")
        os.utime(f, (mtime, mtime))

    def test_blank_lines_before_the_verdict_pass(self):
        self.raw("pr-999-codereview-round1.md", f"\n\n結論：通過（無高中）\n受審 head：`{CURRENT}`\n")
        self.raw("pr-999-security.md", f"結論：通過\n- 受審 head：{CURRENT}\n")
        self.assertTrue(self.gate().startswith("READY"))

    def test_the_first_non_empty_line_must_be_the_verdict(self):
        # main's rule, restored: nothing above the verdict is skipped, so no heading, comment or prose may come first.
        for text in ("審查說明\n結論：通過", "# PR 999 程式審查\n結論：通過", "<!-- run-review -->\n結論：通過",
                     "**結論：通過**", "結論:通過"):
            with self.subTest(text=text):
                self.assertFalse(pr_gate.passed(text))
                self.raw("pr-999-codereview-round1.md", f"{text}\n受審 head：{CURRENT}\n")
                self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
                with self.assertRaisesRegex(pr_gate.GateError, "第一個非空行不是「結論：…」") as e:
                    self.gate()
                self.assertIn("受審 head：<PR head 的 40 位 sha>", str(e.exception))  # the template comes with it

    def test_a_verdict_hidden_in_comments_never_passes(self):
        # The re-reviews' cases: comments closed and reopened on one line, around a passing verdict, over a failing one.
        for text in ("<!-- a --><!--\n結論：通過\n-->\n結論：不通過",
                     "<!--\nx\n--> <!--\n結論：通過\n-->\n結論：不通過",
                     "<!--\n結論：通過\n-->\n結論：不通過",
                     "# 結論：通過\n結論：不通過"):
            with self.subTest(text=text):
                self.assertFalse(pr_gate.passed(text))
                self.raw("pr-999-codereview-round1.md", f"{text}\n受審 head：{CURRENT}\n")
                self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
                with self.assertRaises(pr_gate.GateError):
                    self.gate()

    def test_only_tsuuka_passes(self):
        for text in ("結論：有疑慮", "結論：不通過", "結論：通過了嗎"):
            with self.subTest(text=text):
                self.assertFalse(pr_gate.passed(text))
        self.assertTrue(pr_gate.passed("結論：通過（低 2 項）"))

    def test_the_same_head_twice_is_one_head(self):
        self.raw("pr-999-codereview-round1.md", f"結論：通過\n受審 head：{CURRENT}\n…\n受審 head：{CURRENT}\n")
        self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
        self.assertTrue(self.gate().startswith("READY"))

    def test_two_different_heads_are_refused_and_named(self):
        self.raw("pr-999-codereview-round1.md", f"結論：通過\n受審 head：{OLD}\n受審 head：{CURRENT}\n")
        self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
        with self.assertRaisesRegex(pr_gate.GateError, "2 個不同的受審 head（aaaaaaaa、cccccccc）"):
            self.gate()

    def test_no_head_names_the_template(self):
        self.raw("pr-999-codereview-round1.md", "結論：通過\n")
        self.write("pr-999-security.md", "結論：通過", CURRENT, 100)
        with self.assertRaisesRegex(pr_gate.GateError, "沒寫受審 head[\\s\\S]*最小格式"):
            self.gate()

    def test_after_review_fields_accept_other_bullets_and_bold(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", OLD, 100)
        self.write("pr-999-security.md", "結論：通過", CURRENT, 200)
        info = fake_pr()()
        info["body"] = BODY + f"### 審查後修改 {OLD}..{CURRENT}\n* **修改**: 改了錯誤訊息\n• 驗證：單元測試 12 個過\n"
        with mock.patch.object(pr_gate, "gh", lambda *a: info):
            self.assertTrue(pr_gate.validate(self.root, 999, "o/r").startswith("READY"))

    def test_placeholder_fields_are_still_refused(self):
        self.write("pr-999-codereview-round1.md", "結論：通過", OLD, 100)
        self.write("pr-999-security.md", "結論：通過", OLD, 100)
        info = fake_pr()()
        info["body"] = BODY + f"### 審查後修改 {OLD}..{CURRENT}\n- **修改**：TODO\n- 驗證: 同上\n"
        with mock.patch.object(pr_gate, "gh", lambda *a: info), self.assertRaises(pr_gate.GateError):
            pr_gate.validate(self.root, 999, "o/r")

    def test_rev_gate_and_the_board_read_the_same_way(self):
        import rev_gate
        reviews = self.root / ".orch/reviews"
        self.raw("pr-999-security.md", f"\n結論：通過\n受審 head：`{CURRENT}`\n")
        self.assertEqual(rev_gate.review_gap(str(reviews), "", 999, CURRENT, "#999"), "")
        self.raw("pr-999-security.md", f"<!-- a --><!--\n結論：通過\n-->\n結論：不通過\n受審 head：{CURRENT}\n")
        self.assertIn("不是通過", rev_gate.review_gap(str(reviews), "", 999, CURRENT, "#999"))


if __name__ == "__main__":
    unittest.main()
