
import fcntl, glob, hashlib, json, os, re, shlex, subprocess, sys, tempfile, time, traceback, unicodedata
from collections import Counter
from html import escape as html_escape
from datetime import datetime, timedelta, timezone
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__
import herdr_watch  # noqa: E402
import orch_home  # noqa: E402
import orch_events  # noqa: E402
import release_workers  # noqa: E402
import result_gate  # noqa: E402
import rev_gate  # noqa: E402
import stop_metrics  # noqa: E402
import stuck_watch  # noqa: E402
from text_safety import LOCAL_PATH, phone_text, check_text as validate_text  # noqa: E402

if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))  # skills/orch: ports and adapters
import adapters  # noqa: E402

# The terminal and the forge settings.json picks (adapters/). Their commands still run through sh(), looked up at call
# time, so a test that patches board.sh sees the same argv as before.
TERMINAL = adapters.load("terminal", run=lambda *a, **kw: sh(*a, **kw))
FORGE = adapters.load("forge", run=lambda *a, **kw: sh(*a, **kw))

TEMPLATE = os.path.join(HERE, "..", "templates", "kanban.html")
STATE_DIR = os.environ.get("ORCH_STATE_DIR") or os.path.expanduser(
    "~/.cache/orchestrator"
)
POINTER = os.path.join(STATE_DIR, "board-path")
TPE = datetime.now().astimezone().tzinfo  # the machine's own time zone
COLS = ("backlog", "todo", "prog", "rev", "done")
ALIAS = {
    "review": "rev",
    "in-review": "rev",
    "inreview": "rev",
    "in_review": "rev",
    "progress": "prog",
    "in-progress": "prog",
    "inprogress": "prog",
    "in_progress": "prog",
    "doing": "prog",
    "wip": "prog",
    "merged": "done",
    "closed": "done",
}
ACCOUNTS = tuple(orch_home.account_names())  # Claude accounts in dispatch order, from ~/.orch/accounts.json
USAGE_NAMES = tuple(orch_home.usage_order(orch_home.feature_on("other-agents")))  # the usage meters, in order
SHOWN_ACCOUNTS = tuple(sorted(ACCOUNTS, key=lambda n: USAGE_NAMES.index(n) if n in USAGE_NAMES else len(USAGE_NAMES)))
PRIMARY = orch_home.primary_account()  # what bp fills in and suggests for who=
RETIRED = orch_home.retired()  # tools no longer dispatched whose old cards stay valid
WHO = tuple(dict.fromkeys((*SHOWN_ACCOUNTS, "codex", *(r["name"] for r in RETIRED), "cursor", "agy", "我（claude）", "同事")))
WHO_ALIAS = {
    **orch_home.aliases(),
    "orch": "我（claude）",
    "我": "我（claude）",
    "claude": "我（claude）",
    "cursor-agent": "cursor",
    "antigravity": "agy",
}
KIND_WHO = {
    "codex": "codex",
    **{r["kind"]: r["name"] for r in RETIRED if r.get("kind")},
    "cursor": "cursor",
    "agy": "agy",
}  # herdr agent kind -> account (claude is ambiguous)
CHIP = {"決定": "要你決定", "看": "要你看", "確認": "要你確認", "處理": "要你處理"}
NEEDS_USER = ("prod", "secret", "delete", "money", "blocked", "customer")
TOOLS = ("codex", *SHOWN_ACCOUNTS, "cursor", "agy")
CARD_STATES = ("在跑", "等 orch", "等你", "等別的卡", "等日期", "沒人在做")  # a Done card has none
AGENT_STATES = ("blocked", "working", "done", "idle")  # an agent's tag, from herdr; also the order tags are shown in
LINE_MAX = 30  # full-width characters; a half-width one counts as half
AGENT_NAME = re.compile(r"(?<![\w-])(?:dev-|errand)[\w-]*")
REMOVED_LABEL = re.compile(r"(?:筆電結果|做到|舊補充|目前等|依賴|誰)\s*[：:]")
# A later report of these kinds makes a note written before it out of date. started/stage do not: orch writes the note first.
NOTE_ENDING_EVENTS = ("done", "blocked", "question", "pr-open", "idle-unreported")
RULE_CAP = 15
RULE_CHAR_CAP = 200
IDLE_WAKE_S = 2 * 3600
STRANDED_S = 15 * 60
WAITING_ON_OTHERS = re.compile(r"user|需要你|等你|要你|K\d+|#\d+|依賴|等 CI", re.I)
USER_SILENT_S = 30 * 60
BLOCKED_NOTIFY_S = 10 * 60
REVIEW_NOTIFY_S = 2 * 3600
SERIES_STOPWORDS = {"fix", "feat", "chore", "test", "tests", "the", "and", "for", "with", "main", "staging", "prod",
                    "web", "api", "issue", "bug", "run", "new", "agent", "low"}
EFFORT = {"s": 50, "m": 400, "l": 2000}
STAGE_ZH = {
    "dev": "開發中",
    "review-1": "第 1 輪 review",
    "review-2": "第 2 輪 review",
    "simplify": "simplify",
    "security": "security review",
    "security-independent": "獨立 security review",
    "qa": "手動 QA",
    "pre-push": "pre-push 檢查",
    "pr-open": "PR 已開",
    "blocked": "卡住：有問題要回",
    "done": "做完了",
}
FINISHED = ("done", "pr-open")
CARD_KEYS = {
    "k", "s", "t", "d", "who", "a", "tools",
    "prs", "prst", "prci", "pronly", "odone", "l",
    "dep", "wait", "do", "e", "after", "step",
    "dec", "dec_meta", "w", "ci", "sz", "gen",
    "on", "draft", "do_auto", "wait_auto", "flag",
    "stage_ev", "ev", "res_path", "cwd", "at", "lgtm",
    "review_request", "review_question", "review_suspended",
    "prfacts", "note_at", "result_sources", "saved_results",
    "launch", "cleanup_on_done", "cleanup_pending", "keep", "sp", "worker_saved",
    "new_scope", "tested", "xprs", "rest", "est", "ws", "spec", "spec_ok", "by_agent", "split",
}
USAGE_SRC = {r["name"]: r["usage"] for r in RETIRED if r.get("usage")}  # board name -> usage.sh name
# Lines that are not reviewed by a human: lockfiles, drizzle snapshots, test snapshots, generated code.
GENERATED = re.compile(
    r"(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock)$|/drizzle/meta/|__snapshots__/|\.snap$|(^|/)generated/|\.gen\."
)
PENDING_WORDS = re.compile(r"等你說|跑中|重跑中|審完才|進行中|等 CI|還在")
PR_FIELDS = "number,title,state,isDraft,mergeStateStatus,baseRefName,headRefName,headRefOid,reviewDecision,files,statusCheckRollup,mergedAt,author,assignees"
# The slow part of PR_FIELDS (files, checks and merge state make `gh pr list` take seconds); open_prs with a cache
# lists only PR_LIGHT each tick and fetches PR_HEAVY for the PRs that changed or still have checks running.
PR_HEAVY = ("files", "statusCheckRollup", "mergeStateStatus")
PR_LIGHT = ",".join(f for f in PR_FIELDS.split(",") if f not in PR_HEAVY)
PR_HEAVY_MAX = 4  # more PRs than this to refresh in one tick: one full list is cheaper
PR_FULL_EVERY = 600  # seconds; a full list also runs whenever a PR leaves the open set (main moved)
PR_SNAPSHOT_FRESH = 90  # seconds a tick's PR snapshot serves bp check
USAGE_EVERY = 600  # seconds between usage.sh reads in tick
PAGE_LOG_MAX = 40
PAGE_DONE_MAX = 20
PAGE_BYTE_LIMIT = (
    220 * 1024
)  # strictly below this UTF-8 size; never silently drop live cards
PAGE_SCHEMA = 2
STATE_MAX_LINES = 60  # orch-state.md is read back after every compact: longer and it contradicts itself 
# text that keeps the user on the hook; `bp decide` removes it once the user has decided
USER_WAIT = re.compile(
    r"等 ?(user|你)|要你|提醒|再問|問 ?(user|你)|user ?(決定|說|回)|(待|要|等)決定|決定要|要不要|選哪"
)
WAITER_GRACE = 180  # a waiter that exited cleanly this long ago without a restart gets the 監看已停 banner
REWAKE_FRESH = 2 * 86400  # rewake.json older than this: the Stop hook is not the waiter any more
# the waiter is the asyncRewake Stop hook (hooks/board-watch-rewake.py); orch never starts one by hand
WAITER_HOW = "監看由 Stop hook（board-watch-rewake.py）在回合結束時自動開：直接結束這個回合，不要自己開監看"
SETTLE = 20  # seconds the waiter keeps collecting after the first "now" item, so one turn handles the batch
DAEMON_IDLE_EXIT = (
    6 * 3600
)  # the daemon stops after this long with no waiter (orch's session is gone)


def now(fmt="%m-%d %H:%M"):
    return datetime.now(TPE).strftime(fmt)


def sh(*cmd, timeout=60, env=None, cwd=None):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL, cwd=cwd
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return subprocess.CompletedProcess(cmd, 1, "", type(e).__name__)


def kid(t):
    return f"K{t['k']}"


def prs_of(t):
    return [int(n) for n in t.get("prs") or []]


def pr_state(t, n):
    return (t.get("prst") or {}).get(str(n), "")


def primary_pr(t):
    """The PR the card's CI/size/stack fields describe: the first one still open, else the last one."""
    ns = prs_of(t)
    return next(
        (n for n in ns if pr_state(t, n) not in ("merged", "closed")),
        ns[-1] if ns else None,
    )


def card_of_pr(d, n, exclude=None):
    hits = [t for t in d["tasks"] if n in prs_of(t) and t is not exclude]
    return next((t for t in hits if t["s"] != "done"), hits[0] if hits else None)


def attach_pr(d, t, n):
    """One PR belongs to one card: refuse a PR another card already holds."""
    other = card_of_pr(d, n, exclude=t)
    if other:
        sys.exit(
            f"#{n} 已掛在 {label(other)}：一個 PR 只能屬於一張卡（先 bp set {kid(other)} prs=<其他 PR> 拿掉）"
        )
    if n not in prs_of(t):
        t["prs"] = prs_of(t) + [n]


def label(t):
    return f"{kid(t)} {t['t']}"


