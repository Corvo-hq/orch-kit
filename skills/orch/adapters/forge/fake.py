"""ForgePort for tests: the same commands as github.py, answered by fake_forge.py from JSON fixtures.

fake_forge.py reads $ORCH_FAKE_FORGE (a test's temp dir), so a fake run goes through the caller's own runner like a real
one. It answers in gh's command shape, so pane-guard's check_gh is still the rule a worker may not merge by.
"""
import os
import sys

from adapters.forge import github

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_forge.py")


class Adapter(github.Adapter):
    name = "fake"
    BIN = (sys.executable, PROGRAM)
