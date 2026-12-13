#!/usr/bin/env python3
"""Fail-closed PR evidence gate. Local receipts are audit evidence, not an auth boundary: permission to merge comes from
the user saying so in the conversation, and nothing on this machine can prove that.

pr-gate.sh N [owner/repo] [--mode review|merge] [--response]
Reads ORCH_ROOT/.orch/reviews/pr-N-codereview-round*.md and pr-N-security*.md. --response prints Review
response lines required in the PR, after validating the evidence (no GitHub writes).
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if os.path.dirname(os.path.dirname(os.path.abspath(__file__))) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # skills/orch: ports and adapters
import adapters  # noqa: E402


class GateError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise GateError(message)


# The forge settings.json picks (adapters/). gh() is the one door to it, and the name tests patch.
FORGE = adapters.load("forge", run=lambda *cmd, **kw: subprocess.run(list(cmd), capture_output=True, text=True,
                                                                     timeout=45, check=False))


def gh(method, *args):
    p = getattr(FORGE, method)(*args)
    require(p.returncode == 0, "GitHub 查詢失敗，不能使用快取放行")
    return json.loads(p.stdout)


def digest(data):
    return hashlib.sha256(data).hexdigest()


# Review files are written by people and agents: the verdict, the reviewed head and the fields after a review are
# read the same way here, in rev_gate and on the board. Looser on form only; what passes is unchanged.
PASSED = re.compile(r"^結論：通過(?:$|[ （(：:，,。；;])")
REVIEWED_HEAD = re.compile(r"(?m)^[ \t]*(?:[-*•][ \t]*)?\*{0,2}受審 head\*{0,2}[ \t]*[：:][ \t]*`?([0-9a-f]{40})`?[ \t]*$")
REVIEW_TEMPLATE = ("審查檔最小格式（run-review.sh 會照這樣寫）：\n"
                   "結論：通過\n"
                   "受審 head：<PR head 的 40 位 sha>\n"
                   "<發現與說明>")


def verdict(text):
    """The first non-empty line when it is '結論：…' (main's rule), else None. Nothing above the verdict is skipped:
    a heading or comment there would make which line decides a guess."""
    first = next((line.strip() for line in str(text).splitlines() if line.strip()), "")
    return first if first.startswith("結論：") else None


def passed(text):
    v = verdict(text)
    return bool(v and PASSED.match(v))


def reviewed_heads(text):
    """The distinct heads a review says it reviewed, in order."""
    return list(dict.fromkeys(REVIEWED_HEAD.findall(str(text))))


def review_response(body):
    section = re.search(r"(?m)^## Review 回應[ \t]*\n([\s\S]*?)(?=^## |\Z)", body)
    require(section is not None, "缺 Review 回應")
    require(section.group(1).strip(), "Review 回應是空的：有疑慮的發現要寫怎麼處理或為什麼不改")
    return section.group(1)


def check_review_head(text, name, current_head, body):
    heads = reviewed_heads(text)
    require(heads, f"{name} 沒寫受審 head，請用 run-review.sh 重新審查\n{REVIEW_TEMPLATE}")
    require(len(heads) == 1, f"{name} 寫了 {len(heads)} 個不同的受審 head（{'、'.join(h[:8] for h in heads)}），"
                             "一份審查只能審一個版本：留下真正審的那個，或重新審查")
    reviewed_head = heads[0]
    if reviewed_head == current_head:
        return reviewed_head
    heading = f"### 審查後修改 {reviewed_head}..{current_head}"
    response = review_response(body)
    note = re.search(rf"(?m)^{re.escape(heading)}[ \t]*\n([\s\S]*?)(?=^#{{1,3}} |\Z)", response)
    require(note is not None, f"{name} 受審版本不同；請在 Review 回應加「{heading}」，列出修改與驗證，或重新審查")
    for field in ("修改", "驗證"):
        entry = re.search(rf"(?m)^[ \t]*[-*•][ \t]*\*{{0,2}}{field}\*{{0,2}}[ \t]*[：:][ \t]*(\S[^\n]*)$", note.group(1))
        require(entry is not None and entry.group(1).strip() not in ("TODO", "TBD", "待填", "已處理", "同上"),
                f"{heading} 缺具體的「- {field}：…」")
    return reviewed_head



def git(root, *args):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60, check=False)
    return p.stdout if p.returncode == 0 else None


def same_pr_content(root, number, reviewed, current):
    """Only main was merged in since the review: the PR's own diff against its merge base is unchanged."""
    if git(root, "fetch", "-q", "origin", "main", f"pull/{number}/head") is None:
        return False
    ids = []
    for head in (reviewed, current):
        base = git(root, "merge-base", "origin/main", head)
        diff = base and git(root, "diff", base.strip(), head)
        if not diff:
            return False
        p = subprocess.run(["git", "-C", str(root), "patch-id", "--stable"], input=diff,
                           capture_output=True, text=True, timeout=60, check=False)
        ids.append(p.stdout.split()[0] if p.returncode == 0 and p.stdout else None)
    return ids[0] is not None and ids[0] == ids[1]

def review_files(root, number, current_head, body, prefix=""):
    """At least one code review and one security review on file; line 1 is the verdict. prefix "<repo>-" for a PR in
    another repo: its reviews sit in this board's .orch/reviews as <repo>-pr-N-*.md."""
    reviews = root / ".orch/reviews"
    out = []
    latest_heads = {}
    for kind, pattern in (("程式審查", f"{prefix}pr-{number}-codereview-round*.md"),
                          ("安全審查", f"{prefix}pr-{number}-security*.md")):
        files = sorted(reviews.glob(pattern))
        require(files, f"缺{kind}（.orch/reviews/{pattern}）")
        for f in files:
            found = verdict(f.read_text(encoding="utf-8"))
            require(found, f"{f.name} 的第一個非空行不是「結論：…」\n{REVIEW_TEMPLATE}")
            out.append((kind, f.name, found.removeprefix("結論：")))
        latest = max(files, key=lambda f: f.stat().st_mtime)
        require(passed(latest.read_text(encoding="utf-8")), f"最新的{kind} {latest.name} 不是「結論：通過」")
        latest_heads[latest.name] = check_review_head(latest.read_text(encoding="utf-8"), latest.name, current_head, body)
    # A note in the PR body is not a review: a stale head needs another passing review on the current head.
    for name, head in latest_heads.items():
        require(head == current_head or current_head in latest_heads.values()
                or (not prefix and same_pr_content(root, number, head, current_head)),
                f"{name} 審的是舊版 {head}，PR 目前是 {current_head}，之後的修改沒有任何審查涵蓋；請重新審查")
    return out


def other_repo_prefix(repo, board_repo):
    """'' for the board's own repo, else '<repo name>-' (the review file prefix run-review notes use for other repos)."""
    if not board_repo or str(repo).lower() == str(board_repo).lower():
        return ""
    return str(repo).rsplit("/", 1)[-1].lower() + "-"


def validate(root, number, repo, mode="review", print_response=False, prefix=""):
    require(mode == "review", "這裡只查證據，不判斷 merge 授權：授權以 user 明示為準")
    fields = "number,body,state,isDraft,headRefOid,baseRefOid,baseRefName,mergeStateStatus,reviewDecision,statusCheckRollup"
    info = gh("pr_view", number, repo, fields)
    found = review_files(root, number, info["headRefOid"], info["body"], prefix)
    lines = [f"- {kind}：{name}；結論={verdict}" for kind, name, verdict in found]
    if print_response:
        return "## Review 回應\n" + "\n".join(lines)
    require(info["state"] == "OPEN" and info["isDraft"] is False, "PR 必須 OPEN 且非 draft")
    require(info["baseRefName"] == "main" and info["mergeStateStatus"] == "CLEAN", "PR 必須同步 main 且 CLEAN（UNKNOWN 也拒絕）")
    body = info["body"]
    review_response(body)
    checks = info["statusCheckRollup"]
    require(isinstance(checks, list) and checks, "沒有 CI checks，不能視為綠燈")
    passed = 0
    for check in checks:
        if "conclusion" in check:
            done = check.get("status") == "COMPLETED"
            ok = done and check.get("conclusion") in ("SUCCESS", "SKIPPED")
            passed += done and check.get("conclusion") == "SUCCESS"
        else:
            ok = check.get("state") == "SUCCESS"
            passed += ok
        name = check.get("name", check.get("context", "unknown"))
        # An unrelated red may merge when the PR body records it on one line.
        require(ok or re.search(rf"(?m)^.*無關.*{re.escape(name)}", body), f"CI 未通過：{name}（無關的紅請在 PR 記一行）")
    require(passed > 0, "CI 全部被略過，沒有任何成功的工作，不能視為綠燈")
    require(info["reviewDecision"] in ("", "APPROVED"), "required review 尚未通過")
    # Read back the same refs: never bless a head that changed during this gate.
    fresh = gh("pr_view", number, repo, "headRefOid,baseRefOid")
    require(all(fresh[k] == info[k] for k in ("headRefOid", "baseRefOid")), "查證期間提交版本改變")
    return f"READY ({mode}) #{number} head={info['headRefOid']} base={info['baseRefOid']}"


def board_defaults():
    """repo and repo_dir of the board this machine runs on (ORCH_BOARD, else the bp use pointer); empty when there is none."""
    board = os.environ.get("ORCH_BOARD")
    if not board:
        state = Path(os.environ.get("ORCH_STATE_DIR") or "~/.cache/orchestrator").expanduser()
        try:
            board = (state / "board-path").read_text().splitlines()[0].strip()
        except (OSError, IndexError):
            return "", ""
    try:
        d = json.loads(Path(board).expanduser().read_text())
    except (OSError, ValueError):
        return "", ""
    if not isinstance(d, dict):
        return "", ""
    cfg = d.get("cfg") if isinstance(d.get("cfg"), dict) else {}
    return str(d.get("repo") or ""), str(cfg.get("repo_dir") or "")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("number", type=lambda s: int(s.lstrip("#")))
    p.add_argument("repo", nargs="?")
    p.add_argument("--mode", choices=("review", "merge"), default="review")
    p.add_argument("--response", action="store_true")
    a = p.parse_args()
    try:
        board_repo, board_root = board_defaults()
        repo = a.repo or board_repo or gh("repo_view", "nameWithOwner")["nameWithOwner"]
        root = os.environ.get("ORCH_ROOT") or board_root or "."
        print(validate(Path(root), a.number, repo, a.mode, a.response, other_repo_prefix(repo, board_repo)))
        return 0
    except (GateError, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as e:
        print(f"NOT READY: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
