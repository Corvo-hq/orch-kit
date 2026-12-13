"""The team kit's safety line in the personal skill. A 小弟 cannot forge an approval or merge, orch still can,
merge-check is evidence only, and the personal defaults stayed. Real hook scripts; gh is a stub; disposable boards only.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from python_runtime_env import child_env
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
GUARD = SCRIPTS / "hooks/pane-guard.py"
ADAPTER = SCRIPTS / "hooks/pane-guard-adapter.py"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402

WORKER = child_env({"HERDR_PANE_ID": "w9:p1", "HERDR_TAB_ID": "w9:t1", "ORCH_AGENT": "dev-9", "PATH": os.environ["PATH"]})
ORCH = child_env({"HERDR_PANE_ID": "w1:p48", "HERDR_TAB_ID": "w1:t1", "PATH": os.environ["PATH"]})
HEAD = "a" * 40


def guard(command, env=WORKER):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=payload, capture_output=True, text=True, env=env, timeout=10)


class WorkerCannot(unittest.TestCase):
    RECORDS = (
        "bp lgtm K12 12 --source x",
        'env -u ORCH_AGENT /x/scripts/board.py lgtm K12 12 --source "user 明示"',
        "ORCH_AGENT= python3 /x/scripts/board.py -b /x/b.json decide K1 y",
        "unset ORCH_AGENT; bp decide K1 y",
        "bp rule add 授權 x --why-not-tool y",
        "bp rule rm R1",
        'bash -c "env -u ORCH_AGENT bp lgtm K1"',
        'echo "$(bp lgtm K1)"',
        "C=lgtm; bp $C K1",
        "bp --out /x/o.html lgtm K1",
        "bp -b /x/b.json --out /x/o.html rule set R1 x",
    )
    MERGES = (
        "gh pr merge 12",
        "gh pr merge 12 --squash -R o/r",
        "gh pr -R o/r merge 12",
        "gh pr --repo o/r merge 12",
        "gh pr --repo=o/r merge 12",
        "gh -R o/r pr merge 12",
        "M=merge; gh pr $M 12",
        "gh pr ${M} 12",
        "gh pr -R o/r $M 12",
        "gh pr $(echo merge) 12",
        "gh $P merge 12",
        "U=repos/o/r/pulls/12/merge; gh api -X PUT $U",
        "env -u ORCH_AGENT gh pr merge 12",
        'eval "gh pr merge 12"',
        "G=gh; $G pr merge 12",
        "/opt/homebrew/bin/gh pr merge 12",
        "gh api -X PUT repos/o/r/pulls/12/merge",
        'gh api --method PUT "repos/o/r/pulls/$N/merge"',
        "gh api repos/o/r/merges -f base=main -f head=x",
        "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
    )
    PANES = (
        "H=herdr; $H pane send-text w1:p1 lgtm",
        'H="herdr pane send-text w1:p1"; $H lgtm',
        "export H=herdr; ${H} agent prompt orch lgtm",
        "H=$(which herdr); $H pane send-text w1:p1 lgtm",
        "$(command -v herdr) pane send-text w1:p1 lgtm",
        "herdr pane send-text --current w1:p1 lgtm",
        "herdr agent prompt --current orch lgtm",
        "herdr pane close --current w1:p1",
    )

    def test_forging_a_record_is_blocked(self):
        for c in self.RECORDS:
            self.assertEqual(guard(c).returncode, 2, c)

    def test_merging_is_blocked(self):
        for c in self.MERGES:
            self.assertEqual(guard(c).returncode, 2, c)

    def test_reaching_another_pane_through_a_variable_is_blocked(self):
        for c in self.PANES:
            self.assertEqual(guard(c).returncode, 2, c)

    def test_outside_herdr_a_worker_is_still_stopped(self):
        env = child_env({"ORCH_AGENT": "dev-9", "PATH": os.environ["PATH"]})
        self.assertEqual(guard("gh pr merge 12", env).returncode, 2)

    def test_refusals_say_why_and_where_to_go(self):
        err = guard("gh pr merge 12").stderr
        self.assertIn("只有 user 能給", err)
        self.assertIn("report.sh", err)
        self.assertIn("herdr 分不出", guard("herdr pane send-text w1:p1 x").stderr)


class WorkerStillCan(unittest.TestCase):
    def test_normal_work_passes(self):
        for c in ("bp status", "bp rule ls", "bp merge-check K1", "/x/scripts/board.py -b /x/b.json status",
                  "env -u ORCH_AGENT bp status", "gh pr view 12", "gh pr checks 12", "gh pr create --title x --body y",
                  "gh api repos/o/r/pulls/12", "gh pr view $N", "gh pr -R o/r view 12", "gh pr view 12 -R $R",
                  "gh issue create -t pr merge", 'git log --grep="gh pr merge"', 'echo "bp lgtm is what orch runs"',
                  "herdr pane send-text --current hi", "herdr pane send-text w9:p1 hi", "herdr pane close --current",
                  "herdr agent read dev-1", 'report.sh question "要不要 gh pr merge" --card K1'):
            r = guard(c)
            self.assertEqual(r.returncode, 0, f"{c}: {r.stderr}")


class OrchStillCan(unittest.TestCase):
    def test_orch_is_not_wired_to_the_guard(self):
        # settings-for.sh builds it only for a named 小弟, and sets ORCH_AGENT on the hook's own command line.
        text = (SCRIPTS / "hooks/settings-for.sh").read_text()
        self.assertIn('ORCH_AGENT=$(q "$agent") python3', text)

    def test_even_if_wired_every_decision_of_orch_passes(self):
        for c in WorkerCannot.RECORDS + WorkerCannot.MERGES + ("bp rule set R1 x", "gh pr merge 12 --squash"):
            r = guard(c, ORCH)
            self.assertEqual(r.returncode, 0, f"{c}: {r.stderr}")

    def test_the_guards_older_pane_rules_are_unchanged_for_it(self):
        self.assertEqual(guard("herdr pane send-text w2:p1 x", ORCH).returncode, 2)


class OtherClis(unittest.TestCase):
    def adapter(self, kind, payload, env=WORKER):
        r = subprocess.run([sys.executable, "-I", str(ADAPTER), kind], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=10)
        return json.loads(r.stdout)

    def test_cursor_and_agy_get_the_same_refusal(self):
        self.assertEqual(self.adapter("cursor", {"command": "gh pr merge 12"})["permission"], "deny")
        self.assertEqual(self.adapter("agy", {"toolCall": {"name": "run_command", "args": {"CommandLine": "bp lgtm K1"}}})["decision"], "deny")

    def test_cursor_may_still_read(self):
        self.assertEqual(self.adapter("cursor", {"command": "gh pr view 12"})["permission"], "allow")

    def test_no_identity_means_no_opinion(self):
        self.assertEqual(self.adapter("cursor", {"command": "gh pr merge 12"}, child_env({"PATH": os.environ["PATH"]}))["permission"], "allow")


class MergeCheckIsEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="k411g-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "board.json"
        self.root = self.base / "main"
        (self.root / ".orch/reviews").mkdir(parents=True)
        env = patch.dict(os.environ, {"ORCH_STATE_DIR": str(self.base / "state"), "ORCH_BOARD": str(self.path),
                                      "ORCH_EVENTS": str(self.base / "events.jsonl"), "ORCH_ROOT": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORCH_AGENT", None)
        os.environ.pop("ORCH_CARD", None)
        for name, first in (("pr-12-security.md", "結論：通過"), ("pr-12-codereview-round1.md", "結論：通過")):
            (self.root / ".orch/reviews" / name).write_text(f"{first}\n受審 head：{HEAD}\n")
        self.path.write_text(json.dumps(board.normalize({"v": 4, "repo": "acme/app", "cfg": {"repo_dir": str(self.root)}, "tasks": [
            {"k": 1, "s": "prog", "t": "修 bug", "d": "x", "who": "c", "prs": [12], "prst": {"12": "open"}, "prci": {"12": "CI 綠"}}]})))

    def run_check(self, **change):
        info = {"number": 12, "body": "## Review 回應\n- 沒有疑慮\n", "state": "OPEN", "isDraft": False, "headRefOid": HEAD, "baseRefOid": "b" * 40,
                "baseRefName": "main", "mergeStateStatus": "CLEAN", "reviewDecision": "",
                "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS", "name": "test"}], **change}
        stubs = self.base / "stubs"
        stubs.mkdir(exist_ok=True)
        (self.base / "gh.json").write_text(json.dumps(info))
        (stubs / "gh").write_text(f'#!/bin/sh\ncat "{self.base}/gh.json"\n')
        (stubs / "gh").chmod(0o755)
        return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "-b", str(self.path), "--out", str(self.base / "o.html"), "merge-check", "K1"],
                              capture_output=True, text=True, env=dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}"), timeout=60, check=False)

    def test_full_evidence_without_a_board_lgtm_passes_and_says_it_is_not_permission(self):
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("證據齊全", r.stdout)
        self.assertIn("不是 merge 授權", r.stdout)
        self.assertNotIn("可以 merge", r.stdout)

    def test_missing_evidence_still_refuses(self):
        r = self.run_check(mergeStateStatus="BEHIND")
        self.assertEqual(r.returncode, 1)
        self.assertIn("證據不齊", r.stdout)

    def test_gate_itself_refuses_to_judge_permission(self):
        r = subprocess.run([sys.executable, str(SCRIPTS / "pr_gate.py"), "12", "o/r", "--mode", "merge"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("授權以 user 明示為準", r.stderr)


class PersonalStays(unittest.TestCase):
    """Before the merge into one repo these read the personal copy's source for hardcoded values. Now the values live in
    settings, so the promises are checked as behaviour. The internal-service exception reads one team's own settings
    and snippets, so that check lives with that team's settings pack, not here."""

    def test_gate_keeps_the_personal_repo_and_root_defaults(self):
        import importlib
        sys.path.insert(0, str(SCRIPTS))
        pr_gate = importlib.import_module("pr_gate")
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp) / "board.json"
            board.write_text(json.dumps({"repo": "acme/app", "cfg": {"repo_dir": "/opt/u/app"}}))
            with patch.dict(os.environ, {"ORCH_BOARD": str(board)}):
                self.assertEqual(pr_gate.board_defaults(), ("acme/app", "/opt/u/app"))
            with patch.dict(os.environ, {"ORCH_BOARD": str(Path(tmp) / "missing.json")}):
                self.assertEqual(pr_gate.board_defaults(), ("", ""))

    def test_no_team_settings_came_along(self):
        # Team settings can add, never loosen: the guard and the PR gate read none of them.
        for rel in ("scripts/pr_gate.py", "scripts/hooks/pane-guard.py", "scripts/hooks/pane-guard-adapter.py"):
            text = (SKILL / rel).read_text()
            for word in ("auto_merge_internal", "team/settings.json", "team_setting", "orch_home"):
                self.assertNotIn(word, text, rel)


if __name__ == "__main__":
    unittest.main()
