"""Codex and cursor report reset times as epoch seconds; reading one must give a time, not a NameError."""
import os
from pathlib import Path
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/orch/scripts"


def usage_functions():
    body = (SCRIPTS / "usage.sh").read_text().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    definitions = body.split("\ndef default_lines", 1)[0]
    os.environ.setdefault("USAGE_SCRIPT_DIR", str(SCRIPTS))
    scope = {"__name__": "usage"}
    exec(compile(definitions, "usage.sh", "exec"), scope)
    return scope


class ResetTimeTests(unittest.TestCase):
    def test_epoch_seconds_give_a_local_time(self):
        reset_time = usage_functions()["reset_time"]
        self.assertRegex(reset_time(1765276560, "%m-%d %H:%M"), r"^\d\d-\d\d \d\d:\d\d$")

    def test_iso_text_still_reads(self):
        reset_time = usage_functions()["reset_time"]
        self.assertRegex(reset_time("2026-12-09T13:34:00Z", "%H:%M"), r"^\d\d:\d\d$")


if __name__ == "__main__":
    unittest.main()
