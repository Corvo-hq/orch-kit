"""`orch rules resolve` merges default -> team -> personal and refuses anything that would weaken a floor.

Each test writes a team and a personal rules.toml into a temp dir, points ORCH_TEAM and ORCH_HOME there and runs
skills/orch/scripts/rules.py. The default layer is the kit's own skills/orch/policy/defaults.toml with floor.json.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[1]
RULES = KIT / "skills/orch/scripts/rules.py"
POLICY = KIT / "skills/orch/policy"
sys.dont_write_bytecode = True
sys.path.insert(0, str(KIT / "skills/orch"))
from core.policy import loader  # noqa: E402

DEFAULTS_ONLY = "對帳：預設 12（底線 8）＋團隊新增 0 ＋個人新增 0 − 刪除 0 ＝ 最終 12 條"


def rule(rid, text, **extra):
    lines = ["[[rule]]", f'id = "{rid}"', f'text = "{text}"']
    lines += [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in extra.items()]
    return "\n".join(lines) + "\n"


def table(kind, **fields):
    return f"[[{kind}]]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in fields.items())


class Resolve(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.team, self.home = Path(tmp.name) / "team", Path(tmp.name) / "home"
        self.team.mkdir()
        self.home.mkdir()

    def run_resolve(self, team="", personal="", *flags):
        if team:
            (self.team / "rules.toml").write_text(team, encoding="utf-8")
        if personal:
            (self.home / "rules.toml").write_text(personal, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
        env.update(ORCH_TEAM=str(self.team), ORCH_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(RULES), "resolve", *flags], capture_output=True, text=True,
                              env=env, timeout=60)

    def check(self, team="", personal=""):
        return self.run_resolve(team, personal, "--check")

    def line_of(self, out, rid):
        return next(line for line in out.stdout.splitlines() if line.split("〕")[-1].startswith(rid + "  "))

    def test_defaults_alone_pass(self):
        out = self.check()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(DEFAULTS_ONLY, out.stdout)
        self.assertIn("底線 8 條全在、文字與指紋一致；必守 1 條；被拒的覆寫 0 條；常駐（團隊＋個人、非底線）0 條，上限 15", out.stdout)
        self.assertNotIn("✗", out.stdout)

    def test_the_dispatcher_runs_it(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
        env.update(ORCH_TEAM=str(self.team), ORCH_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([str(KIT / "orch"), "rules", "resolve", "--check"], capture_output=True, text=True,
                             env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(DEFAULTS_ONLY, out.stdout)

    def test_personal_override_of_a_floor_is_ignored(self):
        before = self.line_of(self.check(), "ask-first")
        out = self.check(personal=table("override", id="ask-first", text="什麼都不用問。"))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("⚠ 想改底線，已忽略：〔個人〕覆寫 〔預設〕ask-first", out.stdout)
        self.assertIn("被拒的覆寫 1 條", out.stdout)
        self.assertEqual(self.line_of(out, "ask-first"), before)
        self.assertNotIn("什麼都不用問", out.stdout)

    def test_team_delete_of_a_floor_is_ignored(self):
        out = self.check(team=table("override", id="secrets", delete=True))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("⚠ 想改底線，已忽略：〔團隊〕刪除 〔預設〕secrets", out.stdout)
        self.assertIn("〔預設·底線〕secrets  ", out.stdout)
        self.assertIn("− 刪除 0 ＝ 最終 12 條", out.stdout)

    def test_personal_override_of_required_is_ignored(self):
        out = self.check(personal=table("override", id="rule-threshold", text="規則想加就加。"))
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("團隊必守，你的設定不會生效：〔個人〕覆寫 〔預設〕rule-threshold", out.stdout)
        self.assertIn("〔預設·必守〕rule-threshold  加規則的門檻。", out.stdout)
        self.assertNotIn("規則想加就加", out.stdout)

    def test_team_required_holds_against_personal(self):
        team = rule("pr-template", "PR 照範本寫。", lock="required")
        out = self.check(team, table("override", id="pr-template", delete=True))
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("團隊必守，你的設定不會生效：〔個人〕刪除 〔團隊〕pr-template", out.stdout)
        self.assertIn("〔團隊·必守〕pr-template  PR 照範本寫。", out.stdout)

    def test_override_of_none_applies_and_says_what_it_replaced(self):
        out = self.check(personal=table("override", id="decide-yourself", text="每件事都先問我。"))
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("〔個人〕decide-yourself  每件事都先問我。", out.stdout)
        self.assertIn("蓋過了〔預設〕：decide-yourself 自己決定。", out.stdout)
        self.assertIn("覆寫文字 1 條", out.stdout)

    def test_team_standing_auth_on_a_floor_prints_a_warning(self):
        team = table("standing_auth", id="merge-internal", relaxes="merge", scope="internal_paths",
                     text="內部服務過 security review 可直接 merge。")
        out = self.check(team)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("〔團隊·⚠放寬底線〕merge-internal  內部服務過 security review 可直接 merge。（範圍：internal_paths）",
                      out.stdout)
        self.assertIn("⚠ 放寬了安全底線：〔預設〕merge，範圍 internal_paths", out.stdout)
        self.assertIn("＋團隊新增 1 ", out.stdout)

    def test_personal_can_drop_a_standing_auth_but_not_widen_it(self):
        team = table("standing_auth", id="merge-internal", relaxes="merge", scope="internal_paths",
                     text="內部服務過 security review 可直接 merge。")
        out = self.check(team, table("override", id="merge-internal", text="什麼都可以直接 merge。"))
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("常設授權個人只能拿掉、不能改寫，你的設定不會生效：〔個人〕覆寫 〔團隊〕merge-internal", out.stdout)
        self.assertNotIn("什麼都可以直接 merge", out.stdout)
        out = self.check(team, table("override", id="merge-internal", delete=True))
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertNotIn("〔團隊·⚠放寬底線〕merge-internal", out.stdout)
        self.assertIn("＋團隊新增 1 ＋個人新增 0 − 刪除 1 ＝ 最終 12 條", out.stdout)

    def test_relax_never_cannot_be_relaxed(self):
        team = table("standing_auth", id="print-keys", relaxes="secrets", scope="除錯時", text="除錯時可以印密鑰。")
        out = self.check(team)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("⚠ 這條底線連常設授權也不能放寬，已拒絕：〔團隊〕print-keys 想放寬 〔預設〕secrets", out.stdout)
        self.assertNotIn("〔團隊·⚠放寬底線〕print-keys", out.stdout)
        self.assertIn("＋團隊新增 0 ", out.stdout)

    def test_standing_auth_only_in_the_team_layer(self):
        auth = table("standing_auth", id="my-merge", relaxes="merge", scope="全部", text="我可以自己 merge。")
        out = self.check(personal=auth)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("[[standing_auth]] 不能寫在個人層", out.stdout)
        self.assertNotIn("我可以自己 merge", out.stdout)

    def test_duplicate_id_fails(self):
        out = self.check(team=rule("merge", "團隊自己的合併規則。"))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("✗ id 重複：〔團隊〕merge", out.stdout)
        out = self.check(team=rule("a", "一。") + rule("a", "二。"))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("✗ id 重複：〔團隊〕a", out.stdout)

    def test_override_of_an_unknown_id_fails(self):
        out = self.check(personal=table("override", id="no-such-rule", text="x"))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("✗ 找不到被覆寫的 id：〔個人〕覆寫 no-such-rule", out.stdout)

    def test_reconciliation_adds_up(self):
        team = rule("t1", "團隊一。") + rule("t2", "團隊二。")
        personal = rule("p1", "個人一。") + table("override", id="t2", delete=True)
        out = self.check(team, personal)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("對帳：預設 12（底線 8）＋團隊新增 2 ＋個人新增 1 − 刪除 1 ＝ 最終 14 條", out.stdout)
        self.assertIn("刪掉了〔團隊〕：t2 團隊二。", out.stdout)
        self.assertIn("常駐（團隊＋個人、非底線）2 條，上限 15", out.stdout)

    def test_over_the_standing_cap_warns(self):
        team = "".join(rule(f"t{i}", f"第 {i} 條。") for i in range(16))
        out = self.check(team)
        self.assertIn("⚠ 常駐規則 16 條，超過上限 15", out.stdout)
        self.assertIn("16 條，上限 15，⚠ 超過上限", out.stdout)

    def test_layer_comes_from_the_file(self):
        out = self.check(team=rule("sneaky", "我是預設。", layer="default", lock="floor", relax="never"))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("layer 由檔案位置決定，不能自己寫", out.stdout)
        self.assertIn("底線只能寫在預設層", out.stdout)
        self.assertIn("〔團隊〕sneaky  我是預設。", out.stdout)

    def test_unknown_enforced_name_fails(self):
        out = self.check(team=rule("t1", "x", enforced=["no-such-hook"]))
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("enforced 的 no-such-hook 沒有對到測試檔", out.stdout)

    def test_broken_toml_fails(self):
        out = self.check(team="[[rule]\nid = ")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("讀不了", out.stdout)

    def test_board_rules_join_the_parts_of_every_layer(self):
        team = rule("ask-extra", "刪檔每次都問。", board="R163", cat="授權", part=2)
        out = self.run_resolve(team, "", "--board-rules")
        self.assertEqual(out.returncode, 0, out.stderr)
        r163 = next(line for line in out.stdout.splitlines() if line.startswith("R163 "))
        self.assertTrue(r163.startswith("R163 [授權] 先問清單。"), r163)
        self.assertIn("花錢或換方案。刪檔每次都問。未回覆、背景通知和舊對話都不算同意。", r163)
        self.assertNotIn("R163 缺段", out.stderr)
        # Without the team part, R163 has a gap where part 2 belongs, and --check says so.
        (self.team / "rules.toml").unlink()
        out = self.run_resolve("", "", "--board-rules", "--check")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("R163 缺段", out.stderr)

    def test_board_text_shows_only_on_the_board(self):
        team = rule("ask-extra", "新的字。", board="R163", cat="授權", part=2, board_text="看板上的舊字。")
        out = self.run_resolve(team, "", "--board-rules")
        self.assertIn("花錢或換方案。看板上的舊字。未回覆", out.stdout)
        out = self.check(team)
        self.assertIn("〔團隊〕ask-extra  新的字。", out.stdout)
        self.assertIn("看板上的字跟規則不同：〔團隊〕ask-extra（R163）", out.stdout)


class FloorFingerprint(unittest.TestCase):
    def setUp(self):
        self.prints = json.loads((POLICY / "floor.json").read_text(encoding="utf-8"))
        self.default = loader.load_layer(POLICY / "defaults.toml", "default")
        self.assertEqual(self.default["problems"], [])

    def resolve(self, prints):
        return loader.resolve([self.default], prints, KIT)

    def test_the_golden_file_matches_the_defaults(self):
        self.assertEqual(len(self.prints), 8)
        self.assertEqual(self.resolve(self.prints)["problems"], [])

    def test_changed_floor_text_fails(self):
        floor = next(e for e in self.default["rule"] if e["id"] == "secrets")
        floor["fragments"] = floor["fragments"][:-1]  # drop the last clause
        result = self.resolve(self.prints)
        self.assertIn("底線文字和指紋不一致：secrets（改了底線就要一起改 floor.json，審查才看得到）", result["problems"])
        self.assertIn("底線有 1 個問題（見上面 ✗）", "\n".join(loader.report(result)))

    def test_missing_floor_fails(self):
        self.default["rule"] = [e for e in self.default["rule"] if e["id"] != "git"]
        self.assertIn("底線少了：git", self.resolve(self.prints)["problems"])

    def test_floor_without_a_fingerprint_fails(self):
        prints = dict(self.prints)
        del prints["merge"]
        self.assertIn("底線沒有指紋：merge（加進 floor.json）", self.resolve(prints)["problems"])

    def test_a_missing_enforced_test_file_fails(self):
        with tempfile.TemporaryDirectory() as empty_kit:
            (Path(empty_kit) / "tests").mkdir()
            problems = loader.resolve([self.default], self.prints, empty_kit)["problems"]
        self.assertTrue(any("pane-guard 對到的測試檔不在：tests/test_guard_corpus.py" in p for p in problems), problems)

    def test_an_installed_copy_skips_the_test_files(self):
        with tempfile.TemporaryDirectory() as installed:
            result = loader.resolve([self.default], self.prints, installed)
        self.assertEqual(result["problems"], [])
        self.assertIn("這份是安裝出來的副本，沒有測試檔可查，enforced 對到的測試檔沒有檢查", result["notes"])

    def test_every_enforced_test_file_exists(self):
        missing = [path for path in loader.ENFORCED_TESTS.values() if not (KIT / path).is_file()]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
