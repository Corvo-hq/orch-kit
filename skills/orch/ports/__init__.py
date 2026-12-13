"""The ports: what core needs from the outside world, as interfaces only. No code here runs a command.

core (skills/orch/core, skills/orch/scripts) talks to a terminal, a forge, agent CLIs, a notifier and usage meters only
through these. The adapters in skills/orch/adapters implement them; adapters.load(kind) picks one from a fixed table.

Every Python adapter method builds one command and hands it to the runner its caller gave to adapters.load(...,
run=...). It returns whatever that runner returns, unchanged: board.py's sh() gives a subprocess.CompletedProcess,
check-shared-worktrees.py's sh() gives stdout text, pr_gate.py's runner gives parsed JSON. Keyword arguments
(timeout=, check=, ...) go to the runner as they are. So the caller keeps reading the result exactly as before, and a
test that patches the caller's runner still sees the identical argv.

The zsh side (launch.sh, launch-deliver.zsh) has the same ports as shell functions and variables: see README.md.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol, Sequence

Runner = Callable[..., Any]  # run(*argv, **kw): runs argv, returns the caller's result type


class TerminalPort(Protocol):
    """Where agents run: panes, their screens, workspaces. v1: herdr; fake for tests."""

    def list_agents(self, **kw) -> Any:
        """Every agent the terminal knows, as the terminal's JSON: {"result": {"agents": [{name, pane_id,
        agent_status, cwd, workspace_id, agent}]}}."""

    def read(self, pane: str, source: str | None = None, **kw) -> Any:
        """The agent's screen in this pane (source="visible": only what is on screen now)."""

    def list_workspaces(self, **kw) -> Any:
        """Every workspace (window) as JSON: {"result": {"workspaces": [{workspace_id, worktree: {checkout_path,
        repo_root}}]}}."""

    def close_workspace(self, workspace: str, **kw) -> Any:
        """Close one workspace and the panes in it (never a whole group)."""

    def close_pane(self, pane: str, **kw) -> Any:
        """Close one pane; the other panes of its workspace stay."""


class ForgePort(Protocol):
    """Where PRs live. v1: GitHub; fake for tests (JSON fixtures)."""

    def pr_view(self, number: int | str, repo: str, fields: str, **kw) -> Any:
        """One PR as JSON with the comma-separated fields (head, checks, mergeable, reviews, draft, ...)."""

    def pr_list(self, repo: str, state: str, limit: int | str, fields: str, **kw) -> Any:
        """PRs of a repo in this state (open|all|...) as a JSON list, at most limit."""

    def repo_view(self, fields: str, jq: str | None = None, **kw) -> Any:
        """The current directory's repo as JSON; with jq, only that value as text."""

    def whoami(self, **kw) -> Any:
        """The signed-in user's login, as text."""

    def merge_deny_rules(self) -> Callable[[Sequence[str], str], str | None]:
        """The check pane-guard runs on this forge's CLI words: (args, line) -> why it is refused, or None.

        Required: adapters.load refuses a forge adapter without it, so swapping the forge can never drop the rule that
        a worker may not merge. Its must-block / must-allow cases are tests/test_guard_corpus.py, run through this
        method by tests/test_ports_contract.py."""


class AgentPort(Protocol):
    """The agent CLIs a worker runs in. The real behaviour is the zsh adapters/agent/<kind>.zsh that launch.sh sources;
    this Python side lists them and reads their capabilities (for tests and tools)."""

    kinds: Sequence[str]

    def script(self, kind: str) -> str:
        """The zsh file launch.sh sources for this --kind."""

    def capabilities(self, kind: str) -> dict:
        """What that file declares: has_guard, hooks (settings|guard-for), bin, ready_re, busy_re, busy_zh,
        trust_re, trust_keys, update_re, hooks_review_re. launch.sh refuses a kind whose has_guard is not 1."""


class NotifierPort(Protocol):
    """Telling the user something only they can decide. Eligibility stays in core (notify_gate.py).

    No adapter yet: the Discord sender is notify-user.sh, see README.md for why it stays there in this step."""

    def send(self, args: Sequence[str], **kw) -> Any:
        """Send one notification (notify-user.sh's arguments)."""


class UsagePort(Protocol):
    """How full each account is. Thresholds stay in core (usage_gate.py).

    No adapter yet: usage.sh reads each tool's own endpoint; see README.md."""

    def read(self, account: str) -> dict:
        """Five-hour and weekly usage and their reset times for one account."""
