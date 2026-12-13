"""SKILL.md's snippet markers: a profile's snippet replaces a block or fills an inline marker, a generic install keeps the
block's own text, and no marker reaches the installed copy either way. `orch setup` refuses a profile the kit lacks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "setup"))
import corvo_kit  # noqa: E402

DOC = """# t
<!-- snippet:a -->
- generic a
<!-- /snippet:a -->
- middle<!-- snippet:b -->
<!-- snippet:c -->
- generic c
<!-- /snippet:c -->
end
"""


class Render(unittest.TestCase):
    def test_generic_keeps_the_block_text_and_drops_every_marker(self):
        self.assertEqual(corvo_kit.render_skill(DOC, {}), "# t\n- generic a\n- middle\n- generic c\nend\n")

    def test_a_snippet_replaces_its_block_or_fills_its_inline_marker(self):
        out = corvo_kit.render_skill(DOC, {"a": "- team a\n- team a2\n", "b": " and more\n"})
        self.assertEqual(out, "# t\n- team a\n- team a2\n- middle and more\n- generic c\nend\n")

    def test_a_snippet_without_a_final_newline_still_ends_its_line(self):
        self.assertEqual(corvo_kit.render_skill(DOC, {"c": "- team c"}), "# t\n- generic a\n- middle\n- team c\nend\n")

    def test_the_kit_skill_renders_clean_and_keeps_its_name(self):
        text = (KIT / "skills/orch/SKILL.md").read_text(encoding="utf-8")
        markers = corvo_kit.skill_markers(text)
        self.assertIn("merge", markers)
        out = corvo_kit.render_skill(text, {})
        self.assertNotIn("<!--", out)
        self.assertTrue(out.startswith("---\nname: orch\n"), "corvo-setup links skills/orch and the name must match")
        for name in markers:  # every marker is either a closed block or an inline one, never a stray end marker
            self.assertNotIn(f"<!-- /snippet:{name} -->", out)


class Profile(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="orch-render-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "HERDR_"))}
        env.update(HOME=str(self.root), ORCH_HOME=str(self.root / ".orch"), CLAUDE_CONFIG_DIR=str(self.root / ".claude"))
        return env

    def test_an_unknown_profile_is_refused_and_nothing_is_written(self):
        for name in ("no-such-pack", "../setup"):
            with self.subTest(name=name):
                r = subprocess.run([str(KIT / "orch"), "setup", "--profile", name], capture_output=True, text=True,
                                   env=self.env(), timeout=60)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("沒有這個 profile", r.stderr)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_setup_needs_a_profile(self):
        r = subprocess.run([str(KIT / "orch"), "setup"], capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--profile", r.stderr)

    def test_a_plain_install_has_no_markers_in_its_skill(self):
        r = subprocess.run([sys.executable, str(KIT / "setup/corvo_kit.py"), "setup", "--features", "core"],
                           capture_output=True, text=True, env=self.env(), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        installed = (self.root / ".orch/install/skills/orch/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("<!--", installed)
        setup = json.loads((self.root / ".orch/setup.json").read_text())
        self.assertNotIn("profile", setup)
        self.assertEqual(os.readlink(self.root / ".claude/skills/orch"), str(self.root / ".orch/install/skills/orch"))


if __name__ == "__main__":
    unittest.main()
