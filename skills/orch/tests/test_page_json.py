"""board.py writes the page JSON to a local file on every build; nothing is pushed anywhere."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def board_source():
    """board.py is a shell that runs core/board/*.py in its namespace: a source scan must read the shell and every part."""
    parts = sorted((SCRIPTS.parent / "core/board").glob("*.py"))
    assert parts, "core/board/*.py not found"
    return "".join(p.read_text(encoding="utf-8") for p in [SCRIPTS / "board.py", *parts])
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import board  # noqa: E402


class PageJsonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="page-json-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patcher = mock.patch.object(board, "STATE_DIR", str(self.dir / "state"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.file = self.dir / "live" / "board.json"
        self.html = str(self.dir / "page.html")

    def board(self, **cfg):
        tasks = [{"k": 1, "s": "prog", "t": "假卡片", "d": "假描述", "who": "範例", "at": "2026-11-01 10:00"}]
        return board.normalize({"tasks": tasks, "log": [], "cfg": cfg}, [])

    def test_build_writes_the_page_data(self):
        d = self.board(board_json=str(self.file))
        board.build(d, self.html)
        written = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual([t["k"] for t in written["tasks"]], [1])
        for field in ("asks", "usage", "rules", "log", "snapshot_ts"):
            self.assertIn(field, written)

    def test_the_file_and_its_folder_are_private(self):
        board.build(self.board(board_json=str(self.file)), self.html)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)

    def test_no_config_writes_nothing(self):
        board.build(self.board(), self.html)
        self.assertFalse(self.file.exists())

    def test_every_build_refreshes_the_file_even_when_nothing_changed(self):
        d = self.board(board_json=str(self.file))
        board.build(d, self.html)
        os.utime(self.file, (1, 1))
        board.build(d, self.html)
        self.assertGreater(self.file.stat().st_mtime, 1)

    def test_replacement_is_atomic_and_leaves_no_temp_file(self):
        d = self.board(board_json=str(self.file))
        board.build(d, self.html)
        calls = []
        real = os.replace

        def spy(src, dst):
            calls.append((os.path.dirname(src), dst))
            # The old file is still whole until this moment.
            json.loads(self.file.read_text(encoding="utf-8"))
            real(src, dst)

        with mock.patch.object(board.os, "replace", spy):
            board.build(d, self.html)
        self.assertEqual(calls, [(str(self.file.parent), str(self.file))])
        self.assertEqual(os.listdir(self.file.parent), ["board.json"])

    def test_a_failed_write_keeps_the_old_file_and_the_board_command(self):
        d = self.board(board_json=str(self.file))
        board.build(d, self.html)
        before = self.file.read_text(encoding="utf-8")
        with mock.patch.object(board.os, "replace", side_effect=OSError("disk full")):
            board.build(d, self.html)
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)
        self.assertIn("OSError", d["_seen"]["board_json_err"])
        self.assertEqual(os.listdir(self.file.parent), ["board.json"])
        board.build(d, self.html)
        self.assertNotIn("board_json_err", d["_seen"])

    def test_an_incomplete_preview_never_replaces_real_data(self):
        d = self.board(board_json=str(self.file))
        board.build(d, self.html)
        before = self.file.read_text(encoding="utf-8")
        real = board.page_data
        calls = {"n": 0}

        def too_large_once(state, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise board.PayloadTooLarge("too large")
            return real(state, **kwargs)

        with mock.patch.object(board, "page_data", too_large_once):
            board.build(d, self.html)
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)

    def test_no_network_or_llm_path_is_left(self):
        source = board_source()
        for needle in ('"claude", "-p"', "ArtifactData", "headless_", "http_put", "urllib", "push_url", "push_board"):
            self.assertNotIn(needle, source)
        self.assertFalse(hasattr(board, "push"))
        self.assertFalse(hasattr(board, "daemon_push"))


if __name__ == "__main__":
    unittest.main()
