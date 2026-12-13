"""The runners' home guard: it notices anything the tests write into the real home's orch places, and only there.

A throwaway home only; the guard is called as a function with that home passed in.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import home_guard  # noqa: E402


class HomeGuard(unittest.TestCase):
    strict = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="home-guard-")
        self.home = Path(self.tmp.name) / "home"
        self.orch = self.home / ".orch"
        self.state = self.home / ".cache" / "orchestrator"
        (self.orch / "archive" / "notes" / "repo-a" / "feat-old").mkdir(parents=True)
        (self.state / "board" / "orch-watch").mkdir(parents=True)
        (self.state / "board" / "board.json").write_text("{}")
        (self.state / "board-path").write_text(str(self.state / "board" / "board.json"))
        (self.state / "panes").mkdir()
        self.snap = Path(self.tmp.name) / "before.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_guard(self, mode):
        self.err = io.StringIO()
        with contextlib.redirect_stderr(self.err):
            return home_guard.main([mode, str(self.snap)], home=str(self.home), orch_home=str(self.orch),
                                   state=str(self.state), strict=self.strict)

    def after(self, change):
        self.assertEqual(self.run_guard("snapshot"), 0)
        change()
        return self.run_guard("compare")

    def test_no_change_passes(self):
        self.assertEqual(self.after(lambda: None), 0)

    def test_new_notes_under_the_default_archive_fail(self):
        self.assertEqual(self.after(lambda: (self.orch / "archive/notes/main-repo/feat-later-1").mkdir(parents=True)), 1)
        self.assertIn("main-repo", self.err.getvalue())

    def test_a_new_branch_under_a_known_repo_fails(self):
        self.assertEqual(self.after(lambda: (self.orch / "archive/notes/repo-a/feat-research-2").mkdir()), 1)

    def test_the_old_personal_default_and_settings_archive_dir_are_watched(self):
        custom = self.home / "elsewhere" / "notes"
        custom.mkdir(parents=True)
        (self.orch / "settings.json").write_text(json.dumps({"archive_dir": str(custom)}), encoding="utf-8")
        self.assertEqual(self.after(lambda: (custom / "main-repo").mkdir()), 1)
        self.assertEqual(self.after(lambda: (self.home / ".claude-backups/orch-notes/main-repo").mkdir(parents=True)), 1)

    def test_a_board_written_into_orch_home_fails(self):
        self.assertEqual(self.after(lambda: (self.orch / "board.json").write_text("{}")), 1)
        self.assertIn("board.json", self.err.getvalue())

    def test_a_changed_file_in_orch_home_fails(self):
        (self.orch / "accounts.json").write_text('{"claude": []}')
        self.assertEqual(self.after(lambda: (self.orch / "accounts.json").write_text('{"claude": [1]}')), 1)
        self.assertIn("changed", self.err.getvalue())

    def test_repointing_the_live_board_fails(self):
        self.assertEqual(self.after(lambda: (self.state / "board-path").write_text("/tmp/test/board.json")), 1)
        self.assertIn("board-path", self.err.getvalue())

    def test_a_new_file_in_the_state_dir_fails(self):
        self.assertEqual(self.after(lambda: (self.state / "self-compact-approved").write_text("yes")), 1)

    def test_a_board_made_next_to_the_live_one_fails(self):
        self.assertEqual(self.after(lambda: (self.state / "board" / "orch-rules.json").write_text("[]")), 1)

    def test_writes_elsewhere_are_not_its_business(self):
        def change():
            (self.home / "Project" / "x").mkdir(parents=True)
            (self.home / ".cache" / "other-tool").mkdir()
        self.assertEqual(self.after(change), 0)

    def test_a_removed_entry_is_fine(self):
        self.assertEqual(self.after(lambda: os.rmdir(self.orch / "archive/notes/repo-a/feat-old")), 0)


    def test_live_orch_churn_is_skipped(self):
        """On a laptop the live orch keeps writing panes, turns, context alerts and its watch folder: not a leak."""
        if self.strict:
            self.skipTest("strict mode checks these too")

        def change():
            (self.state / "panes" / "w9_p1.json").write_text("{}")
            (self.state / "ctx-alert-session.json").write_text("{}")
            (self.state / "board" / "orch-watch" / "wake.jsonl").write_text("x")
            (self.state / "turns").mkdir()
        self.assertEqual(self.after(change), 0)


class StrictInCi(HomeGuard):
    """In CI nothing else writes there, so the churning places are checked too."""
    strict = True

    def test_every_place_counts(self):
        self.assertEqual(self.after(lambda: (self.state / "panes" / "w9_p1.json").write_text("{}")), 1)
        self.assertEqual(self.after(lambda: (self.state / "board" / "orch-watch" / "x.json").write_text("{}")), 1)

    def test_ci_turns_strict_on(self):
        with unittest.mock.patch.dict(os.environ, {"CI": "true"}):
            self.err = io.StringIO()
            with contextlib.redirect_stderr(self.err):
                home_guard.main(["snapshot", str(self.snap)], home=str(self.home), orch_home=str(self.orch),
                                state=str(self.state))
                (self.state / "panes" / "w9_p2.json").write_text("{}")
                rc = home_guard.main(["compare", str(self.snap)], home=str(self.home), orch_home=str(self.orch),
                                     state=str(self.state))
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
