"""TerminalPort for tests: the same commands as herdr.py, sent to fake_terminal.py instead of herdr.

fake_terminal.py keeps its state in $ORCH_FAKE_TERMINAL (a test's temp dir) and logs every call there, so a fake run goes
through the caller's own runner like a real one and the caller reads the result the same way.
"""
import os
import sys

from adapters.terminal import herdr

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_terminal.py")


class Adapter(herdr.Adapter):
    name = "fake"
    BIN = (sys.executable, PROGRAM)
