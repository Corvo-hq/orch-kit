"""A helper that left the card with its worktree already gone can be listed in the result plan with a reason."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/orch/scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import result_gate  # noqa: E402


class PastParticipantTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-past-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "main"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True, timeout=10,
                       env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        archive = self.root / ".orch/results/K30/workers/abc/manifest.json"
        archive.parent.mkdir(parents=True)
        archive.write_text("{}\n")
        now, past = str(base / "now-worktree"), str(base / "past-worktree")
        self.card = {"k": 30, "s": "prog", "a": "dev-now", "cwd": now,
                     "worker_saved": {now: str(archive)},
                     "result_sources": [{"agent": "dev-past", "cwd": past, "result": ""},
                                        {"agent": "dev-now", "cwd": now, "result": ""}]}
        self.data = {"cfg": {"repo_dir": str(self.root)}, "tasks": [self.card]}
        self.past = {"agent": "dev-past", "worktree": past, "no_local_results": "worktree 已刪除，成果在已合併的 PR"}

    def inventory(self, sources):
        path = self.root / ".orch/result-plans/K30.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"sources": sources}, ensure_ascii=False))
        return result_gate.inventory(self.data, self.card)

    def test_past_participant_with_gone_worktree_is_accepted(self):
        manifest, _ = self.inventory([self.past])
        self.assertEqual([s["agent"] for s in manifest["sources"]], ["dev-past"])

    def test_current_participant_still_required(self):
        self.card["worker_saved"] = {}
        with self.assertRaises(result_gate.ResultError):
            self.inventory([self.past])


if __name__ == "__main__":
    unittest.main()
