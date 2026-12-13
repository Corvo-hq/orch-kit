#!/usr/bin/env python3
"""Read-only notification eligibility. Never reads webhook credentials."""
import argparse
import json
import re
import sys
from pathlib import Path


def eligibility(d, why, card, tried, because):
    tasks = d["tasks"]
    if why == "review":
        if len([t for t in tasks if t["s"] == "rev"]) < 3:
            raise ValueError("review 至少三張")
        return
    if not re.fullmatch(r"K\d+", card):
        raise ValueError("決定／阻塞通知必須帶 --card K…")
    t = next((t for t in tasks if t["k"] == int(card[1:]) and t["s"] != "done"), None)
    if not t:
        raise ValueError("找不到活卡")
    asks = [a for a in d.get("asks", []) if a.get("card") == card]
    if why == "decision":
        if not any(a.get("k") == "要你決定" and all(a.get(k) for k in ("q", "a", "b", "rec")) for a in asks):
            raise ValueError("卡上沒有等 user 決定的完整問題與建議")
    elif not tried.strip():
        raise ValueError("阻塞要 --tried 寫已試過的不需授權做法")
    if not because.strip():
        raise ValueError("要 --because 說明為何只能 user 決定／處理")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board", type=Path)
    p.add_argument("why", choices=("decision", "blocked", "review"))
    p.add_argument("--card", default="")
    p.add_argument("--tried", default="")
    p.add_argument("--because", default="")
    a = p.parse_args()
    try:
        d = json.loads(a.board.read_text())
        eligibility(d, a.why, a.card, a.tried, a.because)
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"failed: notification eligibility: {e}")


if __name__ == "__main__":
    main()
