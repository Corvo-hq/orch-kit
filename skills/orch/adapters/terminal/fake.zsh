# Terminal adapter for tests (settings.json {"adapters": {"terminal": "fake"}}): herdr.zsh's commands, sent to
# fake_terminal.py, which keeps its state and a log of every call in $ORCH_FAKE_TERMINAL. Nothing reaches a terminal.
source "${${(%):-%x}:A:h}/herdr.zsh"
term_bin=(python3 "${${(%):-%x}:A:h}/fake_terminal.py")
