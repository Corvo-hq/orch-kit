"""Merge asks still need the gate; reported result folders are archived file by file."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402
import result_gate  # noqa: E402

HEAD = "a" * 40


def gh_reply(state="OPEN", draft=False, concl="SUCCESS"):
    payload = {"state": state, "isDraft": draft, "headRefOid": HEAD,
               "statusCheckRollup": [{"status": "COMPLETED", "conclusion": concl}]}
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "")


class MergeAskTests(unittest.TestCase):
    def setUp(self):
        self.d = {"repo": "o/r", "cfg": {"repo_dir": "/nonexistent"}}

    def test_merge_mode_still_requires_gate(self):
        failed = subprocess.CompletedProcess([], 1, "NOT READY: no gate", "")
        card = {"k": 1, "prs": [7]}
        with mock.patch.object(board, "sh", return_value=failed):
            error, head = board.pr_gate(self.d, card, 7, "merge")
        self.assertIn("NOT READY", error)
        self.assertIsNone(head)


class FolderResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="review-col-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "main"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True, timeout=10,
                       env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        self.wt = base / "gone-worker"
        self.folder = self.root / ".orch/results/K9-context"
        (self.folder / "proposal").mkdir(parents=True)
        (self.folder / "a.md").write_text("a\n")
        (self.folder / "proposal/b.md").write_text("quotes a prompt: [label](url)\n")
        self.card = {"k": 9, "s": "prog", "a": "dev-x", "cwd": str(self.wt),
                     "result_sources": [{"agent": "dev-x", "cwd": str(self.wt), "result": str(self.folder)}]}
        self.data = {"cfg": {"repo_dir": str(self.root)}, "tasks": [self.card]}
        plan = self.root / ".orch/result-plans/K9.json"
        plan.parent.mkdir(parents=True)
        plan.write_text(json.dumps({"sources": [{"agent": "dev-x", "worktree": str(self.wt),
                                                  "no_local_results": "工作樹已收，結果在主目錄"}]}))

    def test_reported_folder_archives_each_file(self):
        _, files = result_gate.inventory(self.data, self.card)
        self.assertEqual(set(files), {"main/.orch/results/K9-context/a.md",
                                      "main/.orch/results/K9-context/proposal/b.md"})

    def test_whole_results_archive_refused(self):
        self.card["result_sources"][0]["result"] = str(self.root / ".orch/results")
        with self.assertRaises(result_gate.ResultError):
            result_gate.inventory(self.data, self.card)


class ScratchpadReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="review-col-pad-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        root = base / "main"
        root.mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=10,
                       env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        wt = base / "worker"
        self.saved = wt / ".orch/results/r.md"
        self.saved.parent.mkdir(parents=True)
        self.saved.write_text("report\n")
        self.reported = base / "scratchpad/r.md"
        self.reported.parent.mkdir()
        self.reported.write_text("report\n")
        self.card = {"k": 10, "s": "prog", "a": "dev-x", "cwd": str(wt),
                     "result_sources": [{"agent": "dev-x", "cwd": str(wt), "result": str(self.reported)}]}
        self.data = {"cfg": {"repo_dir": str(root)}, "tasks": [self.card]}
        plan = root / ".orch/result-plans/K10.json"
        plan.parent.mkdir(parents=True)
        plan.write_text(json.dumps({"sources": [{"agent": "dev-x", "worktree": str(wt),
                                                  "paths": [".orch/results/r.md"]}]}))

    def test_identical_saved_copy_is_archived(self):
        _, files = result_gate.inventory(self.data, self.card)
        self.assertTrue(any(f.endswith(".orch/results/r.md") for f in files))

    def test_copy_that_differs_is_refused(self):
        self.saved.write_text("edited\n")
        with self.assertRaisesRegex(result_gate.ResultError, "不在參與者"):
            result_gate.inventory(self.data, self.card)

    def test_no_saved_copy_is_refused(self):
        self.saved.unlink()
        with self.assertRaisesRegex(result_gate.ResultError, "不在參與者"):
            result_gate.inventory(self.data, self.card)


if __name__ == "__main__":
    unittest.main()
