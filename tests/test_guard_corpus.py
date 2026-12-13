"""Replays every command the personal orchestrator's tests sent through pane-guard before the merge into one repo.

tests/fixtures/guard-corpus.json holds (command, environment, blocked) for each case, captured from that suite and
replayed once against the old guard to drop anything that depended on temporary files. Every step of the migration must
keep each verdict: a blocked case that now passes weakens the guard, and an allowed case that is now blocked changes
behaviour that a move-only step must not change. The count of blocked cases may only grow.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[1]
CORPUS = KIT / "tests/fixtures/guard-corpus.json"
GUARD = KIT / "skills/orch/scripts/hooks/pane-guard.py"
BASELINE_BLOCKED = 152  # 144 captured from the personal suite, plus gh alias import/set cases


def load_guard():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("pane_guard_under_test", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GuardCorpus(unittest.TestCase):
    def test_every_verdict_is_unchanged(self):
        guard, rows = load_guard(), json.loads(CORPUS.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            changed = [
                (r["cmd"], r["env"], r["blocked"])
                for r in rows
                if bool(guard.verdict(r["cmd"], dict(r["env"], ORCH_STATE_DIR=tmp, HOME=tmp))) != r["blocked"]
            ]
        self.assertEqual(changed, [], "verdicts that changed (command, env, was blocked)")

    def test_blocked_cases_never_shrink(self):
        rows = json.loads(CORPUS.read_text(encoding="utf-8"))
        self.assertGreaterEqual(sum(r["blocked"] for r in rows), BASELINE_BLOCKED)


if __name__ == "__main__":
    unittest.main()
