"""AgentPort for Python: the zsh agent adapters launch.sh sources, one per --kind, and what each declares.

The behaviour lives in <kind>.zsh (CLI words, ready/busy screens, dialogs, which hook wiring). This only lists them and
reads their variables, so tests and tools see the same capabilities launch.sh acts on.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS = ("has_guard", "hooks", "bin", "ready_re", "busy_re", "busy_zh", "trust_re", "update_re", "hooks_review_re")
READ = ('source "$1" || exit 1; for v in ' + " ".join("agent_" + f for f in FIELDS) +
        '; do print -rn -- "${(P)v}"; print -rn -- $\'\\0\'; done; print -rn -- "${(j: :)agent_trust_keys}"; '
        'print -rn -- $\'\\0\'; (( $+functions[agent_cli] )) && print -rn -- 1 || print -rn -- 0')


class Adapter:
    name = "claude-codex-cursor-agy"
    kinds = ("claude", "codex", "cursor", "agy")

    def __init__(self, run):
        self.run = run

    def script(self, kind):
        if kind not in self.kinds:
            raise ValueError(f"沒有 {kind} 的 agent adapter（{'、'.join(self.kinds)}）")
        return os.path.join(HERE, f"{kind}.zsh")

    def capabilities(self, kind):
        r = self.run("zsh", "-f", "-c", READ, "zsh", self.script(kind))
        if r.returncode:
            raise ValueError(f"{self.script(kind)} 讀不出來：{r.stderr.strip()[:160]}")
        parts = r.stdout.split("\0")
        caps = dict(zip(FIELDS, parts))
        caps["has_guard"] = caps["has_guard"] == "1"
        caps["trust_keys"] = parts[len(FIELDS)].split()
        caps["cli"] = parts[len(FIELDS) + 1] == "1"
        return caps
