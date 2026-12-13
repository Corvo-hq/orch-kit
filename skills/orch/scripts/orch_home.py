#!/usr/bin/env python3
"""What each person's machine and team decide, read from ${ORCH_HOME:-~/.orch} and the team folder. No secrets live here.

orch_home.py names               the Claude accounts in dispatch order, one per line
orch_home.py start <account>     the shell words that start this account
orch_home.py feature <id>        exit 0 when the feature is installed
orch_home.py model <kind>        the model launch.sh passes when none was given (empty: the tool's own default)
orch_home.py forbidden <bin>     exit 0 when this bin must not take work (accounts.json forbid_dispatch)
orch_home.py who <bin>           the board name for a Claude bin (empty when it is not one of the accounts)
orch_home.py get <key>           one value of settings.json (dotted keys; lists and objects print as JSON)
orch_home.py team-get <key>      the same for the team's settings.json

accounts.json (corvo-setup writes the default; edit it when you have more than one Claude account):
  {"claude": [{"name": "claude", "config_dir": "~/.claude"},
              {"name": "claude-work", "config_dir": "~/.claude-work", "bin": "<optional shell alias>",
               "alias": ["<other words bp accepts for who=>"]}],
   "review_account": "<optional: the account independent reviews run on>",
   "primary": "<optional: the account bp fills in and suggests for who=; default the first>",
   "forbid_dispatch": ["<bins launch.sh refuses unless ALLOW_DEFAULT_ACCOUNT=1; missing means [\"claude\"], the account orch
                       itself runs on; [] when your only account must take work too>"],
   "retired": [{"name": "<a tool no longer dispatched whose old cards stay valid>", "alias": [...], "kind": "<herdr kind>",
                "usage": "<its name in usage.sh output>"}],
   "usage_order": ["<the order of the usage meters; default: the accounts, then codex, cursor, agy>"],
   "usage_rules": {"<name>": {"week": "last-day|stop|none", "five_hour": true, "keep_week": 50}},
   "extra_usage": {"<usage name>": "<command that prints one usage.sh line for it>"}}
  usage_rules default: a Claude account {"week": "last-day", "five_hour": true}; any other tool {"week": "last-day"}.
  week=last-day stops at WEEK_STOP unless the week resets within a day; week=stop stops at WEEK_STOP; keep_week: this
  account takes new work first only while its week is under keep_week (or resets within a day), then only after the
  accounts without keep_week; it needs a usage row to be picked at all.
settings.json (personal, all optional):
  {"models": {"claude": "<model>", "agy": "<model>"},           launch.sh's default --model per kind
   "dispatch_models": {"<usage name>": ["<model>", "<effort>"]},   what the board shows as 派工用 (default: each tool's own config)
   "brand": {"notify_author": "orch", "board_title": "Orch Kanban", "page_changed": "畫面有變"},
   "credential_dirs": ["<folder whose file names the orch session start lists, never their contents>"],
   "archive_dir": "~/.orch/archive/notes"}
Team settings: ${ORCH_TEAM:-<kit>/team}/settings.json, e.g. internal_paths, auto_merge_internal, prod_operators,
  orphan_patterns ([[name, regex], ...]).
setup.json is written by corvo-setup and corvo-update. Running straight from a kit clone (no setup.json) counts every
feature as installed, so the tests and a developer see the whole kit.
"""
import json
import os
from pathlib import Path
import shlex
import sys

DEFAULT_ACCOUNT = {"name": "claude", "config_dir": "~/.claude"}
KIT = Path(__file__).resolve().parents[3]


def home():
    return Path(os.environ.get("ORCH_HOME") or "~/.orch").expanduser()


def read_file(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read(name):
    return read_file(home() / name)


def settings():
    return read("settings.json")


def team_dir():
    return Path(os.environ.get("ORCH_TEAM") or KIT / "team").expanduser()


def team_settings():
    return read_file(team_dir() / "settings.json")


def lookup(data, key, default=None):
    for part in key.split("."):
        if not isinstance(data, dict) or part not in data:
            return default
        data = data[part]
    return data


def setting(key, default=None):
    return lookup(settings(), key, default)


def team_setting(key, default=None):
    return lookup(team_settings(), key, default)


def accounts():
    rows = read("accounts.json").get("claude")
    good = [r for r in rows if isinstance(r, dict) and r.get("name")] if isinstance(rows, list) else []
    return good or [dict(DEFAULT_ACCOUNT)]


def account_names():
    return [r["name"] for r in accounts()]


def retired():
    rows = read("accounts.json").get("retired")
    return [r for r in rows if isinstance(r, dict) and r.get("name")] if isinstance(rows, list) else []


def aliases():
    """Extra words bp accepts for who=, from each account's and retired tool's alias list."""
    out = {}
    for row in accounts() + retired():
        for word in row.get("alias") or ():
            if isinstance(word, str) and word:
                out[word.lower()] = row["name"]
    return out


def usage_order(other_agents):
    named = read("accounts.json").get("usage_order")
    if isinstance(named, list) and named:
        return [n for n in named if isinstance(n, str)]
    return account_names() + (["codex", "cursor", "agy"] if other_agents else [])


def usage_rule(name):
    rules = read("accounts.json").get("usage_rules")
    if isinstance(rules, dict) and isinstance(rules.get(name), dict):
        return rules[name]
    return {"week": "last-day", "five_hour": True} if name in account_names() else {"week": "last-day"}


def primary_account():
    """The account bp suggests and fills in for who= (accounts.json primary; default the first)."""
    named = read("accounts.json").get("primary")
    return named if named in account_names() else account_names()[0]


def review_account():
    named = read("accounts.json").get("review_account")
    return named if named in account_names() else account_names()[0]


DEFAULT_FORBIDDEN = ["claude"]  # the default account orch itself runs on


def forbidden(bin_name):
    """accounts.json forbid_dispatch. Missing, or not a list, means the default: plain `claude` is refused. A guard must
    not switch itself off because a setting is absent; only an explicit list (even []) changes it."""
    listed = read("accounts.json").get("forbid_dispatch", DEFAULT_FORBIDDEN)
    return bin_name in (listed if isinstance(listed, list) else DEFAULT_FORBIDDEN)


def who(bin_name):
    """A bin is an account's name or its shell alias."""
    row = next((r for r in accounts() if bin_name in (r["name"], r.get("bin"))), None)
    return row["name"] if row else ""


def start_words(name):
    """An alias is typed into a zsh pane, where it still expands; otherwise the config dir picks the account."""
    row = next((r for r in accounts() if r["name"] == name), None)
    if row is None:
        return name
    if row.get("bin"):
        return row["bin"]
    config = Path(row.get("config_dir") or "~/.claude").expanduser()
    if config == Path.home() / ".claude":
        return "claude"
    return f"CLAUDE_CONFIG_DIR={shlex.quote(str(config))} claude"


def feature_on(feature):
    setup = read("setup.json")
    return feature == "core" or not setup or feature in (setup.get("features") or {})


def show(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    arg = argv[2] if len(argv) > 2 else None
    if cmd == "names":
        print("\n".join(account_names()))
    elif cmd == "review-account":
        print(review_account())
    elif cmd == "start" and arg:
        print(start_words(arg))
    elif cmd == "feature" and arg:
        return 0 if feature_on(arg) else 1
    elif cmd == "model" and arg:
        print(show(setting(f"models.{arg}")))
    elif cmd == "forbidden" and arg is not None:
        return 0 if forbidden(arg) else 1
    elif cmd == "who" and arg is not None:
        print(who(arg))
    elif cmd == "get" and arg:
        print(show(setting(arg)))
    elif cmd == "team-get" and arg:
        print(show(team_setting(arg)))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
