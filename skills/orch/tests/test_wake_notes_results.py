"""Offline regressions: only disposable boards and git repos, never the live board.

WAKE_SCRIPTS can point at the original scripts to reproduce the failing tests.
"""

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, os.environ.get("WAKE_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import board  # noqa: E402
import orch_events  # noqa: E402
import result_gate  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.board_path = self.base / "board.json"
        self.env = patch.dict(os.environ, {
            "ORCH_STATE_DIR": str(self.base / "state"),
            "ORCH_BOARD": str(self.board_path),
            "ORCH_EVENTS": str(self.base / "events.jsonl"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.card = {"k": 26, "s": "prog", "t": "測試卡", "a": "worker", "d": "測試"}
        self.data = board.normalize({"v": 4, "repo": "fixture", "tasks": [self.card]})
        self.board_path.write_text(json.dumps(self.data))

    def event(self, kind, **extra):
        return {"kind": kind, "agent": "worker", "card": "K26",
                "summary": "階段有進展", "ts": "2026-10-29T10:00:00+08:00", **extra}

    def apply(self, kind, **extra):
        wakes = []
        board.apply_event(self.data, self.event(kind, **extra), wakes, [])
        return wakes


class WakeTests(Fixture):
    def test_started_stage_are_logged_and_waiting_wakes(self):
        for kind in ("stage", "started", "waiting", "stage", "stage"):
            with self.subTest(kind=kind):
                wakes = self.apply(kind, stage="dev")
                self.assertTrue(wakes, f"{kind} must be recorded")
                self.assertEqual({w[0] for w in wakes}, {"now" if kind == "waiting" else "log"})

    def test_all_event_levels_are_now(self):
        for kind in orch_events.KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(orch_events.LEVEL.get(kind), "now")

    def test_all_other_events_still_wake(self):
        for kind in ("blocked", "question", "done", "pr-open", "idle-unreported"):
            with self.subTest(kind=kind):
                self.assertTrue(any(w[0] == "now" for w in self.apply(kind)))

    def levels(self, kind, **extra):
        return [w[0] for w in self.apply(kind, **extra)]

    def stall_report(self):
        return self.data["_seen"]["stall_reports"]["K26"]["worker"]["kind"]

    def test_a_second_unreported_stop_still_wakes(self):
        self.apply("started")
        self.assertEqual(self.levels("idle-unreported", prompted=True), ["now"])
        self.assertEqual(self.levels("idle-unreported", prompted=True), ["now"])
        self.assertEqual(self.levels("idle-unreported", prompted=False), ["now"])  # no final report before it

    def test_follow_up_work_after_a_final_report_wakes(self):
        for report in ("done", "pr-open", "question", "blocked"):
            with self.subTest(report=report):
                self.apply(report)
                self.assertEqual(self.levels("idle-unreported", prompted=True), ["now"])  # orch gave it more work

    def test_after_pr_open_or_on_a_reviewed_card_a_stop_wakes(self):
        self.apply("pr-open")
        self.assertEqual(self.levels("idle-unreported", prompted=False), ["now"])
        self.data["tasks"][0]["s"] = "rev"
        self.apply("started")
        self.assertEqual(self.levels("idle-unreported", prompted=False), ["now"])

    def test_only_an_unprompted_turn_after_done_question_or_blocked_is_quiet(self):
        for report in ("done", "question", "blocked"):
            with self.subTest(report=report):
                self.apply(report)
                self.assertEqual(self.levels("idle-unreported", prompted=False), ["soon"])
                self.assertEqual(self.stall_report(), report)  # the final report stays the agent's last
                self.assertIn("停了沒回報", self.data["tasks"][0]["flag"])

    def test_unknown_prompting_is_never_quiet(self):
        self.apply("done")
        self.assertEqual(self.levels("idle-unreported"), ["now"])  # codex, an old hook: no prompted field

    def test_unknown_card_events_wake(self):
        self.data["tasks"] = []
        for kind in ("stage", "started", "waiting"):
            with self.subTest(kind=kind):
                self.assertEqual(self.apply(kind)[0][0], "now")

    def test_event_file_offset_replays_each_event_once(self):
        event_path = str(self.base / "events.jsonl")
        self.data["cfg"]["events"] = event_path
        self.data["_seen"].update(ev_path=event_path, ev_off=0)
        for kind in ("started", "stage", "waiting", "stage"):
            orch_events.append(event_path, self.event(kind))
        wakes = []
        self.assertEqual(board.read_events(self.data, wakes, []), 4)
        self.assertEqual([w[0] for w in wakes], ["log", "log", "now", "log"])
        self.assertEqual(board.read_events(self.data, wakes, []), 0)
        self.assertEqual(len(wakes), 4)

    def test_done_card_events_never_silently_drop(self):
        self.card.update(s="done", w="10-29")
        for kind in ("stage", "started", "waiting", "stage"):
            self.assertTrue(self.apply(kind))

    def test_card_edits_add_remove_and_note_are_logged(self):
        mutations = (
            lambda d: d["tasks"][0].update(wait="等 orch 檢查"),
            lambda d: d["tasks"].append({"k": 30, "s": "todo", "t": "新卡"}),
            lambda d: d["tasks"].pop(),
            lambda d: d["tasks"][0].update(s="rev", l="https://example.test/result"),
        )
        for mutate in mutations:
            before = len(board.read_wake(str(self.board_path)))
            with board.Board(str(self.board_path)) as data:
                mutate(data)
            wakes = board.read_wake(str(self.board_path))
            self.assertGreater(len(wakes), before)
            self.assertEqual(wakes[-1]["lvl"], "log")

    def test_external_card_edit_is_seen_on_next_transaction(self):
        with board.Board(str(self.board_path)):
            pass
        data = json.loads(self.board_path.read_text())
        data["tasks"][0]["d"] = "外部更新"
        self.board_path.write_text(json.dumps(data))
        with board.Board(str(self.board_path)):
            pass
        self.assertTrue(board.read_wake(str(self.board_path)))

    def test_live_progress_asks_rules_wake_while_state_and_small_usage_do_not(self):
        mutations = (
            (lambda d: d.update(_live={"worker": {"st": "working", "stage": "dev", "sum": "開發"}}), 1),
            (lambda d: d["_live"]["worker"].update(sum="同階段有進展"), 1),
            (lambda d: d["_live"]["worker"].update(st="idle"), 0),
            (lambda d: d["asks"].append({"h": 1, "k": "確認", "t": "請確認"}), 1),
            (lambda d: d["rules"].append({"r": 1, "cat": "溝通", "t": "變更要通知"}), 1),
            (lambda d: d["usage"][0].update(h5=1.1), 0),
            (lambda d: d["usage"][0].update(h5=1.2), 0),
        )
        for mutate, expected in mutations:
            before = len(board.read_wake(str(self.board_path)))
            with board.Board(str(self.board_path)) as data:
                mutate(data)
            self.assertEqual(len(board.read_wake(str(self.board_path))), before + expected)

    def test_heartbeat_noop_and_failed_writes_do_not_wake(self):
        with board.Board(str(self.board_path)) as data:
            data["tasks"][0]["prfacts"] = {"1": {"head": "abc", "checked_at": 1}}
        before = len(board.read_wake(str(self.board_path)))
        with board.Board(str(self.board_path)) as data:
            data["updated_ts"] = 999
            data["_seen"]["usage_at"] = 999
            data["tasks"][0]["prfacts"]["1"]["checked_at"] = 999
            data["usage"][0]["ok"] = "10-29 11:00"
        with board.Board(str(self.board_path)):
            pass
        with self.assertRaises(RuntimeError):
            with board.Board(str(self.board_path)) as data:
                data["tasks"][0]["t"] = "不能提交"
                raise RuntimeError("abort")
        self.assertEqual(len(board.read_wake(str(self.board_path))), before)

    def test_existing_settle_batches_all_changes_once(self):
        import signal

        self.assertEqual(board.SETTLE, 20)
        clock = [100.0]
        with patch.object(board.time, "time", return_value=100):
            board.queue_wake(str(self.board_path), self.apply("stage") + self.apply("waiting"))

        def advance(seconds):
            clock[0] += seconds
            if clock[0] == 110:
                board.queue_wake(str(self.board_path), self.apply("started"))
            self.assertLessEqual(clock[0], 120)

        # No real daemon, signals, process exit or sleep: run the actual waiter loop on a fake clock.
        with patch.dict(os.environ, {"ORCH_NO_CTX": "1", "ORCH_WATCH_STEP": "5", "ORCH_WATCH_SETTLE": "20"}), \
             patch.object(board.time, "time", side_effect=lambda: clock[0]), \
             patch.object(board.time, "sleep", side_effect=advance), \
             patch.object(board, "ensure_daemon"), patch.object(signal, "signal"), \
             patch.object(board.os, "_exit", side_effect=SystemExit), \
             patch.object(board, "deliver", wraps=board.deliver) as deliver, \
             patch("builtins.print"), self.assertRaises(SystemExit):
            board.watch_wait(str(self.board_path), until=True, max_s=60)
        self.assertEqual(clock[0], 120)
        self.assertEqual(deliver.call_count, 1)
        self.assertEqual(len(deliver.call_args.args[1]), 3)
        self.assertEqual(board.read_wake(str(self.board_path), board.cursor(str(self.board_path))), [])


class NoteTests(Fixture):
    fallback = "本輪已交結果，等 orch 確認；不代表整卡完成"

    def set_done(self):
        self.card.update(odone="2026-10-29T10:00:00+08:00", res_path=".orch/results/report.md",
                         ev=self.event("done"), wait="orch 已安排下一輪，等交付檢查")

    def test_newer_orch_note_overrides_round_done(self):
        self.set_done()
        with patch.object(orch_events, "now_iso", return_value="2026-10-29T10:01:00+08:00"):
            board.apply_fields(self.data, self.card, {"wait": self.card["wait"]})
        self.assertEqual(board.card_facts(self.data, self.card)["wait"], self.card["wait"])
        self.assertEqual(board.page_data(self.data)["tasks"][0]["wait"], self.card["wait"])

    def test_older_equal_missing_and_invalid_notes_keep_fallback(self):
        self.set_done()
        for at in ("2026-10-29T09:59:00+08:00", self.card["odone"], "", "broken"):
            with self.subTest(at=at):
                self.card["note_at"] = at
                self.assertEqual(board.card_facts(self.data, self.card)["wait"], self.fallback)

    def test_timestamp_offsets_compare_actual_time(self):
        self.set_done()
        self.card["note_at"] = "2026-10-29T02:01:00+00:00"
        self.assertEqual(board.card_facts(self.data, self.card)["wait"], self.card["wait"])

    def test_new_note_cannot_hide_blocked_or_completed_state(self):
        self.set_done()
        self.card["note_at"] = "2026-10-29T10:01:00+08:00"
        self.card["ev"] = self.event("blocked")
        self.assertTrue(board.card_facts(self.data, self.card)["wait"].startswith("orch 處理："))
        self.card["s"] = "done"
        self.assertEqual(board.card_facts(self.data, self.card)["wait"], "已完成")


class ResultTests(Fixture):
    def setUp(self):
        super().setUp()
        self.root = self.base / "main"
        self.wt = self.base / "worker"
        self.root.mkdir()
        self.git("init", "-q", str(self.root))
        self.git("-C", str(self.root), "-c", "user.name=K30", "-c", "user.email=k30@example.test",
                 "commit", "-qm", "fixture", "--allow-empty")
        self.git("-C", str(self.root), "worktree", "add", "-qb", "worker", str(self.wt))
        self.data["cfg"]["repo_dir"] = str(self.root)
        self.data["tasks"] = [self.card]
        self.report = self.root / ".orch/refactor-v3/continue/K24/step-3/K26.md"
        self.report.parent.mkdir(parents=True)
        self.report.write_text("K26 已完成本輪檢查\n")
        self.card.update(cwd=str(self.wt), result_sources=[
            {"agent": "worker", "cwd": str(self.wt), "result": str(self.report)}])
        self.plan = {"sources": [{"agent": "worker", "worktree": str(self.wt),
                                  "no_local_results": "報告已放主 checkout，worktree 沒有結果檔"}]}
        self.write_plan()

    def git(self, *args):
        subprocess.run(["git", *args], check=True, capture_output=True, timeout=10,
                       env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})

    def write_plan(self):
        path = self.root / ".orch/result-plans/K26.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.plan))

    def inventory(self):
        self.write_plan()
        return result_gate.inventory(self.data, self.card)

    def test_main_checkout_report_is_archived_and_hashed(self):
        saved = Path(result_gate.prepare_done(self.data, self.card))
        manifest = result_gate.verify_saved(self.data, self.card)
        key = self.report.relative_to(self.root).as_posix()
        self.assertEqual(manifest["main_files"][key], result_gate.sha(self.report.read_bytes()))
        self.assertEqual((saved.parent / "main" / key).read_bytes(), self.report.read_bytes())
        self.assertEqual(manifest["sources"][0]["worktree"], str(self.wt))
        self.card["s"] = "done"
        result_gate.cleanup_gate(self.data, str(self.wt))

    def test_main_file_uri_and_relative_reference(self):
        for ref in (self.report.as_uri(), os.path.relpath(self.report, self.wt)):
            with self.subTest(ref=ref):
                self.card["result_sources"][0]["result"] = ref
                self.assertTrue(self.inventory()[0]["main_files"])

    def test_main_and_worktree_reports_are_both_kept(self):
        local = self.wt / "report.md"
        local.write_text("本機結果\n")
        self.plan["sources"][0].pop("no_local_results")
        self.plan["sources"][0]["paths"] = ["report.md"]
        self.card["result_sources"].append({"agent": "worker", "cwd": str(self.wt), "result": str(local)})
        manifest, files = self.inventory()
        self.assertIn("report.md", manifest["sources"][0]["files"])
        self.assertTrue(manifest["main_files"])
        self.assertEqual(len(files), 2)

    def test_main_markdown_attachments_are_preserved_with_cycles(self):
        attachment = self.report.parent / "attachment.md"
        attachment.write_text("[back](K26.md)\n")
        self.report.write_text("[attachment](attachment.md)\n")
        manifest, files = self.inventory()
        self.assertEqual(len(manifest["main_files"]), 2)
        self.assertEqual(len(files), 2)

    def test_main_markdown_attachments_cannot_escape_or_use_symlinks(self):
        outside = self.root / "outside.md"
        outside.write_text("not allowed")
        link = self.report.parent / "link.md"
        link.symlink_to(self.report)
        for ref in (str(outside), "link.md", str(self.root / ".orch/results")):
            with self.subTest(ref=ref):
                (self.root / ".orch/results").mkdir(exist_ok=True)
                self.report.write_text(f"[bad]({ref})\n")
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()

    def test_local_only_archive_keeps_existing_manifest_shape(self):
        local = self.wt / "report.md"
        local.write_text("local report")
        self.card["result_sources"][0]["result"] = str(local)
        self.plan["sources"][0].pop("no_local_results")
        self.plan["sources"][0]["paths"] = ["report.md"]
        self.write_plan()
        result_gate.prepare_done(self.data, self.card)
        manifest = result_gate.verify_saved(self.data, self.card)
        self.assertNotIn("main_files", manifest)
        self.assertEqual(manifest["sources"][0]["files"], {"report.md": result_gate.sha(local.read_bytes())})

    def test_wrong_worktree_receipt_and_boolean_reason_still_rejected(self):
        self.card["result_sources"][0]["cwd"] = str(self.base)
        with self.assertRaisesRegex(result_gate.ResultError, "來源 worktree"):
            self.inventory()
        self.card["result_sources"][0]["cwd"] = str(self.wt)
        self.plan["sources"][0]["no_local_results"] = True
        with self.assertRaisesRegex(result_gate.ResultError, "白話原因"):
            self.inventory()

    def test_main_checkout_cannot_be_replaced_by_agent_worktree(self):
        self.data["cfg"]["repo_dir"] = str(self.wt)
        with self.assertRaisesRegex(result_gate.ResultError, "git 主 checkout"):
            self.inventory()

    def test_outside_main_non_orch_directories_and_remote_file_uri_rejected(self):
        outside = self.base / "outside.md"
        outside.write_text("outside")
        non_orch = self.root / "outside.md"
        non_orch.write_text("not .orch")
        results = self.root / ".orch/results"
        results.mkdir()
        for ref in (str(outside), str(non_orch), str(results), str(self.report.parent), "file://elsewhere/report.md"):
            with self.subTest(ref=ref):
                self.card["result_sources"][0]["result"] = ref
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()

    def test_file_and_directory_symlinks_rejected(self):
        link = self.report.parent / "link.md"
        link.symlink_to(self.report)
        linkdir = self.root / ".orch/linkdir"
        linkdir.symlink_to(self.report.parent, target_is_directory=True)
        for path in (link, linkdir / self.report.name):
            with self.subTest(path=path):
                self.card["result_sources"][0]["result"] = str(path)
                with self.assertRaisesRegex(result_gate.ResultError, "symlink"):
                    self.inventory()

    def test_participants_worktree_and_plan_coverage_remain_required(self):
        good = copy.deepcopy(self.plan)
        self.plan["sources"][0]["agent"] = "someone-else"
        with self.assertRaisesRegex(result_gate.ResultError, "參與者"):
            self.inventory()
        self.plan = good
        shutil.rmtree(self.wt)
        # The result gate permits a gone worktree with an explicit reason and verified main reports.
        self.plan["sources"][0].pop("no_local_results")
        with self.assertRaisesRegex(result_gate.ResultError, "no_local_results"):
            self.inventory()

    def test_reported_main_file_cannot_hide_omitted_local_result(self):
        local = self.wt / "omitted.md"
        local.write_text("must preserve")
        self.card["result_sources"].append({"agent": "worker", "cwd": str(self.wt), "result": str(local)})
        with self.assertRaisesRegex(result_gate.ResultError, "漏了已回報結果"):
            self.inventory()

    def test_hash_checks_still_block_archive_and_source_changes(self):
        saved = Path(result_gate.prepare_done(self.data, self.card))
        manifest = result_gate.verify_saved(self.data, self.card)
        key = next(iter(manifest["main_files"]))
        archived = saved.parent / "main" / key
        raw = archived.read_bytes()
        archived.write_text("tampered archive")
        with self.assertRaisesRegex(result_gate.ResultError, "雜湊"):
            result_gate.verify_saved(self.data, self.card)
        archived.write_bytes(raw)
        self.report.write_text("source changed")
        self.card["s"] = "done"
        with self.assertRaisesRegex(result_gate.ResultError, "保存後有變"):
            result_gate.cleanup_gate(self.data, str(self.wt))

    def test_main_hashes_rechecked_after_other_worktree_is_gone(self):
        result_gate.prepare_done(self.data, self.card)
        saved = result_gate.verify_saved(self.data, self.card)
        shutil.rmtree(self.wt)
        self.assertEqual(result_gate.inventory(self.data, self.card, saved=saved)[0], saved)
        self.report.write_text("changed after cleanup")
        self.assertNotEqual(result_gate.inventory(self.data, self.card, saved=saved)[0], saved)


if __name__ == "__main__":
    unittest.main(verbosity=2)
