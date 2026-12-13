#!/usr/bin/env python3
"""What `bp move … rev` demands of a card besides "nobody is working": review evidence for PRs in any repo, and a hands-on
test for UI cards. Reviews live in <main>/.orch/reviews: pr-N-security*.md for the board's repo, <repo>-pr-N-security*.md
for the others, line 1 the verdict and a `受審 head：<sha>` line, both written by run-review.sh.
"""
import glob
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pr_gate

if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # skills/orch: ports and adapters
import adapters  # noqa: E402

# The forge settings.json picks (adapters/), asked live for PRs outside the board's repo.
FORGE = adapters.load("forge", run=lambda *cmd, **kw: subprocess.run(list(cmd), capture_output=True, text=True,
                                                                     timeout=30, check=False))

PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
XPR = re.compile(r"([\w.-]+/[\w.-]+)#(\d+)")
UI_CARD = re.compile(r"(?<![A-Za-z])UI(?![A-Za-z])|(?<![A-Za-z])web(?![A-Za-z])|前端|頁面|分頁|管理頁|畫面|dashboard|看板|mockup|截圖|手機版", re.I)


def other_repo_prs(t, board_repo):
    """[(owner/repo, number)] named by the card's link or its xprs field. The board itself only tracks board_repo's PRs."""
    found = PR_URL.findall(str(t.get("l") or "")) + XPR.findall(str(t.get("xprs") or ""))
    return list(dict.fromkeys((repo, int(n)) for repo, n in found if repo.lower() != str(board_repo).lower()))


def latest_security(reviews, prefix, n):
    files = glob.glob(os.path.join(reviews, f"{prefix}pr-{n}-security*.md"))
    if not files:
        return None
    with open(max(files, key=os.path.getmtime), encoding="utf-8") as f:
        return f.read()


def review_gap(reviews, prefix, n, head, name, root=None):
    """Why this PR's security review does not cover `head`; "" when it does. head None: unknown, nothing to compare.
    root: the PR's checkout, where a head that only merged main counts as reviewed, same as the merge gate."""
    text = latest_security(reviews, prefix, n)
    if text is None:
        return f"{name} 沒有安全審查紀錄（.orch/reviews/{prefix}pr-{n}-security*.md）"
    if not pr_gate.passed(text):
        return f"{name} 最新的安全審查不是通過"
    if not head:
        return ""
    reviewed = pr_gate.reviewed_heads(text)
    if not reviewed:
        return f"{name} 的安全審查沒記受審 head，對不上目前版本：用 run-review.sh 重審"
    if head not in reviewed:
        try:
            if root and pr_gate.same_pr_content(Path(root), n, reviewed[-1], head):
                return ""
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return f"{name} 的安全審查審的是 {reviewed[-1][:8]}，PR 目前是 {head[:8]}：重審"
    return ""


def ci_gap(checks, name):
    if not isinstance(checks, list) or not checks:
        return f"{name} 沒有 CI 結果"
    passed = 0
    for c in checks:
        conclusion = c.get("conclusion") if "conclusion" in c else c.get("state")
        finished = c.get("status", "COMPLETED") == "COMPLETED"
        if not finished or conclusion in (None, "", "PENDING", "EXPECTED"):
            return f"{name} CI 跑中"
        if conclusion not in ("SUCCESS", "SKIPPED", "NEUTRAL"):
            return f"{name} CI 紅：{c.get('name') or c.get('context') or '?'}"
        passed += conclusion == "SUCCESS"
    return "" if passed else f"{name} CI 全部被略過"


def other_repo_gaps(reviews, repo, n):
    """A PR outside the board's repo, asked live: the board has no cached facts for it. Unknown blocks, never passes."""
    name = f"{repo}#{n}"
    try:
        r = FORGE.pr_view(n, repo, "state,isDraft,headRefOid,statusCheckRollup")
        info = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        info = None
    if not isinstance(info, dict):
        return [f"{name} 查不到，不能確認（repo 不對就 bp set Kn xprs=owner/repo#N）"]
    if info.get("state") != "OPEN":
        return []  # merged or closed: its evidence was the merge gate's job
    if info.get("isDraft"):
        return [f"{name} 還是 draft"]
    prefix = repo.rsplit("/", 1)[1].lower() + "-"
    return [g for g in (ci_gap(info.get("statusCheckRollup"), name),
                        review_gap(reviews, prefix, n, info.get("headRefOid"), name)) if g]


def ui_gap(t):
    if UI_CARD.search(str(t.get("t", ""))) and not str(t.get("tested") or "").strip():
        return f'UI 卡片沒有 orch 親測紀錄：親手測過後 bp set K{t["k"]} tested="做了什麼"'
    return ""
