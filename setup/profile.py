#!/usr/bin/env python3
"""orch setup --profile <name> [--dry-run]: install every feature with a settings pack laid over it, for a machine whose
skill link and hooks are already set up by hand.

The pack is the kit's integrations/<name>/. What it does, in order:
1. Installs every feature into ${ORCH_HOME:-~/.orch}/install, like corvo-setup --all, with the pack over core
   (setup/corvo_kit.py: team/* into the installed team/, personal/hooks/* next to the kit's hooks, skill-snippets into the
   installed SKILL.md). It links no skill and touches no settings.json: setup.json records "links": false, so corvo-update
   leaves them alone too.
2. Copies personal/{accounts.json,settings.json,rules.toml} into ${ORCH_HOME} only when absent, and personal/bin/* into
   ${ORCH_HOME}/bin only when absent. Nothing already there is overwritten; what was kept is printed.
3. Prints a summary, then the pack's setup-next.md (what to do by hand next), filled in. It runs none of it.
--dry-run prints the same plan and writes nothing.
"""
import argparse
import filecmp
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corvo_kit as kit  # noqa: E402

PERSONAL = ("accounts.json", "settings.json", "rules.toml")


def personal_plan(pack):
    """(source, destination, what happens) for every personal file: copy when absent, otherwise keep what is there."""
    rows = [(pack / "personal" / name, kit.orch_home() / name) for name in PERSONAL]
    rows += [(src, kit.orch_home() / "bin" / src.name) for src in sorted((pack / "personal/bin").glob("*")) if src.is_file()]
    out = []
    for src, dst in rows:
        if not src.is_file():
            continue
        if not dst.exists():
            out.append((src, dst, "copy"))
        else:
            out.append((src, dst, "same" if dst.is_file() and filecmp.cmp(src, dst, shallow=False) else "kept"))
    return out


def install_plan(features, profile):
    rows = []
    for name, feature in features.items():
        rows.append((name, len(kit.feature_sources(feature, profile))))
    return rows


def show_home(path):
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text.startswith(home + "/") else text


def print_plan(profile, features, personal):
    verb = "會"
    inst = kit.install_dir()
    print(f"profile {profile}：kit 的 integrations/{profile}/，裝到 {show_home(inst)}")
    print("\n功能（全部裝，不接 hook、不連 skill）：")
    for name, count in install_plan(features, profile):
        print(f"  {name:<13} {count} 個檔")
    overlay = kit.profile_overlay(profile)
    if overlay:
        print(f"\n{profile} 蓋在 core 上{verb}放的檔：")
        for rel, src in overlay.items():
            print(f"  {rel}  ← {src.relative_to(kit.KIT)}")
    snips = kit.snippets(profile)
    markers = kit.skill_markers((kit.KIT / kit.SKILL_DOC).read_text(encoding="utf-8"))
    print(f"\n安裝出來的 SKILL.md {verb}換上的段落：{'、'.join(n for n in markers if n in snips) or '沒有'}"
          f"（kit 裡的 SKILL.md 不動）")
    plain = [n for n in markers if n not in snips]
    if plain:
        print(f"  留通用文字：{'、'.join(plain)}")
    print(f"\n個人設定（{show_home(kit.orch_home())}，已經有的一律不蓋）：")
    for src, dst, what in personal:
        label = {"copy": f"{verb}複製", "same": "已經有，內容一樣", "kept": f"已經有，保留你的（和 {src.relative_to(kit.KIT)} 不同）"}[what]
        print(f"  {show_home(dst)}：{label}")


def next_steps(pack):
    path = pack / "setup-next.md"
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8")
    for key, value in (("{install}", kit.install_dir()), ("{orch_home}", kit.orch_home()), ("{config}", kit.config_dir()),
                       ("{skill}", kit.install_dir() / "skills/orch")):
        text = text.replace(key, show_home(value))
    return text


def check_snippets(profile):
    """A snippet with no marker in SKILL.md would silently never reach orch."""
    markers = set(kit.skill_markers((kit.KIT / kit.SKILL_DOC).read_text(encoding="utf-8")))
    orphans = sorted(set(kit.snippets(profile)) - markers)
    if orphans:
        sys.exit(f"✗ integrations/{profile}/skill-snippets 有 SKILL.md 沒有標記的段落：{'、'.join(orphans)}。沒裝任何東西。")


def run(profile, dry):
    pack = kit.profile_dir(profile)
    check_snippets(profile)
    features = kit.manifest()
    setup = kit.read_setup()
    if setup["features"] and setup.get("links", True):
        sys.exit("✗ 這裡已經有 corvo-setup 裝的版本（有連 skill、接 hook）。--profile 只給 skill 連結和 hook 自己接的安裝；"
                 "要換過來先跑 corvo-setup uninstall。沒裝任何東西。")
    personal = personal_plan(pack)
    print_plan(profile, features, personal)
    if dry:
        print("\n--dry-run：什麼都沒寫。")
        return 0
    setup["profile"] = profile
    setup["links"] = False
    print()
    for name, feature in features.items():
        kit.install_feature(name, feature, setup)
        print(f"✓ {name}")
    setup["known"] = sorted(set(setup["known"]) | set(features))
    kit.write_setup(setup)
    for src, dst, what in personal:
        if what == "copy":
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    copied = [show_home(d) for _, d, w in personal if w == "copy"]
    kept = [show_home(d) for _, d, w in personal if w != "copy"]
    print(f"✓ 個人設定複製了 {len(copied)} 個{('：' + '、'.join(copied)) if copied else ''}")
    if kept:
        print(f"· 已經有、沒動：{'、'.join(kept)}")
    print(f"\n裝好了：{show_home(kit.install_dir())}（選擇記在 {show_home(kit.orch_home() / 'setup.json')}）。"
          "沒有動任何 settings.json，也沒有建 skill 連結。")
    steps = next_steps(pack)
    if steps:
        print("\n" + steps.rstrip())
    return 0


def main(argv=None):
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(prog="orch setup", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", required=True, help="a pack in the kit's integrations/ folder")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    a = parser.parse_args(argv)
    return run(a.profile, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
