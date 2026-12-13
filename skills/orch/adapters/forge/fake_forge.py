#!/usr/bin/env python3
"""A stand-in forge for tests: the subset of gh's CLI that orch uses, answered from JSON fixtures in $ORCH_FAKE_FORGE.

  prs.json    a list of PRs (gh's field names: number, state, headRefName, headRefOid, isDraft, ...)
  repo.json   {"nameWithOwner": "o/r", ...}
  user.json   {"login": "me"}
Calls are logged to log.jsonl there. A PR or file that is missing exits 1, like gh does for an unknown PR.
`-q .field` picks one top-level field; --json keeps only the fields asked for. Never talks to a real forge.
"""
import json
import os
from pathlib import Path
import sys

STATES = {"open": ("OPEN",), "closed": ("CLOSED", "MERGED"), "merged": ("MERGED",)}


def opt(args, flag):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else None


def main(args):
    base = Path(os.environ.get("ORCH_FAKE_FORGE") or "/nonexistent")

    def fixture(name):
        try:
            return json.loads((base / name).read_text())
        except (OSError, ValueError):
            return None

    def show(value):
        fields, jq = opt(args, "--json"), opt(args, "-q")
        if fields:
            keep = fields.split(",")
            value = [{k: v for k, v in x.items() if k in keep} for x in value] if isinstance(value, list) else \
                {k: v for k, v in value.items() if k in keep}
        if jq:
            value = value.get(jq.lstrip("."))
            print(value if isinstance(value, str) else json.dumps(value))
        else:
            print(json.dumps(value))
        return 0

    if os.environ.get("ORCH_FAKE_FORGE"):
        base.mkdir(parents=True, exist_ok=True)
        with open(base / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(args) + "\n")
    verb = tuple(args[:2])
    prs = fixture("prs.json") or []
    if verb == ("pr", "view") and len(args) > 2:
        hit = next((p for p in prs if str(p.get("number")) == args[2].lstrip("#")), None)
        if hit is None:
            print(f"GraphQL: Could not resolve to a PullRequest with the number of {args[2]}.", file=sys.stderr)
            return 1
        return show(hit)
    if verb == ("pr", "list"):
        state = opt(args, "--state") or "open"
        rows = [p for p in prs if state == "all" or p.get("state") in STATES.get(state, ())]
        return show(rows[: int(opt(args, "--limit") or 30)])
    if verb == ("repo", "view"):
        repo = fixture("repo.json")
        return show(repo) if repo else 1
    if verb == ("api", "user"):
        user = fixture("user.json")
        return show(user) if user else 1
    print(f"fake_forge: not supported: {' '.join(args[:2])}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
