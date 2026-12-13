"""Board and report text refuse laptop paths and secret shapes (the text-safety check the rules point at).

Pure function tests: text_safety never opens its inputs. The secret-like strings are built at run time so that
no scanner mistakes this file for a leak.
"""
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
import text_safety  # noqa: E402

HOME_PATH = "/" + "Users" + "/someone/notes.md"
SECRETS = (
    "token " + "ghp_" + "a" * 20,
    "key " + "sk-" + "b" * 20,
    "Authorization: " + "Bearer " + "c" * 24,
    "https://discord.com/api/webhooks/" + "1" * 6 + "/" + "d" * 12,
    "-----BEGIN " + "PRIVATE KEY-----",
)


class BoardText(unittest.TestCase):
    def test_laptop_paths_are_refused(self):
        for text in ("看 " + HOME_PATH, "結果在 ~/notes/a.md", "檔案 .orch/status.md", "見 /tmp/x/out.json"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "筆電路徑"):
                text_safety.check_text(text)

    def test_secret_shapes_are_refused(self):
        for text in SECRETS:
            with self.subTest(text=text[:12]), self.assertRaisesRegex(ValueError, "機密"):
                text_safety.check_text(text)

    def test_every_field_is_checked(self):
        with self.assertRaises(ValueError):
            text_safety.check_text("一般的說明", None, "", "看 " + HOME_PATH)

    def test_plain_text_and_links_pass(self):
        text_safety.check_text("一般的說明文字", "PR #12 已開", "https://example.com/a/b.md", None, "")


class ReportText(unittest.TestCase):
    def test_secrets_are_refused_in_reports_too(self):
        for text in SECRETS:
            with self.subTest(text=text[:12]), self.assertRaises(ValueError):
                text_safety.check_report_text(text)

    def test_redaction_hides_the_secret(self):
        out = text_safety.redact_secrets("先用 " + SECRETS[0] + " 再說")
        self.assertNotIn("ghp_", out)
        self.assertIn("〔機密字串〕", out)


if __name__ == "__main__":
    unittest.main()
