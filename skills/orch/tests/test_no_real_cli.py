"""The test suite never runs the real agy, cursor-agent, codex, claude or security on PATH.

A test's full tick ran usage.sh under the runner's scratch HOME: agy was found through PATH and ran without a login,
which opens Google's sign-in page in the browser; codex, cursor-agent and the keychain were reached too. Here
usage.sh runs with logging fakes first in PATH: under a scratch HOME it must answer "missing" and call none of them.
The runners add the same fakes for the whole suite and fail on any call.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CLIS = ("agy", "cursor-agent", "codex", "claude", "security")


class NoRealCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="no-real-cli-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.log = self.base / "calls.log"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for cli in CLIS:
            fake = self.bin / cli
            fake.write_text(f'#!/bin/sh\necho "{cli} $*" >> "{self.log}"\nexit 97\n')
            fake.chmod(0o755)
        self.home = self.base / "home"
        # A scratch home that even holds the login files: being a scratch home is enough to touch nothing.
        (self.home / ".gemini/antigravity-cli").mkdir(parents=True)
        (self.home / ".gemini/antigravity-cli/antigravity-oauth-token").write_text("x")
        (self.home / ".codex").mkdir()
        (self.home / ".codex/auth.json").write_text("{}")
        (self.home / ".local/bin").mkdir(parents=True)
        os.symlink(self.bin / "agy", self.home / ".local/bin/agy")
        self.orch_home = self.base / "orch-home"
        self.orch_home.mkdir()
        for f in (FIXTURES / "orch-home").glob("*.json"):
            (self.orch_home / f.name).write_text(f.read_text())

    def usage(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("USAGE_FAKE", "ORCH_FAKE"))}
        env.update(HOME=str(self.home), ORCH_HOME=str(self.orch_home), PATH=f"{self.bin}:{env['PATH']}")
        return subprocess.run(["bash", str(SCRIPTS / "usage.sh")], capture_output=True, text=True, env=env, timeout=60)

    def test_a_scratch_home_runs_no_cli_and_reads_no_login(self):
        r = self.usage()
        self.assertFalse(self.log.exists(), self.log.read_text() if self.log.exists() else "")
        for name in ("agy", "codex", "cursor", "claude-main", "claude-spare"):
            with self.subTest(name=name):
                self.assertRegex(r.stdout, rf"(?m)^{name} error missing .*暫存或測試用的 HOME")

    def test_the_runner_puts_fakes_first_and_fails_on_a_call(self):
        # When run through skills/orch/tests/run.sh, PATH already starts with the runner's fakes.
        first = os.environ.get("PATH", "").split(":")[0]
        if not first.endswith("fake-cli"):
            self.skipTest("not run through skills/orch/tests/run.sh")
        for cli in CLIS:
            with self.subTest(cli=cli):
                import shutil
                self.assertEqual(shutil.which(cli), str(Path(first, cli)))  # what any test would run is the fake
                self.assertIn("exit 97", Path(first, cli).read_text())


class LoginFiles(unittest.TestCase):
    """Under a real home, a CLI with no login file is not run (agy would open the browser); read in code only."""

    def test_usage_checks_the_login_before_running(self):
        text = (SCRIPTS / "usage.sh").read_text(encoding="utf-8")
        for reader, login in (("def agy_usage", '"antigravity-oauth-token"'), ("def codex_usage", '"auth.json"'),
                              ("def cursor_usage", 'logged_in("cursor")')):
            with self.subTest(reader=reader):
                body = text[text.index(reader):text.index("\ndef ", text.index(reader) + 5)]
                first_call = body.index("logged_in(")
                self.assertIn(login, body[first_call:first_call + 120])
                self.assertLess(first_call, body.find("subprocess.run") if "subprocess.run" in body else len(body))


if __name__ == "__main__":
    unittest.main()
