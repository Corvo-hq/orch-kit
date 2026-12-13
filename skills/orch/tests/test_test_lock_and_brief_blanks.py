"""Whole-repo tests and builds queue behind with-test-lock.sh, and a brief with blanks left in it does not launch.

pane-guard is called as a function (and once as the hook, for the payload's cwd); launch.sh runs with --dry-run.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
from test_worker_events_routing import Sandbox  # noqa: E402

spec = importlib.util.spec_from_file_location("pane_guard_lock", SCRIPTS / "hooks/pane-guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
WORKER = {"ORCH_AGENT": "dev-a", "HERDR_PANE_ID": "w1:p2"}


class TestLock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="test-lock-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        (self.root / "apps/web").mkdir(parents=True)
        (self.root / "pnpm-workspace.yaml").write_text("packages: [apps/*]\n")

    def why(self, cmd, cwd=None, **env):
        e = dict(WORKER, **env)
        if cwd:
            e["ORCH_GUARD_CWD"] = str(cwd)
        return guard.verdict(cmd, e)

    def test_whole_repo_tests_and_builds_must_queue(self):
        for cmd in ("pnpm test", "pnpm run test", "pnpm test:slow", "pnpm build", "pnpm run build", "turbo run test",
                    "turbo build", "CI=1 pnpm test", "git pull && pnpm test"):
            with self.subTest(cmd=cmd):
                why = self.why(cmd, cwd=self.root)
                self.assertIn("要排隊", why or "")
                self.assertIn("with-test-lock.sh", why)
                self.assertEqual(guard.message(why), "pane-guard 擋下：" + why[:why.rindex(" [lock]")])

    def test_recursive_runs_and_a_cd_that_stays_at_the_root_still_queue(self):
        # The review of the guards PR: "pnpm -r test" and "cd . && pnpm test" passed.
        for cmd, cwd in (("pnpm -r test", self.root), ("pnpm --recursive run build", self.root),
                         ("cd . && pnpm test", self.root), ("cd .. && pnpm test", self.root / "apps/web"),
                         ("cd $ROOT && pnpm test", self.root), (f"cd {self.root} && pnpm test", self.root / "apps/web"),
                         ("cd . && pnpm test", None)):
            with self.subTest(cmd=cmd):
                self.assertIn("要排隊", self.why(cmd, cwd=cwd) or "")
        self.assertIsNone(self.why("cd apps/web && pnpm test", cwd=None))  # a package directory, cwd unknown
        self.assertIsNone(self.why(f"cd {self.root / 'apps/web'} && pnpm test", cwd=self.root))

    def test_the_refusal_is_the_line_that_passes(self):
        why = self.why("pnpm test", cwd=self.root)
        fixed = why.split("改成 ", 1)[1].split("；", 1)[0]
        self.assertTrue(fixed.endswith("with-test-lock.sh pnpm test"))
        self.assertIsNone(self.why(fixed, cwd=self.root))

    def test_scoped_locked_or_package_runs_pass(self):
        for cmd, cwd in (("pnpm test --filter web", self.root), ("pnpm --filter web test", self.root),
                         ("pnpm test -C apps/web", self.root), ("cd apps/web && pnpm test", self.root),
                         ("pnpm test", self.root / "apps/web"), ("pnpm test:unit", self.root),
                         ("pnpm lint", self.root), ("./scripts/with-test-lock.sh pnpm build", self.root)):
            with self.subTest(cmd=cmd, cwd=cwd.name):
                self.assertIsNone(self.why(cmd, cwd=cwd))

    def test_orch_is_not_held(self):
        self.assertIsNone(guard.verdict("pnpm test", {"HERDR_PANE_ID": "w1:p1", "ORCH_GUARD_CWD": str(self.root)}))

    def test_the_hook_reads_the_cwd_from_the_payload(self):
        def run(cwd):
            payload = {"tool_name": "Bash", "tool_input": {"command": "pnpm test"}, "cwd": str(cwd)}
            return subprocess.run([sys.executable, str(SCRIPTS / "hooks/pane-guard.py")], input=json.dumps(payload),
                                  capture_output=True, text=True, env=dict(os.environ, **WORKER), timeout=30)
        self.assertEqual(run(self.root).returncode, 2)
        self.assertEqual(run(self.root / "apps/web").returncode, 0)


class BriefBlanks(Sandbox):
    def launch(self, md_text):
        md = self.base / "K7-brief.md"
        md.write_text(md_text, encoding="utf-8")
        brief = self.base / "brief.json"
        brief.write_text(json.dumps({"task": f"讀 {md} 照做", "allowed": "a", "forbidden": "f", "outputs": "o",
                                     "card": "K7", "status": ".orch/status.md", "events": str(self.board_events)}))
        return subprocess.run(["zsh", str(SCRIPTS / "launch.sh"), str(self.other), "dev-x", "feat/x", "x", "go",
                               "--card", "K7", "--brief", str(brief), "--dry-run"],
                              capture_output=True, text=True, env=self.env(), timeout=60)

    def test_a_brief_with_blanks_is_refused_and_names_the_blank(self):
        for blank in ("<AGENT_NAME>", "<ORCH_PANE>", "<USER_SCOPE>", "（待填：範圍）", "(待填)"):
            with self.subTest(blank=blank):
                r = self.launch(f"# 任務\n你是 {blank}\n")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("還有沒填的欄位", r.stdout + r.stderr)
                self.assertNotIn("[dry-run] herdr", r.stdout)

    def test_a_filled_brief_launches(self):
        r = self.launch("# 任務\n你是 dev-x，範圍是 apps/web 的 <branch> 說明\n")
        self.assertIn("[dry-run] herdr agent prompt", r.stdout, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
