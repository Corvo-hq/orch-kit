"""The skill's always-read text says how to work now, not when or why it changed.

SKILL.md, defaults.md and the task-file templates are read on every start, by every installation. A dated note
(who said it on which day), a card number of the decision or a "this once went wrong" story costs every reader context and goes stale;
the history lives in git and the PRs. The same files once disagreed with the standing rules: a fixed reply length where
the user's own rule says no limit, and a cap on questions per message where the rule says one question at a time.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "orch"
ALWAYS_READ = [SKILL / "SKILL.md", SKILL / "defaults.md", *sorted((SKILL / "templates").glob("*.md"))]

HISTORY = {
    "a date": re.compile(r"(?<![\d.])(?:20\d\d-)?(?:1[0-2]|0?[1-9])-(?:[0-2]\d|3[01])(?![\d.])"),
    "a decision's source": re.compile(r"user-approved|\bFrom (?:K\d+|user)\b|（K\d+ 決定"),
    "a story of what once happened": re.compile(r"^Why:.*\bonce\b", re.M),
}


class AlwaysReadText(unittest.TestCase):
    def test_no_dates_or_history(self):
        for path in ALWAYS_READ:
            text = path.read_text(encoding="utf-8")
            for what, pattern in HISTORY.items():
                with self.subTest(file=path.name, what=what):
                    found = [m.group(0) for m in pattern.finditer(text)]
                    self.assertEqual(found, [], f"{path.relative_to(ROOT)} carries {what}; say the rule and its reason")

    def test_reply_length_is_the_users_setting(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"about \d+ lines|約 ?\d+ ?行|\d 行內|五行內")

    def test_one_question_at_a_time_without_a_cap(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("一次一題", text)
        self.assertNotRegex(text, r"最多[一二三四五六七八九十\d]+題")


if __name__ == "__main__":
    unittest.main()
