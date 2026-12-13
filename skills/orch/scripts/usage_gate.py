#!/usr/bin/env python3
"""Which account may take new work, from the usage the board already synced. launch.sh calls it before any pane opens.

usage_gate.py <kind> [bin]     prints the account to use; exit 3 with the reason when it must not be dispatched.
Claude accounts are tried in ~/.orch/accounts.json order. Stale or missing numbers never block: this only stops what the
board positively shows as over the line. Limits per account or tool come from accounts.json usage_rules (orch_home.py
explains them); without one, a week over WEEK_STOP stops unless it resets within a day, and for Claude accounts five
hours over FIVE_HOUR_STOP stops too.
"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import orch_home  # noqa: E402

WEEK_STOP = 90
FIVE_HOUR_STOP = 80
LAST_DAY = timedelta(days=1)


def usage_rows():
    board = os.environ.get("ORCH_BOARD")
    if not board:
        state = Path(os.environ.get("ORCH_STATE_DIR") or "~/.cache/orchestrator").expanduser()
        try:
            board = (state / "board-path").read_text().splitlines()[0].strip()
        except (OSError, IndexError):
            return {}
    try:
        rows = json.loads(Path(board).expanduser().read_text()).get("usage", [])
    except (OSError, ValueError):
        return {}
    return {r.get("n"): r for r in rows if isinstance(r, dict)}


def reset_within_day(row, current):
    """Reset text looks like 01-09 03:00; unknown counts as far away, the careful side."""
    try:
        when = datetime.strptime(f"{current.year}-{row.get('rw')}", "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return False
    if when < current - timedelta(days=30):
        when = when.replace(year=current.year + 1)
    return when - current <= LAST_DAY


def number(row, key):
    value = row.get(key)
    return value if isinstance(value, (int, float)) else None


def refusal(name, row, current):
    week, five = number(row, "wk"), number(row, "h5")
    rule = orch_home.usage_rule(name)
    if rule.get("week") == "stop" and week is not None and week >= WEEK_STOP:
        return f"{name} 週用量 {week:.0f}%，重設前不派"
    if rule.get("week") == "last-day" and week is not None and week >= WEEK_STOP and not reset_within_day(row, current):
        return f"{name} 週用量 {week:.0f}%，距重設超過一天，換帳號"
    if rule.get("five_hour") and five is not None and five >= FIVE_HOUR_STOP:
        return f"{name} 五小時用量 {five:.0f}%，先不續派"
    return ""


def spare(rule, row, current):
    """An account with keep_week takes new work first only while it has room to spare, and only with a usage row."""
    keep = rule.get("keep_week")
    week = number(row, "wk")
    return bool(row) and (week is None or week < keep or reset_within_day(row, current))


def choose_claude(rows, current):
    names = orch_home.account_names()
    keepers = [n for n in names if isinstance(orch_home.usage_rule(n).get("keep_week"), (int, float))]
    for name in names:
        row = rows.get(name, {})
        if name in keepers and not spare(orch_home.usage_rule(name), row, current):
            continue
        if not refusal(name, row, current):
            return name, ""
    for name in keepers:
        row = rows.get(name, {})
        if row and not refusal(name, row, current):
            return name, ""
    reasons = []
    for name in names:
        row = rows.get(name, {})
        why = refusal(name, row, current)
        if not why and name in keepers:  # passed over only because it keeps room or has no usage row yet
            why = f"{name} 留著備用（週用量已過 keep_week，或還沒有用量資料）"
        reasons.append(why or f"{name} 沒有被選上")
    return "", "；".join(reasons)


def main(argv):
    kind = argv[1] if len(argv) > 1 else "claude"
    bin_name = argv[2] if len(argv) > 2 else ""
    rows, current = usage_rows(), datetime.now()
    if kind == "claude" and not bin_name:
        chosen, why = choose_claude(rows, current)
        if not chosen:
            count = len(orch_home.account_names())
            print(f"{'兩個' if count == 2 else f'{count} 個'} Claude 帳號都不能派：{why}" if count > 1 else f"Claude 帳號不能派：{why}")
            return 3
        print(chosen)
        return 0
    name = orch_home.who(bin_name) or bin_name or kind
    why = refusal(name, rows.get(name, {}), current)
    if why:
        print(why)
        return 3
    print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
