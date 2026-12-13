"""Adapters for the ports in skills/orch/ports, picked from a FIXED table. Nothing is scanned or loaded by path.

    import adapters
    TERMINAL = adapters.load("terminal", run=lambda *a, **kw: sh(*a, **kw))

The name comes from the personal settings.json (orch_home.setting("adapters.<kind>")), else the default below:
    {"adapters": {"terminal": "herdr", "forge": "github", "agent": "claude-codex-cursor-agy"}}
An unknown kind or name is an error, never a silent fallback. A forge adapter without merge_deny_rules() is refused.
The zsh side has the same table in adapters/load.zsh.

run: how the caller runs a command (see ports/__init__.py). Without one, commands run through subprocess and come back
as CompletedProcess with text output.
"""
import importlib
import os
import subprocess
import sys

DEFAULTS = {"terminal": "herdr", "forge": "github", "agent": "claude-codex-cursor-agy"}
REGISTRY = {
    "terminal": {"herdr": "adapters.terminal.herdr", "fake": "adapters.terminal.fake"},
    "forge": {"github": "adapters.forge.github", "fake": "adapters.forge.fake"},
    "agent": {"claude-codex-cursor-agy": "adapters.agent.kinds", "fake": "adapters.agent.fake"},
}
# Hard conditions (spec: a forge adapter that cannot say what a worker must not merge can never be picked).
REQUIRED = {"forge": ("merge_deny_rules",)}
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def default_run(*cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


def chosen(kind):
    """The adapter name settings.json picks for this kind, else the default."""
    if SCRIPTS not in sys.path:
        sys.path.append(SCRIPTS)
    import orch_home  # noqa: E402
    name = orch_home.setting(f"adapters.{kind}")
    return name if name else DEFAULTS[kind]


def load(kind, name=None, run=None):
    if kind not in REGISTRY:
        raise ValueError(f"沒有這種 adapter：{kind}（只有 {'、'.join(REGISTRY)}）")
    name = name or chosen(kind)
    table = REGISTRY[kind]
    if not isinstance(name, str) or name not in table:
        raise ValueError(f"adapters.{kind} = {name!r} 不在固定清單裡（{'、'.join(table)}）")
    adapter = importlib.import_module(table[name]).Adapter(run=run or default_run)
    for method in REQUIRED.get(kind, ()):
        if not callable(getattr(adapter, method, None)):
            raise ValueError(f"adapters.{kind} = {name} 沒有 {method}()，不能選用")
    return adapter
