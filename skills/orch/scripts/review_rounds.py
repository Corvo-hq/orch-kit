#!/usr/bin/env python3
"""Review-round limit for run-review.sh. Stopping at the limit is the decision: nothing is asked of the user.

review_rounds.py check <reviews-dir> <tag> <security|code> [--verify]   changed file paths on stdin
  exit 0: go ahead, prints the round number. exit 3: at the limit, prints what to do instead.
review_rounds.py record <reviews-dir> <tag> <kind> <by> <head> [--verify]
Internal services (paths under internal_paths in the team's settings.json): 1 code + 1 security. Anything customers
can see: at most 2 each (the team's review.rounds can change both numbers). No changed-file list, or an empty internal_paths, counts as customer-visible. --verify only checks earlier findings were fixed: no new findings, so it does not use up a round.
Rounds come from pr-<tag>-rounds.jsonl, plus older reports for reviews done before the ledger existed.
"""
import json
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import orch_home  # noqa: E402

DEFAULT_LIMITS = {"internal": 1, "customer": 2}


def limits():
    named = orch_home.team_setting("review.rounds", {})
    named = named if isinstance(named, dict) else {}
    return {k: named[k] if isinstance(named.get(k), int) and named[k] > 0 else v for k, v in DEFAULT_LIMITS.items()}


LIMITS = limits()


def internal_prefixes():
    paths = orch_home.team_setting("internal_paths") or ()
    return tuple(p for p in paths if isinstance(p, str) and p) if isinstance(paths, list) else ()


def classify(paths):
    prefixes = internal_prefixes()
    return "internal" if prefixes and paths and all(p.startswith(prefixes) for p in paths) else "customer"


def rounds_done(reviews, tag, kind):
    ledger = reviews / f"pr-{tag}-rounds.jsonl"
    rows = []
    if ledger.exists():
        rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
    counted = sum(1 for r in rows if r.get("kind") == kind and not r.get("verify"))
    pattern = f"pr-{tag}-security*.md" if kind == "security" else f"pr-{tag}-codereview-round*.md"
    return max(counted, len([f for f in reviews.glob(pattern) if not f.name.endswith(".prev.md")]))


def check(reviews, tag, kind, paths, verify):
    if verify:
        print(rounds_done(reviews, tag, kind) or 1)
        return 0
    used = rounds_done(reviews, tag, kind)
    audience = classify(paths)
    limit = LIMITS[audience]
    if used >= limit:
        print(f"{tag} 的{'安全' if kind == 'security' else '程式'}審查已 {used} 輪，"
              f"{'內部服務' if audience == 'internal' else '客戶看得到的'}上限 {limit} 輪：停在這裡，其餘記已知限制，不用問 user。"
              "修過要確認修好時用 --verify，只驗舊發現、不算新一輪。")
        return 3
    print(used + 1)
    return 0


def record(reviews, tag, kind, by, head, verify):
    row = {"kind": kind, "by": by, "head": head, "at": time.strftime("%m-%d %H:%M"), "verify": verify}
    with open(reviews / f"pr-{tag}-rounds.jsonl", "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0


def main(argv):
    verify = "--verify" in argv
    args = [a for a in argv[1:] if a != "--verify"]
    if len(args) >= 4 and args[0] == "check":
        paths = [line.strip() for line in sys.stdin if line.strip()]
        return check(Path(args[1]), args[2], args[3], paths, verify)
    if len(args) == 6 and args[0] == "record":
        return record(Path(args[1]), args[2], args[3], args[4], args[5], verify)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
