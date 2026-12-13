"""AgentPort for tests: every --kind runs fake.zsh (settings.json {"adapters": {"agent": "fake"}})."""
import os

from adapters.agent import kinds


class Adapter(kinds.Adapter):
    name = "fake"

    def script(self, kind):
        if kind not in self.kinds:
            raise ValueError(f"沒有 {kind} 的 agent adapter（{'、'.join(self.kinds)}）")
        return os.path.join(kinds.HERE, "fake.zsh")
