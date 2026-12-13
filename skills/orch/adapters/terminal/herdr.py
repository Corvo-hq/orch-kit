"""TerminalPort on herdr's CLI. Each method is one herdr command, word for word what core ran before the move.

herdr's event stream (the push behind bp's wake-ups and watch.sh) is herdr_watch.py next to this file.
"""


class Adapter:
    name = "herdr"
    BIN = ("herdr",)

    def __init__(self, run):
        self.run = run

    def list_agents(self, **kw):
        return self.run(*self.BIN, "agent", "list", **kw)

    def read(self, pane, source=None, **kw):
        return self.run(*self.BIN, "agent", "read", pane, *(("--source", source) if source else ()), **kw)

    def list_workspaces(self, **kw):
        return self.run(*self.BIN, "workspace", "list", **kw)

    def close_workspace(self, workspace, **kw):
        return self.run(*self.BIN, "workspace", "close", workspace, **kw)  # never --group

    def close_pane(self, pane, **kw):
        return self.run(*self.BIN, "pane", "close", pane, **kw)
