#!/usr/bin/env python3
"""corvo-setup and corvo-update: install the features a person picked, and bring them up to date when they choose.

corvo_kit.py setup  [--list] [--features a,b | --all]   pick features, install exactly those, remove the rest
corvo_kit.py update [--list] [--apply a,b | --all] [--no-pull]   show what is new, changed or not started, apply the chosen
corvo_kit.py uninstall                                  remove links, hooks and installed files; ~/.orch/config.md stays

The kit is copied to ${ORCH_HOME:-~/.orch}/install, so a git pull changes nothing until corvo-update applies it, and an
unpicked feature's files are simply not there. ${CLAUDE_CONFIG_DIR:-~/.claude}/skills/<skill> links into that copy.
The choice lives in ~/.orch/setup.json. The kit never starts a service or fills in a credential itself: it says what is
left to do and checks whether it was done.

A profile (setup.json "profile", set by `orch setup --profile <name>`, see setup/profile.py) is a pack in
integrations/<name>/. Every install and update then lays it over core: team/* goes to the installed team/,
personal/hooks/* next to the kit's hooks, and skill-snippets/<NAME>.md replaces the <!-- snippet:NAME --> markers in the
installed SKILL.md. Without a profile the markers' generic text stays and the markers go.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

KIT = Path(__file__).resolve().parent.parent
SKILLS = ("orch", "orch-reset", "corvo-setup", "corvo-update")


def orch_home():
    return Path(os.environ.get("ORCH_HOME") or "~/.orch").expanduser()


def install_dir():
    return orch_home() / "install"


def config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()


def manifest():
    return json.loads((KIT / "features.json").read_text(encoding="utf-8"))


def read_setup():
    try:
        return json.loads((orch_home() / "setup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"features": {}, "known": [], "config_dirs": []}


def write_setup(setup):
    setup["kit"] = str(KIT)
    setup["commit"] = git("rev-parse", "--short", "HEAD") or ""
    setup["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    write_atomic(orch_home() / "setup.json", json.dumps(setup, ensure_ascii=False, indent=1) + "\n")


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def git(*args):
    r = subprocess.run(["git", "-C", str(KIT), *args], capture_output=True, text=True, check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------- profiles: a pack in integrations/<name>/ laid over core ----------

SKILL_DOC = "skills/orch/SKILL.md"
BLOCK = re.compile(r"^<!-- snippet:(?P<name>[\w-]+) -->\n(?P<body>.*?)^<!-- /snippet:(?P=name) -->\n", re.M | re.S)
MARK = re.compile(r"<!-- snippet:(?P<name>[\w-]+) -->")


def profiles():
    base = KIT / "integrations"
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []


def profile_dir(name):
    if not profiles():
        sys.exit(f"✗ 沒有這個 profile：{name}。這份 kit 沒有任何設定包（integrations/<名字>/ 不存在），設定包不隨 kit 發布，"
                 "要用就自己放進 integrations/。沒裝任何東西。")
    if name not in profiles():
        sys.exit(f"✗ 沒有這個 profile：{name}。可選：{'、'.join(profiles())}（kit 的 integrations/ 底下）")
    return KIT / "integrations" / name


def profile_overlay(profile):
    """Installed path -> the profile's file that goes there, instead of the kit's or besides it."""
    if not profile:
        return {}
    base, out = profile_dir(profile), {}
    for folder, dest in (("team", "team"), ("personal/hooks", "skills/orch/scripts/hooks")):
        for src in sorted((base / folder).glob("*")):
            if src.is_file():
                out[f"{dest}/{src.name}"] = src
    return out


def snippets(profile):
    """NAME -> the text for <!-- snippet:NAME -->, without the snippet file's own leading comment lines."""
    folder = profile_dir(profile) / "skill-snippets" if profile else None
    out = {}
    for path in sorted(folder.glob("*.md")) if folder and folder.is_dir() else ():
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        while lines and lines[0].lstrip().startswith("<!--"):
            lines.pop(0)
        out[path.stem] = "".join(lines)
    return out


def render_skill(text, snips):
    """A block takes the snippet when there is one, else keeps its generic text; an inline marker takes the snippet or
    nothing. No marker survives."""
    def block(m):
        if m["name"] not in snips:
            return m["body"]
        body = snips[m["name"]]
        return body if body.endswith("\n") else body + "\n"

    text = BLOCK.sub(block, text)
    return MARK.sub(lambda m: snips.get(m["name"], "").rstrip("\n"), text)


def skill_markers(text):
    return sorted(set(MARK.findall(text)))


def feature_sources(feature, profile=None):
    """Installed path -> the file it is copied from: the kit's own, and for core the profile's overlay on top."""
    out = {}
    for pattern in feature.get("files", []) + feature.get("extra_files", []):
        for hit in glob.glob(str(KIT / pattern)):
            if os.path.isfile(hit) and "__pycache__" not in hit:
                out[os.path.relpath(hit, KIT)] = Path(hit)
    if feature.get("required"):
        out.update(profile_overlay(profile))
    return out


def installed_text(rel, src, profile):
    """SKILL.md goes in rendered for the profile; None means a plain copy."""
    return render_skill(src.read_text(encoding="utf-8"), snippets(profile)) if rel == SKILL_DOC else None


def feature_files(feature, profile=None):
    """Relative path -> hash of what an install of this feature puts there, right now."""
    out = {}
    for rel, src in feature_sources(feature, profile).items():
        text = installed_text(rel, src, profile)
        out[rel] = sha(src) if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()
    return out


def fill(text):
    scripts = install_dir() / "skills/orch/scripts"
    return text.replace("{orch_home}", str(orch_home())).replace("{install}", str(install_dir())).replace("{scripts}", str(scripts))


def render(rel, feature):
    """Machine-specific copies of templates: only in the installed file, never in the kit."""
    if rel not in feature.get("render", ()):
        return
    path = install_dir() / rel
    words = {"__HOME__": str(Path.home()), "__INSTALL__": str(install_dir()),
             "__NODE__": shutil.which("node") or "/usr/local/bin/node",
             "__CLOUDFLARED__": shutil.which("cloudflared") or "/usr/local/bin/cloudflared"}
    text = path.read_text(encoding="utf-8")
    for key, value in words.items():
        text = text.replace(key, value)
    path.write_text(text, encoding="utf-8")


# ---------- hooks in settings.json: only ever add or remove our own entries, keep everything else as it is ----------

def hook_command(spec):
    script = shlex.quote(str(install_dir() / "skills/orch/scripts/hooks" / spec["script"]))
    args = f" {spec['args']}" if spec.get("args") else ""
    return f'f={script}; [ -f "$f" ] || exit 0; python3 "$f"{args}'


def hook_entry(spec):
    hook = {"type": "command", "command": hook_command(spec), "timeout": spec.get("timeout", 5)}
    if spec.get("asyncRewake"):
        hook["asyncRewake"] = True
    entry = {"hooks": [hook]}
    if spec.get("matcher"):
        entry["matcher"] = spec["matcher"]
    return entry


def is_ours(hook):
    return isinstance(hook, dict) and str(install_dir() / "skills/orch/scripts/hooks") in str(hook.get("command", ""))


def without_ours(entries):
    """Drop only the kit's own hooks: someone may have added theirs to the same entry. An entry left empty goes too."""
    kept = []
    for entry in entries:
        inner = entry.get("hooks") if isinstance(entry, dict) else None
        if not isinstance(inner, list) or not any(is_ours(h) for h in inner):
            kept.append(entry)
            continue
        rest = [h for h in inner if not is_ours(h)]
        if rest:
            kept.append({**entry, "hooks": rest})
    return kept


def read_settings(config):
    path = config / "settings.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        sys.exit(f"✗ {path} 不是合法 JSON，沒有動它。修好再跑一次。")
    return data if isinstance(data, dict) else {}


def wire_hooks(config, specs):
    """Make the account's settings hold exactly these of our hooks. Returns True when it had to change the file."""
    path = config / "settings.json"
    settings = read_settings(config)
    before = json.dumps(settings, sort_keys=True)
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    for event in list(hooks):
        if isinstance(hooks[event], list):
            hooks[event] = without_ours(hooks[event])
            if not hooks[event]:
                del hooks[event]
    for spec in specs:
        hooks.setdefault(spec["event"], []).append(hook_entry(spec))
    if hooks:
        settings["hooks"] = hooks
    else:
        settings.pop("hooks", None)
    if json.dumps(settings, sort_keys=True) == before:
        return False
    if path.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, path.with_name(f"settings.json.bak-orch-{stamp}"))
    write_atomic(path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
    return True


def hooks_wired(config, specs):
    hooks = read_settings(config).get("hooks") or {}
    wired = {(event, h.get("command")) for event, entries in hooks.items() if isinstance(entries, list) for e in entries
             if isinstance(e, dict) for h in e.get("hooks", []) if isinstance(h, dict)}
    return all((s["event"], hook_command(s)) in wired for s in specs)


# ---------- skill links ----------

def link_skills(config):
    """Never replaces a file or folder the kit did not make; a link to an older kit clone is ours to move."""
    dest = config / "skills"
    dest.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in SKILLS:
        src, dst = install_dir() / "skills" / name, dest / name
        if dst.is_symlink():
            target = os.readlink(dst)
            if target == str(src):
                continue
            if not target.endswith(f"/skills/{name}") or not Path(target).parent.parent.joinpath("features.json").exists():
                print(f"✗ {dst} 已經連到別的地方（{target}）。確定不用了就先刪掉那個連結，再跑一次。", file=sys.stderr)
                failed = True
                continue
            dst.unlink()
        elif dst.exists():
            print(f"✗ {dst} 已經有東西（不是這個 kit 放的），沒有動它。改名或移走之後再跑一次。", file=sys.stderr)
            failed = True
            continue
        dst.symlink_to(src)
    return not failed


def unlink_skills(config):
    for name in SKILLS:
        dst = config / "skills" / name
        if dst.is_symlink() and os.readlink(dst) == str(install_dir() / "skills" / name):
            dst.unlink()


def write_commands():
    for name, sub in (("corvo-setup", "setup"), ("corvo-update", "update")):
        path = orch_home() / "bin" / name
        write_atomic(path, f'#!/bin/sh\nexec python3 {shlex.quote(str(Path(__file__).resolve()))} {sub} "$@"\n')
        path.chmod(0o755)


# ---------- install and remove one feature ----------

def install_feature(name, feature, setup):
    """Copy the feature's files. A file changed by hand since the last install is kept aside first, never lost."""
    old = setup["features"].get(name, {}).get("files", {})
    profile = setup.get("profile")
    sources = feature_sources(feature, profile)
    now = feature_files(feature, profile)
    root, saved = install_dir(), []
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for rel, record in old.items():
        target = root / rel
        if target.exists() and sha(target) != record["installed"]:
            keep = orch_home() / "archive" / f"local-edits-{stamp}" / rel
            keep.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, keep)
            saved.append(rel)
        if rel not in now:
            target.unlink(missing_ok=True)
    files = {}
    for rel, source_hash in now.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = installed_text(rel, sources[rel], profile)
        if text is None:
            shutil.copy2(sources[rel], target)
            render(rel, feature)
        else:
            target.write_text(text, encoding="utf-8")
        files[rel] = {"source": source_hash, "installed": sha(target)}
    setup["features"][name] = {"files": files}
    for rel in saved:
        print(f"⚠ 你改過 {rel}，舊內容留在 {orch_home() / 'archive' / f'local-edits-{stamp}' / rel}")


def remove_feature(name, setup):
    for rel in setup["features"].get(name, {}).get("files", {}):
        (install_dir() / rel).unlink(missing_ok=True)
    setup["features"].pop(name, None)


def remember_config(setup):
    config = str(config_dir())
    if config not in setup["config_dirs"]:
        setup["config_dirs"].append(config)


def rewire_all(setup, features, only=None):
    """only: the features the user just chose. Everyone else's hooks stay as they are, even if someone took one out."""
    changed = []
    for config in setup["config_dirs"]:
        specs = [(n, s) for n in setup["features"] if n in features for s in features[n].get("hooks", [])]
        keep = [s for n, s in specs if only is None or n in only or hooks_wired(Path(config), [s])]
        if wire_hooks(Path(config), keep):
            changed.append(config)
    return changed


# ---------- state ----------

def is_active(feature, setup):
    specs = feature.get("hooks", [])
    if specs and not all(hooks_wired(Path(c), specs) for c in setup["config_dirs"]):
        return False
    if feature.get("check"):
        r = subprocess.run(["bash", "-c", fill(feature["check"])], capture_output=True, check=False, timeout=30)
        return r.returncode == 0
    return True


def compare(setup, features):
    """What the repo has that this machine does not: file-level, so no one has to remember to bump a version."""
    added, changed, not_started, unpicked, gone = [], [], [], [], []
    for name, feature in features.items():
        if name not in setup["features"]:
            (unpicked if name in setup["known"] else added).append(name)
            continue
        old = {rel: rec["source"] for rel, rec in setup["features"][name]["files"].items()}
        now = feature_files(feature, setup.get("profile"))
        delta = sorted(r for r in set(old) | set(now) if old.get(r) != now.get(r))
        if delta:
            changed.append((name, delta))
        if not is_active(feature, setup):
            not_started.append(name)
    for name in setup["features"]:
        if name not in features:
            gone.append(name)
    return {"added": added, "changed": changed, "not_started": not_started, "unpicked": unpicked, "gone": gone}


def steps_of(feature):
    lines = [fill(s) for s in feature.get("steps", [])]
    return lines or ["跑 corvo-update 重新接上 hook"]


def print_steps(names, features, setup):
    pending = [n for n in names if n in features and not is_active(features[n], setup)]
    if pending:
        print("\n還沒啟動，要你做的事：")
        for name in pending:
            print(f"- {features[name]['title']}（{name}）")
            for step in steps_of(features[name]):
                print(f"    {step}")


# ---------- commands ----------

def parse_names(text, features):
    names = [x.strip() for x in text.split(",") if x.strip()]
    unknown = [n for n in names if n not in features]
    if unknown:
        sys.exit(f"✗ 沒有這個功能：{'、'.join(unknown)}。可選：{'、'.join(features)}")
    return names


def ask(prompt):
    try:
        return input(prompt)
    except EOFError:
        return None


def choose_interactively(features, picked):
    order = list(features)
    while True:
        print()
        for i, name in enumerate(order, 1):
            mark = "必裝" if features[name].get("required") else ("[x]" if name in picked else "[ ]")
            print(f"{i:>2}. {mark:<4} {name:<13} {features[name]['title']}：{features[name]['desc']}")
        answer = ask("\n輸入編號切換勾選（空白分隔），直接 Enter 開始安裝：")
        if answer is None:
            sys.exit("沒有輸入，什麼都沒裝。不用互動的話用 --features a,b 或 --all。")
        if not answer.strip():
            return picked
        for word in answer.split():
            if word.isdigit() and 1 <= int(word) <= len(order) and not features[order[int(word) - 1]].get("required"):
                name = order[int(word) - 1]
                picked.symmetric_difference_update({name})


def cmd_setup(a):
    features = manifest()
    setup = read_setup()
    if setup.get("links") is False and not a.list:
        # Its skill link and hooks were set up by hand: corvo-setup would add a second link and a second copy of each hook.
        sys.exit(f"✗ 這份安裝是 orch setup --profile {setup.get('profile')} 裝的，skill 連結和 hook 由你自己接。"
                 f"要重裝或改功能就再跑一次 orch setup --profile {setup.get('profile')}；更新用 corvo-update。")
    current = set(setup["features"]) or {n for n, f in features.items() if f.get("default")}
    if a.list:
        for name, feature in features.items():
            state = "必裝" if feature.get("required") else ("已裝" if name in setup["features"] else "未裝")
            print(f"{state}  {name:<13} {feature['title']}：{feature['desc']}")
        return 0
    if a.all:
        picked = set(features)
    elif a.features is not None:
        picked = set(parse_names(a.features, features))
    else:
        print("要裝哪些功能？之後可以再跑 corvo-setup 改。")
        picked = choose_interactively(features, current)
    picked.add("core")
    for name in sorted(set(setup["features"]) - picked):
        remove_feature(name, setup)
        print(f"· 拿掉 {name}")
    for name in sorted(picked, key=list(features).index):
        install_feature(name, features[name], setup)
        print(f"✓ {name}")
    setup["known"] = sorted(set(setup["known"]) | set(features))
    remember_config(setup)
    if not link_skills(config_dir()):
        write_setup(setup)
        return 1
    accounts = orch_home() / "accounts.json"
    if not accounts.exists():
        # One account: orch and its 小弟 share it, so it must take work. Written out, so the choice is visible.
        write_atomic(accounts, json.dumps({"claude": [{"name": "claude", "config_dir": str(config_dir())}],
                                           "forbid_dispatch": []}, indent=1) + "\n")
    write_commands()
    for config in rewire_all(setup, features):
        print(f"✓ hook 接到 {config}/settings.json（原檔備份在同一個資料夾）")
    write_setup(setup)
    print(f"\n選擇記在 {orch_home() / 'setup.json'}；之後更新跑 {orch_home() / 'bin/corvo-update'} 或 /corvo-update。")
    print_steps(setup["features"], features, setup)
    subprocess.run([str(install_dir() / "skills/orch/scripts/doctor.sh")], check=False)
    print("\n下一步：打開 herdr，在裡面開 Claude Code，打 /orch-reset。")
    return 0


def pull():
    if git("rev-parse", "--abbrev-ref", "@{u}") is None:
        print("· 這個 clone 沒有上游，用本機版本比對。")
        return
    r = subprocess.run(["git", "-C", str(KIT), "pull", "--ff-only", "--quiet"], capture_output=True, text=True, check=False)
    if r.returncode:
        print("⚠ 拉不到新版（clone 有本機修改或分岔了），用本機版本比對。")


def print_report(state, features):
    def line(name, extra=""):
        print(f"  {name:<13} {features[name]['title']}{extra}")

    print("新增的功能：" if state["added"] else "新增的功能：沒有")
    for name in state["added"]:
        line(name, f"：{features[name]['desc']}")
    print("有變更：" if state["changed"] else "有變更：沒有")
    for name, delta in state["changed"]:
        line(name, f"（{len(delta)} 個檔案：{'、'.join(os.path.basename(d) for d in delta[:5])}{'…' if len(delta) > 5 else ''}）")
        if features[name].get("after_update"):
            print(f"  {'':<13} 套用後：{fill(features[name]['after_update'])}")
    print("裝了但尚未啟動：" if state["not_started"] else "裝了但尚未啟動：沒有")
    for name in state["not_started"]:
        line(name)
        for step in steps_of(features[name]):
            print(f"  {'':<13} 要做：{step}")
    if state["gone"]:
        print("repo 已經拿掉：")
        for name in state["gone"]:
            print(f"  {name}")
    if state["unpicked"]:
        print(f"當初沒勾的（要裝也可以選）：{'、'.join(state['unpicked'])}")


def cmd_update(a):
    features = manifest()
    setup = read_setup()
    if not setup["features"]:
        print("還沒裝過：先跑 corvo-setup。")
        return 1
    if not a.no_pull:
        pull()
        features = manifest()
    state = compare(setup, features)
    print_report(state, features)
    changed = [n for n, _ in state["changed"]]
    choices = state["added"] + changed + state["gone"] + state["unpicked"]
    fixable = [n for n in state["not_started"] if features[n].get("hooks") and n not in changed]
    choices += fixable
    if a.list:
        return 0
    if not choices and not state["not_started"]:
        print("\n都是最新的。")
        return 0
    if a.all:
        picked = state["added"] + changed + state["gone"] + fixable
    elif a.apply is not None:
        picked = [x.strip() for x in a.apply.split(",") if x.strip()]
        bad = [n for n in picked if n not in choices]
        if bad:
            sys.exit(f"✗ 這些不用套用或不存在：{'、'.join(bad)}。可選：{'、'.join(choices) or '（沒有）'}")
    else:
        if not choices:
            print("\n沒有可以自動套用的，上面「要做」的事做完就算啟動。")
            return 0
        print()
        for i, name in enumerate(choices, 1):
            print(f"{i:>2}. {name}")
        answer = ask("\n要套用哪些？輸入編號（空白分隔）或 all，直接 Enter 不套用：")
        if not answer or not answer.strip():
            print("沒有套用。")
            return 0
        words = answer.split()
        picked = list(choices) if words == ["all"] else [choices[int(w) - 1] for w in words if w.isdigit() and 1 <= int(w) <= len(choices)]
    if not picked:
        print("沒有套用。")
        return 0
    if "core" in changed and "core" not in picked:
        picked.append("core")  # the other features' scripts are built against this core
        print("· 一併更新 core：其他功能的腳本依賴它")
    for name in sorted(picked, key=lambda n: list(features).index(n) if n in features else -1):
        if name in features:
            install_feature(name, features[name], setup)
            print(f"✓ {name}")
        else:
            remove_feature(name, setup)
            print(f"· 拿掉 {name}")
    setup["known"] = sorted(set(setup["known"]) | set(picked))
    if setup.get("links", True):  # orch setup --profile leaves links and hooks to the person, and so does every update
        remember_config(setup)
        if not link_skills(config_dir()):
            write_setup(setup)
            return 1
    for config in rewire_all(setup, features, only=picked):
        print(f"✓ hook 更新到 {config}/settings.json（原檔備份在同一個資料夾）")
    write_setup(setup)
    for name in picked:
        if name in features and features[name].get("after_update"):
            print(f"· {name} 套用後：{fill(features[name]['after_update'])}")
    print_steps([n for n in picked if n in setup["features"]], features, setup)
    return 0


def cmd_uninstall(_):
    setup = read_setup()
    for config in set(setup["config_dirs"]) | {str(config_dir())}:
        unlink_skills(Path(config))
        wire_hooks(Path(config), []) if (Path(config) / "settings.json").exists() else None
    shutil.rmtree(install_dir(), ignore_errors=True)
    for name in ("corvo-setup", "corvo-update"):
        (orch_home() / "bin" / name).unlink(missing_ok=True)
    try:
        (orch_home() / "bin").rmdir()  # only if nothing else lives there
    except OSError:
        pass
    (orch_home() / "setup.json").unlink(missing_ok=True)
    print(f"✓ 拿掉了。你的個人設定還在 {orch_home()}，不要了就自己刪掉。")
    if "live" in setup["features"]:
        print("live 看板的 launchd 和 tunnel 是你自己開的，要停也要自己停：看 live/README.md 最後一段。")
    return 0


def main():
    sys.stdout.reconfigure(line_buffering=True)  # doctor.sh prints straight to the same stream
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--list", action="store_true")
    s.add_argument("--all", action="store_true")
    s.add_argument("--features")
    u = sub.add_parser("update")
    u.add_argument("--list", action="store_true")
    u.add_argument("--all", action="store_true")
    u.add_argument("--apply")
    u.add_argument("--no-pull", action="store_true")
    sub.add_parser("uninstall")
    a = parser.parse_args()
    return {"setup": cmd_setup, "update": cmd_update, "uninstall": cmd_uninstall}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
