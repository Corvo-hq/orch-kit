"""Done keeps results reported as a folder (a scratchpad with screenshots and logs), and when the result plan does not
fit it backs the results up on its own before anything is deleted.

Disposable git repos and boards only (the release-workers fixture); herdr is faked.
"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
from test_release_workers import Fixture  # noqa: E402
import board  # noqa: E402
import result_gate  # noqa: E402


class FolderResults(Fixture):
    """A real card's case: the agent reported a scratchpad folder (shots/, base.jsonl, branch.jsonl) as its result."""

    def setUp(self):
        super().setUp()
        self.wt = self.worktree(self.main, "refactor-web-writes")
        self.scratch = self.base / "scratchpad/h2/run3"
        (self.scratch / "shots").mkdir(parents=True)
        (self.scratch / "shots/page-1.png").write_bytes(b"png1")
        (self.scratch / "base.jsonl").write_text("{}\n")
        (self.scratch / "branch.jsonl").write_text("{}\n")
        self.write_board([self.card(s="prog", path=self.wt, agent="dev-lead", l="https://example.test/pr/1",
                                    result_sources=[{"agent": "dev-lead", "cwd": self.wt, "result": ""},
                                                    {"agent": "dev-lead", "cwd": self.wt, "result": str(self.scratch)}])])

    def plans(self):
        return self.main / ".orch/result-plans"

    def test_an_identical_copy_of_the_folder_in_the_worktree_is_accepted(self):
        import shutil
        shutil.copytree(self.scratch, Path(self.wt) / ".orch/results/run3")
        self.plans().mkdir(parents=True)
        (self.plans() / "K1.json").write_text(json.dumps({"sources": [
            {"agent": "dev-lead", "worktree": self.wt, "paths": [".orch/results"]}]}))
        d = self.loaded()
        manifest, _ = result_gate.inventory(d, d["tasks"][0])
        files = sorted(manifest["sources"][0]["files"])
        self.assertIn(".orch/results/run3/shots/page-1.png", files)
        self.assertIn(".orch/results/run3/base.jsonl", files)

    def test_a_copy_that_differs_is_still_refused(self):
        import shutil
        shutil.copytree(self.scratch, Path(self.wt) / ".orch/results/run3")
        (Path(self.wt) / ".orch/results/run3/base.jsonl").write_text("changed\n")
        self.plans().mkdir(parents=True)
        (self.plans() / "K1.json").write_text(json.dumps({"sources": [
            {"agent": "dev-lead", "worktree": self.wt, "paths": [".orch/results"]}]}))
        d = self.loaded()
        with self.assertRaisesRegex(result_gate.ResultError, "不在參與者 worktree"):
            result_gate.inventory(d, d["tasks"][0])

    def test_done_without_a_plan_backs_the_folder_up_and_saves(self):
        # That card failed with "No such file … result-plans/K<n>.json": now Done copies the folder in, drafts the plan
        # and saves, and only then goes on.
        d = self.loaded()
        t = d["tasks"][0]
        saved = board.prepare_done(d, t)
        manifest = json.loads(Path(saved).read_text())
        files = sorted(manifest["sources"][0]["files"])
        self.assertIn(".orch/results/run3/shots/page-1.png", files)
        self.assertTrue((Path(self.wt) / ".orch/results/run3/branch.jsonl").is_file())
        self.assertTrue((self.plans() / "K1.json").is_file())
        self.assertTrue(any("已自動備份後保存" in str(x) for x in d["log"]))

    def test_a_wrong_plan_is_kept_aside_and_replaced(self):
        self.plans().mkdir(parents=True)
        (self.plans() / "K1.json").write_text(json.dumps({"sources": [{"agent": "someone-else", "worktree": self.wt,
                                                                       "no_local_results": "x"}]}))
        d = self.loaded()
        board.prepare_done(d, d["tasks"][0])
        self.assertEqual(len(list(self.plans().glob("K1.json.bak-*"))), 1)
        self.assertEqual(json.loads((self.plans() / "K1.json").read_text())["sources"][0]["agent"], "dev-lead")

    def test_when_the_backup_cannot_be_made_done_is_refused_and_nothing_changes(self):
        # Something else already sits where the copy would go: a person decides, the old plan is untouched.
        (Path(self.wt) / ".orch/results/run3").mkdir(parents=True)
        (Path(self.wt) / ".orch/results/run3/other.txt").write_text("not the same")
        d = self.loaded()
        with self.assertRaisesRegex(SystemExit, "K1 結果未保存"):
            board.prepare_done(d, d["tasks"][0])
        self.assertFalse((self.plans() / "K1.json").exists())
        self.assertNotIn("saved_results", d["tasks"][0])


if __name__ == "__main__":
    unittest.main()
