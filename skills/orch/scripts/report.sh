#!/bin/bash
# usage: report.sh <kind> "<白話一句>" [--card K12] [--stage S] [--result <url|/abs/path>] [--pr N] [--needs 決定|看|無]
#        done also: --status 做完|做完但有疑慮|卡住|缺資料 --verify "<指令>：<結果>" --rest 無|<還沒做的> --risk 無|<風險>
#        (or the same four as 狀態：/驗證：/尚餘 scope：/風險： lines in the status file; a missing one is refused)
# The one line every 小弟 runs to report: appends to the events file launch.sh set for this pane (the board's, for a real
# card), else $ORCH_EVENTS, else <main checkout>/.orch/events.jsonl.
# kind = started | stage | blocked | done | pr-open | question. See orch_events.py --help.
exec python3 "$(dirname "$0")/orch_events.py" "$@"
