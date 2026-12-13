"""ForgePort on GitHub's gh CLI. Each method is one gh command, word for word what core ran before the move.

merge_deny_rules() hands out pane-guard's own check_gh (hooks/pane-guard.py, loaded from its file, not copied), so the
rule that a worker may not merge stays in one place and every forge adapter has to bring one.
"""
import importlib.util
import os

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "scripts", "hooks", "pane-guard.py")


def guard_module():
    spec = importlib.util.spec_from_file_location("pane_guard_for_forge", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Adapter:
    name = "github"
    BIN = ("gh",)

    def __init__(self, run):
        self.run = run

    def pr_view(self, number, repo, fields, **kw):
        return self.run(*self.BIN, "pr", "view", str(number), "--repo", repo, "--json", fields, **kw)

    def pr_list(self, repo, state, limit, fields, **kw):
        return self.run(*self.BIN, "pr", "list", "--repo", repo, "--state", state, "--limit", str(limit),
                        "--json", fields, **kw)

    def repo_view(self, fields, jq=None, **kw):
        return self.run(*self.BIN, "repo", "view", "--json", fields, *(("-q", jq) if jq else ()), **kw)

    def whoami(self, **kw):
        return self.run(*self.BIN, "api", "user", "-q", ".login", **kw)

    def merge_deny_rules(self):
        return guard_module().check_gh
