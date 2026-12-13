"""All writes stay in disposable repos; GONE_SCRIPTS selects the baseline."""

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, os.environ.get("GONE_SCRIPTS", str(SCRIPTS)))
sys.dont_write_bytecode = True
import result_gate  # noqa: E402


class GoneWorktreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orch-gone-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "main"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True,
                       capture_output=True, timeout=10,
                       env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        self.wt = self.base / "removed-worker"
        self.report = self.root / ".orch/results/k20/README.md"
        self.report.parent.mkdir(parents=True)
        self.report.write_text("已安裝，報告保存於主 checkout。\n")
        self.reason = "工作樹已收；交付已安裝進現行 orch skill"
        self.source = {"agent": "dev-gate", "worktree": str(self.wt),
                       "no_local_results": self.reason}
        self.plan = {"sources": [self.source]}
        self.card = {"k": 22, "s": "prog", "a": "dev-gate", "cwd": str(self.wt),
                     "result_sources": [{"agent": "dev-gate", "cwd": str(self.wt),
                                         "result": str(self.report)}]}
        self.data = {"cfg": {"repo_dir": str(self.root)}, "tasks": [self.card]}

    def inventory(self, saved=None):
        path = self.root / ".orch/result-plans/K22.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.plan, ensure_ascii=False))
        return result_gate.inventory(self.data, self.card, saved=saved)

    def test_gone_main_report_archived_and_cleanup_rechecked(self):
        manifest, files = self.inventory()
        source = manifest["sources"][0]
        self.assertTrue(source["worktree_missing"])
        self.assertEqual(source["no_local_results"], self.reason)
        self.assertEqual(source["files"], {})
        key = self.report.relative_to(self.root).as_posix()
        self.assertEqual(files, {f"main/{key}": self.report})
        saved_path = Path(result_gate.prepare_done(self.data, self.card))
        self.assertEqual((saved_path.parent / "main" / key).read_bytes(), self.report.read_bytes())
        self.assertEqual(result_gate.verify_saved(self.data, self.card), manifest)
        self.card["s"] = "done"
        result_gate.cleanup_gate(self.data, str(self.wt))
        self.report.write_text("changed")
        with self.assertRaisesRegex(result_gate.ResultError, "保存後有變"):
            result_gate.cleanup_gate(self.data, str(self.wt))

    def test_no_reported_results_allowed_with_reason(self):
        self.card["result_sources"] = []
        manifest, files = self.inventory()
        self.assertTrue(manifest["sources"][0]["worktree_missing"])
        self.assertNotIn("main_files", manifest)
        self.assertEqual(files, {})

    def test_main_file_uri_and_relative_refs(self):
        for ref in (self.report.as_uri(), os.path.relpath(self.report, self.wt)):
            with self.subTest(ref=ref):
                self.card["result_sources"][0]["result"] = ref
                self.assertTrue(self.inventory()[0]["main_files"])

    def test_res_path_and_local_link_are_also_validated(self):
        self.card["result_sources"] = []
        for field in ("res_path", "l"):
            with self.subTest(field=field):
                self.card[field] = str(self.report)
                self.assertTrue(self.inventory()[0]["main_files"])
                self.card[field] = str(self.wt / "missing.md")
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()
                self.card.pop(field)

    def test_all_reports_and_markdown_attachments_preserved(self):
        attachment = self.report.parent / "changes.diff"
        attachment.write_text("patch\n")
        self.report.write_text("[diff](changes.diff)\n")
        other = self.report.parent / "VALIDATION.md"
        other.write_text("tested\n")
        self.card["result_sources"].append({"agent": "dev-gate", "cwd": str(self.wt),
                                             "result": str(other)})
        manifest, files = self.inventory()
        self.assertEqual(len(manifest["main_files"]), 3)
        self.assertEqual(len(files), 3)

    def test_missing_attachment_rejected(self):
        self.report.write_text("[diff](missing.diff)\n")
        with self.assertRaises(OSError):
            self.inventory()

    def test_missing_main_report_rejected(self):
        self.report.unlink()
        with self.assertRaises(OSError):
            self.inventory()

    def test_reason_must_be_nonempty_plain_text(self):
        for reason in (None, "", " \n ", True, False, 3):
            with self.subTest(reason=reason):
                self.source["no_local_results"] = reason
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()
        self.source.pop("no_local_results")
        with self.assertRaises(result_gate.ResultError):
            self.inventory()

    def test_gone_source_cannot_list_paths(self):
        for reason in (self.reason, ""):
            with self.subTest(reason=reason):
                self.source.update(paths=["report.md"], no_local_results=reason)
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()

    def test_relative_worktree_rejected(self):
        self.source["worktree"] = "removed-worker"
        with self.assertRaisesRegex(result_gate.ResultError, "不安全"):
            self.inventory()

    def test_worktree_file_rejected(self):
        self.wt.write_text("not a directory")
        with self.assertRaisesRegex(result_gate.ResultError, "worktree"):
            self.inventory()

    def test_worktree_symlink_and_symlink_parent_rejected(self):
        self.wt.symlink_to(self.base / "missing-target")
        with self.assertRaisesRegex(result_gate.ResultError, "不安全"):
            self.inventory()
        self.wt.unlink()
        self.wt.symlink_to(self.base / "missing-parent", target_is_directory=True)
        self.source["worktree"] = str(self.wt / "child")
        with self.assertRaisesRegex(result_gate.ResultError, "不安全"):
            self.inventory()

    def test_main_file_directory_and_broken_symlinks_rejected(self):
        link = self.report.parent / "link.md"
        linkdir = self.root / ".orch/linkdir"
        link.symlink_to(self.report)
        linkdir.symlink_to(self.report.parent, target_is_directory=True)
        broken = self.report.parent / "broken.md"
        broken.symlink_to(self.report.parent / "missing.md")
        for path in (link, linkdir / self.report.name, broken):
            with self.subTest(path=path):
                self.card["result_sources"][0]["result"] = str(path)
                with self.assertRaisesRegex(result_gate.ResultError, "symlink"):
                    self.inventory()

    def test_one_bad_report_cannot_hide_behind_valid_main_report(self):
        outside = self.base / "outside.md"
        outside.write_text("outside")
        non_orch = self.root / "outside.md"
        non_orch.write_text("not .orch")
        for ref in (str(self.wt / "lost.md"), "lost.md", str(outside),
                    str(self.base / "missing.md"), str(non_orch),
                    str(self.report.parent.parent), "https://example.test/report",
                    "file://elsewhere/report.md"):
            with self.subTest(ref=ref):
                self.card["result_sources"] = [self.card["result_sources"][0],
                    {"agent": "dev-gate", "cwd": str(self.wt), "result": ref}]
                with self.assertRaises(result_gate.ResultError):
                    self.inventory()

    def test_unmatched_cwd_still_rejected(self):
        self.card["result_sources"][0]["cwd"] = str(self.base / "other-gone")
        with self.assertRaisesRegex(result_gate.ResultError, "來源 worktree"):
            self.inventory()

    def test_existing_worktree_manifest_shape_unchanged(self):
        self.wt.mkdir()
        manifest, _ = self.inventory()
        self.assertNotIn("worktree_missing", manifest["sources"][0])

    def test_saved_existing_worktree_archive_reused_after_removal(self):
        self.wt.mkdir()
        manifest, _ = self.inventory()
        result_gate.prepare_done(self.data, self.card)
        shutil.rmtree(self.wt)
        self.assertEqual(result_gate.inventory(self.data, self.card, saved=manifest)[0], manifest)
        self.card["s"] = "done"
        result_gate.cleanup_gate(self.data, str(self.wt))

    def test_saved_other_source_does_not_prevent_new_gone_exception(self):
        saved = {"sources": [{**self.source, "agent": "other", "files": {}}]}
        self.assertTrue(self.inventory(saved=saved)[0]["sources"][0]["worktree_missing"])

    def test_two_gone_sources_are_checked_independently(self):
        other = copy.deepcopy(self.source)
        other.update(agent="second", worktree=str(self.base / "other-worker"))
        self.plan["sources"].append(other)
        self.card["a"] += ",second"
        self.card["result_sources"].append({"agent": "second", "cwd": other["worktree"],
                                             "result": str(self.report)})
        manifest, _ = self.inventory()
        self.assertEqual(len(manifest["sources"]), 2)
        self.assertTrue(all(s["worktree_missing"] for s in manifest["sources"]))
        self.card["result_sources"][-1]["result"] = str(self.base / "lost.md")
        with self.assertRaises(result_gate.ResultError):
            self.inventory()


if __name__ == "__main__":
    unittest.main(verbosity=2)
