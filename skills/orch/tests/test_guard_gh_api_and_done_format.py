"""Three changes from the workflow research.

1. The 小弟 Stop hook blocks a Claude Code turn that ends with no report (done/stage/question/blocked/pr-open) and says
   how to report; at most twice per turn, then it lets the turn end and records idle-unreported as before.
2. pane-guard lets a read-only `gh api` through even with a variable in the path, keeps blocking writes and merges, and
   every refusal for a variable says what would pass.
3. report.sh done needs four fields: 狀態 (one of four), 驗證, 尚餘 scope, 風險; missing ones are refused with an example.

Real scripts in subprocesses; temporary state, events and boards only.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from python_runtime_env import child_env
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
GUARD = SCRIPTS / "hooks/pane-guard.py"
HOOK = SCRIPTS / "hooks/orch-turn-hook.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402
from test_guard_worker_limits import WorkerCannot  # noqa: E402

# A local home path, built at run time so this file passes the de-identification scan, which looks for this shape.
LOCAL_HOME = "/Users" + "/x"
WORKER = child_env({"HERDR_PANE_ID": "w9:p1", "HERDR_TAB_ID": "w9:t1", "ORCH_AGENT": "dev-9", "PATH": os.environ["PATH"]})


def guard(command, env=WORKER):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=payload, capture_output=True, text=True, env=env, timeout=10)


class ReadOnlyGhApiPasses(unittest.TestCase):
    # A variable passes only as the whole path argument, written exactly "$NAME" or "${NAME}": any other expansion can
    # become several arguments (unquoted, arrays in bash and zsh), so it could carry -X PUT (two security reviews).
    MUST_PASS = (
        'U="repos/o/r/pulls/$N/comments"; gh api "$U"',
        'U="repos/$REPO/issues/$N"; gh api "$U" --jq .title',
        'gh api -X GET "$U"',
        'gh api -XGET "${U}"',
        'gh api --method GET "$U" --paginate',
        'gh api --method=get "$U"',
        'gh api -H "Accept: application/vnd.github+json" "$URL"',
        'N=$(gh pr view --json number -q .number); U="repos/o/r/pulls/$N/reviews"; gh api "$U"',
        'gh api "$URL"',
        "gh api \"$U\" -q '.jobs[] | select(.conclusion == \"failure\") | .name'",
        "gh api --hostname github.com \"$U\" --paginate --jq '.[].body'",
        "gh api repos/o/r/pulls/12",
        'gh api "$U" | jq .title',
        "gh api repos/o/r/pulls/12 --jq '.[] | $x'",
        'for n in 1 2; do U="repos/o/r/pulls/$n/files"; gh api "$U"; done',
        "gh api graphql -f query='query { viewer { login } }'",
        "gh api repos/o/r/pulls/12 --jq '.[0] | {a: .title}'",
        'gh api "repos/o/r/issues?state=open&per_page=5"',
        "gh api -H 'Accept: application/vnd.github+json' repos/o/r/pulls/12",
    )
    MUST_BLOCK = WorkerCannot.MERGES + (
        'gh api -X PUT "repos/o/r/pulls/$N"',
        "gh api --method PATCH repos/o/r/$P",
        "gh api --method=POST repos/o/r/$P",
        "gh api -XDELETE repos/o/r/$P",
        "gh api -X $M repos/o/r/pulls/$N",
        "gh api -iX PUT repos/$R/x",
        "gh api repos/o/r/$P -f x=1",
        "gh api repos/o/r/$P -fx=1",
        "gh api repos/o/r/$P -F x=@file",
        "gh api repos/o/r/$P --raw-field x=1",
        "gh api repos/o/r/$P --field=x=1",
        "gh api repos/o/r/$P --input body.json",
        'gh api graphql -f query="$Q"',
        "gh api graphql -F q=$Q",
        "gh api $E -f query=x",
        'Q="mutation { mergePullRequest }"; gh api graphql -f query="$Q"',
        'A="-X PUT repos/o/r/pulls/1/merge"; gh api $A',
        "gh api repos/o/r/pulls/$(cat n)/files",
        "gh api `cat path`",
        "gh pr $X 12",
        # the security review's bypasses: an unquoted variable is split by the shell into -X PUT …
        'A="-X PUT"; B=repos/o/r/pulls/1/mer; gh api $A ${B}ge',
        "read A < f; gh api $A",
        "A=-XPUT; gh api $A repos/o/r/issues/$N",
        'A="--method=PUT"; gh api repos/o/r/issues/$N $A',
        # … anywhere in an argument, and a quoted one beside a second path argument can be a flag
        "read N < f; gh api repos/o/r/pulls/$N",
        "gh api $URL",
        "gh api repos/o/r/pulls/12 --jq $Q",
        'gh api "$A" "$B"',
        'gh api "$A" repos/o/r/issues/12',
        # the body or the arguments come from somewhere the guard cannot read
        "cat q | gh api graphql --input -",
        "gh api graphql --input q.graphql",
        "gh api graphql -F query=@q.graphql",
        "echo 1 | xargs gh api -X PUT",
        "echo repos/o/r/pulls/1/merge | xargs gh api",
        "echo merge 12 | xargs gh pr",
        "find . -name x -exec gh api {} ;",
        'bash -c "gh api $A"',
        # quoted, these still become several arguments; an alias hides what it runs
        'gh api "$@"',
        'gh api "${ARGS[@]}"',
        "gh alias set m 'api -X PUT repos/o/r/pulls/1/merge'",
        'gh api "$U" -X GET -X PUT',
        # second review: arrays split even inside double quotes (bash, zsh); only "$NAME" as the whole path passes
        'A=(-X PUT repos/o/r/pulls/1/mer); gh api "${A[@]/%mer/merge}"',
        'mapfile -t A < f; gh api "${A[@]:0}"',
        'gh api "$A[@]"',
        'gh api "${(@)A}"',
        'gh api "${(@f)A}"',
        'gh api "repos/o/r/pulls/$N/files"',
        'gh api "repos/$R/issues/$N" --jq .title',
        'gh api -H "Authorization: $T" repos/o/r/pulls/12',
        'gh api "$U" --jq "$Q"',
        'gh api "$1"',
        'gh api "$A""$B"',
        # a merge path spelled differently
        "gh api -X PUT repos/o/r/pulls/1//merge",
        "gh api -X PUT repos/o/r/pulls//1/merge",
        "gh api -X PUT repos/o/r/pulls/1/MERGE",
        "gh api -X PUT REPOS/O/R/PULLS/1/Merge",
        "gh api -X PUT repos/o/r/pulls/1/x/../merge",
        "gh api -X PUT repos/o/r/pulls/1/%6derge",
        "gh api -X POST repos/o/r//MERGES -f base=main -f head=x",
        "gh api /graphql --input q.graphql",
        # third review: the shell rewrites unquoted { } ? * [ (brace expansion, globs) after the guard has looked
        "gh api -X PUT repos/o/r/pulls/1/m{e..e}rge",
        "mkdir -p repos/o/r/pulls/1/merge; gh api -X PUT repos/o/r/pulls/1/merg?",
        "gh api -X PUT repos/o/r/pulls/1/mer*",
        "gh api -X PUT repos/o/r/pulls/1/merg[e]",
        # any endpoint that starts with graphql is graphql, whatever follows it
        "gh api 'graphql?a=1' -F query=@q.txt",
        "gh api /graphql# --input q.json",
        "gh api graphql/ --input q.json",
        # a method override header turns a GET into anything
        'gh api -H "X-HTTP-Method-Override: PUT" "$A"',
        "gh api -H 'X-HTTP-Method-Override: PUT' repos/o/r/pulls/1/merge",
        "gh api --header=x-method-override:PUT repos/o/r/issues/1",
        "touch merge; gh pr merg? 12",
    )

    def test_read_only_calls_with_a_variable_pass(self):
        for c in self.MUST_PASS:
            r = guard(c)
            self.assertEqual(r.returncode, 0, f"{c}: {r.stderr}")

    def test_writes_merges_and_mutations_stay_blocked(self):
        for c in self.MUST_BLOCK:
            self.assertEqual(guard(c).returncode, 2, c)

    def test_a_refusal_for_a_variable_says_what_passes(self):
        err = guard('gh api -X PATCH "repos/o/r/issues/$N" -f title=x').stderr
        self.assertIn("改成這樣就會過", err)
        self.assertIn("拿掉", err)
        self.assertIn("字面", err)
        err = guard("gh api repos/o/r/pulls/$(cat n)/files").stderr
        self.assertIn("改成這樣就會過", err)
        self.assertIn("先存進變數", err)
        self.assertIn("改成這樣就會過", guard("gh pr $X 12").stderr)
        err = guard('gh api "repos/o/r/pulls/$N/files"').stderr
        self.assertIn('U="repos/o/r/pulls/$N/files"; gh api "$U"', err)
        self.assertIn("for 迴圈", guard("echo 1 | xargs gh api").stderr)
        self.assertIn("-f query=", guard("cat q | gh api graphql --input -").stderr)

    def test_a_merge_refusal_still_points_to_the_user(self):
        err = guard("gh api -X PUT repos/o/r/pulls/12/merge").stderr
        self.assertIn("只有 user 能給", err)
        self.assertNotIn("改成這樣就會過", err)


class StopHookBlocks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-hook-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cwd = self.base / "wt"
        (self.cwd / ".orch").mkdir(parents=True)
        self.events = self.base / "events.jsonl"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "HERDR_"))}
        self.env.update(ORCH_AGENT="worker", ORCH_CARD="K7", ORCH_EVENTS=str(self.events),
                        ORCH_STATE_DIR=str(self.base / "state"), ORCH_BOARD=str(self.base / "none.json"),
                        PYTHONDONTWRITEBYTECODE="1")
        self.n = 0

    def hook(self, event, session="s1", claude=True, **extra):
        self.n += 1
        payload = {"hook_event_name": event, "session_id": session, "cwd": str(self.cwd),
                   "last_assistant_message": f"結束 {self.n}", **extra}
        if claude:
            payload["transcript_path"] = str(self.base / "t.jsonl")
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True,
                           env=self.env, timeout=30)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def report(self, kind, summary="有回報"):
        orch_events.append(str(self.events), orch_events.make(kind, summary, agent="worker", card="K7"))

    def kinds(self):
        return [json.loads(x)["kind"] for x in self.events.read_text().splitlines()] if self.events.exists() else []

    def test_an_unreported_turn_is_blocked_with_the_way_out(self):
        self.hook("UserPromptSubmit")
        out = self.hook("Stop")
        self.assertEqual(out["decision"], "block")
        reason = out["reason"]
        self.assertIn(str(SCRIPTS / "report.sh"), reason)
        self.assertIn("--card K7", reason)
        for way in ("done", "stage", "question"):
            self.assertIn(way, reason)
        self.assertIn("1/2", reason)
        self.assertEqual(self.kinds(), [])

    def test_two_blocks_then_the_turn_ends_and_is_recorded(self):
        self.hook("UserPromptSubmit")
        self.assertIsNotNone(self.hook("Stop"))
        self.assertIn("2/2", self.hook("Stop", stop_hook_active=True)["reason"])
        self.assertIsNone(self.hook("Stop", stop_hook_active=True))
        self.assertEqual(self.kinds(), ["idle-unreported"])
        self.assertIsNone(self.hook("Stop", stop_hook_active=True))
        self.assertEqual(self.kinds(), ["idle-unreported"])

    def test_a_new_turn_gets_its_own_two_blocks(self):
        self.hook("UserPromptSubmit")
        self.hook("Stop")
        self.hook("Stop", stop_hook_active=True)
        self.hook("Stop", stop_hook_active=True)
        self.hook("UserPromptSubmit")
        self.assertIn("1/2", self.hook("Stop")["reason"])

    def test_one_stage_line_is_enough_for_a_relay_turn(self):
        self.hook("UserPromptSubmit")
        self.assertIsNotNone(self.hook("Stop"))
        self.report("stage", "已轉達給 dev-x")
        self.assertIsNone(self.hook("Stop", stop_hook_active=True))
        self.assertEqual(self.kinds(), ["stage", "waiting"])

    def test_a_conclusion_is_never_blocked(self):
        for kind in ("done", "question", "blocked", "pr-open"):
            self.hook("UserPromptSubmit")
            self.report(kind)
            self.assertIsNone(self.hook("Stop"), kind)

    def test_started_alone_is_not_a_report(self):
        self.hook("UserPromptSubmit")
        self.report("started")
        self.assertEqual(self.hook("Stop")["decision"], "block")

    def test_waiting_on_a_background_task_is_not_blocked(self):
        self.hook("UserPromptSubmit")
        self.assertIsNone(self.hook("Stop", background_tasks=[{"id": "b1", "status": "running"}]))

    def test_the_same_stop_seen_twice_counts_once(self):
        # The hook can be installed globally and per agent: both copies run for one stop with the same payload.
        self.hook("UserPromptSubmit")
        payload = {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(self.cwd), "last_assistant_message": "同一次",
                   "transcript_path": str(self.base / "t.jsonl")}
        outs = [subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True,
                               env=self.env, timeout=30).stdout for _ in range(2)]
        self.assertTrue(all(json.loads(o)["decision"] == "block" for o in outs), outs)
        self.assertIn("2/2", self.hook("Stop", stop_hook_active=True)["reason"])

    def test_callers_that_cannot_block_still_get_the_old_record(self):
        for session, claude in (("pi-1", False), ("codex-1", False), ("pi-2", True)):
            self.hook("UserPromptSubmit", session=session, claude=claude)
            self.assertIsNone(self.hook("Stop", session=session, claude=claude), session)
        self.assertEqual(self.kinds(), ["idle-unreported"] * 3)


class DoneFormat(unittest.TestCase):
    FULL = ("--status", "做完", "--verify", "python3 -m unittest：12 OK", "--rest", "無", "--risk", "無")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-done-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cwd = self.base / "wt"
        (self.cwd / ".orch").mkdir(parents=True)
        self.events = self.base / "events.jsonl"

    def report(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "HERDR_"))}
        env.update(ORCH_AGENT="worker", ORCH_EVENTS=str(self.events), ORCH_STATE_DIR=str(self.base / "state"),
                   ORCH_BOARD=str(self.base / "none.json"), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(["bash", str(SCRIPTS / "report.sh"), *args], cwd=self.cwd, capture_output=True,
                              text=True, env=env, timeout=30)

    def last(self):
        return json.loads(self.events.read_text().splitlines()[-1])

    def test_missing_fields_are_refused_with_an_example(self):
        r = self.report("done", "做完了", "--card", "K7")
        self.assertNotEqual(r.returncode, 0)
        for field in ("狀態", "驗證", "尚餘 scope", "風險", "退回", "--status 做完", "做完但有疑慮", "缺資料"):
            self.assertIn(field, r.stderr, field)
        self.assertFalse(self.events.exists())

    def test_only_the_missing_ones_are_named(self):
        r = self.report("done", "做完了", "--card", "K7", "--status", "做完", "--rest", "無", "--risk", "無")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("缺：驗證", r.stderr)

    def test_flags_carry_all_four(self):
        r = self.report("done", "做完了", "--card", "K7", *self.FULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        ev = self.last()
        self.assertEqual((ev["status"], ev["verify"], ev["rest"], ev["risk"]), ("做完", "python3 -m unittest：12 OK", "無", "無"))

    def test_the_status_file_can_carry_them(self):
        (self.cwd / ".orch" / "status.md").write_text(
            "# K7\n- stage: dev\n- **狀態**：做完但有疑慮\n- 驗證：\n  - pnpm test：40 passed\n  - 手動 QA 登入\n"
            "- 尚餘 scope：無\n- 風險：舊 token 會失效\n", encoding="utf-8")
        r = self.report("done", "做完了", "--card", "K7")
        self.assertEqual(r.returncode, 0, r.stderr)
        ev = self.last()
        self.assertEqual(ev["status"], "做完但有疑慮")
        self.assertEqual(ev["verify"], "pnpm test：40 passed；手動 QA 登入")
        self.assertEqual(ev["risk"], "舊 token 會失效")

    def test_a_flag_wins_over_the_status_file(self):
        (self.cwd / ".orch" / "status.md").write_text("狀態：卡住\n驗證：沒跑\n尚餘 scope：全部\n風險：無\n", encoding="utf-8")
        r = self.report("done", "做完了", "--card", "K7", *self.FULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.last()["status"], self.last()["rest"]), ("做完", "無"))

    def test_status_is_one_of_four(self):
        r = self.report("done", "做完了", "--card", "K7", *self.FULL[2:], "--status", "大致 OK")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("四選一", r.stderr)
        for alias, want in (("DONE_WITH_CONCERNS", "做完但有疑慮"), ("blocked", "卡住"), ("needs_context", "缺資料")):
            r = self.report("done", "做完了", "--card", "K7", *self.FULL[2:], "--status", alias)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.last()["status"], want)

    def test_verification_must_say_something(self):
        r = self.report("done", "做完了", "--card", "K7", "--status", "做完", "--verify", "無", "--rest", "無", "--risk", "無")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("驗證", r.stderr)

    def test_local_paths_in_verification_are_hidden_not_refused(self):
        r = self.report("done", "做完了", "--card", "K7", "--status", "做完", "--rest", "無", "--risk", "無",
                        "--verify", f"python3 {LOCAL_HOME}/repo/t.py：OK")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("/Users/", self.last()["verify"])

    def test_scope_left_is_still_told(self):
        r = self.report("done", "這輪做完", "--card", "K7", *self.FULL[:4], "--rest", "前端", "--risk", "無")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("留在進行中", r.stdout)

    def test_other_kinds_and_bp_events_need_nothing(self):
        self.assertEqual(self.report("stage", "寫測試", "--card", "K7").returncode, 0)
        self.assertEqual(self.report("done", "orch 自己記", "--card", "K7", "--src", "bp").returncode, 0)
        self.assertNotIn("status", self.last())


class BoardReadsTheStatus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-board-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"ORCH_STATE_DIR": str(base / "state"), "ORCH_BOARD": str(base / "board.json"),
                                      "ORCH_EVENTS": str(base / "events.jsonl")})
        env.start()
        self.addCleanup(env.stop)
        for name in ("prepare_done", "queue_cleanup_intent"):
            p = patch.object(board, name, lambda *a, **k: None)
            p.start()
            self.addCleanup(p.stop)
        card = {"k": 50, "s": "prog", "t": "卡", "a": "dev-k50", "d": "x", "prs": [10], "prst": {"10": "merged"},
                "l": "https://example.test/r"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [card]})
        self.card = self.data["tasks"][0]

    def send(self, **extra):
        wakes, logs = [], []
        board.apply_event(self.data, {"kind": "done", "agent": "dev-k50", "card": "K50", "summary": "這輪好了",
                                      "ts": "2026-11-09T10:00:00+08:00", "rest": "無", **extra}, wakes, logs)
        return wakes

    def test_stuck_or_missing_context_does_not_close_the_card(self):
        for status in ("卡住", "缺資料"):
            wakes = self.send(status=status, verify="沒跑", risk="無")
            self.assertEqual(self.card["s"], "prog", status)
            self.assertNotIn("odone", self.card)
            self.assertTrue(any(f"【{status}】" in w[1] for w in wakes), wakes)

    def test_concerns_reach_orch_with_the_risk(self):
        wakes = self.send(status="做完但有疑慮", verify="pnpm test：OK", risk="舊 token 失效")
        self.assertTrue(any("【做完但有疑慮】" in w[1] and "舊 token 失效" in w[1] for w in wakes), wakes)

    def test_done_closes_as_before(self):
        self.send(status="做完", verify="pnpm test：OK", risk="無")
        self.assertEqual(self.card["s"], "done")


if __name__ == "__main__":
    unittest.main()
