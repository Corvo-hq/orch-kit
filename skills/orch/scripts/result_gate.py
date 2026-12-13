#!/usr/bin/env python3
"""One preservation gate shared by Done and destructive cleanup.

Plan: <main>/.orch/result-plans/K<n>.json, {sources: [{agent, worktree,
paths: [relative result/attachment paths], no_local_results: <explicit reason>}]}.
Each participant must be covered. Existing .orch/results is included even if ignored.
Archives are immutable, content-addressed versions, never overwritten or removed here.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import unquote, urlsplit


class ResultError(ValueError):
    pass


SKIP_DIRS = ("node_modules", ".git", ".venv", "__pycache__")
SECRET_NAME = re.compile(r"(^\.env|[-_]env\.|credentials|auth\.json|private.?key|token)", re.IGNORECASE)
# git worktree remove deletes ignored files too. These can be rebuilt; anything else ignored needs saving first.
REBUILDABLE = re.compile(r"(^|/)(node_modules|\.turbo|\.next|dist|build|coverage|\.stryker-tmp|__pycache__|\.venv|\.claude|data)(/|$)"
                         r"|(^|/)\.env|\.tsbuildinfo$|(^|/)next-env\.d\.ts$|(^|/)local\.db|\.duckdb|^\.orch/")


def under(path, parent):
    return str(path) == str(parent) or str(path).startswith(str(parent) + "/")


def released_worktrees(t):
    """Worktrees a finished worker already gave back while the card stayed open: archived, and gone from disk."""
    saved = t.get("worker_saved")
    return [p for p in saved if not Path(p).exists()] if isinstance(saved, dict) else []


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def regular(path):
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise ResultError(f"不接受 symlink：{path}")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ResultError(f"不是一般檔案：{path}")
    return path.read_bytes()


def same_copy(copy, original):
    """True when copy is an identical copy of original: the same bytes for a file, or for a folder the same files at
    the same places with the same bytes (no symlinks anywhere)."""
    if copy.is_symlink() or original.is_symlink():
        return False
    if copy.is_file() and original.is_file():
        return copy.read_bytes() == original.read_bytes()
    if not (copy.is_dir() and original.is_dir()):
        return False

    def files(base):
        out = {}
        for f in sorted(base.rglob("*")):
            if f.is_symlink():
                return None
            if f.is_file():
                out[f.relative_to(base).as_posix()] = f.read_bytes()
        return out

    a, b = files(copy), files(original)
    return a is not None and a == b and bool(a)


def main_root(d):
    root = Path(d.get("cfg", {}).get("repo_dir", ""))
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ResultError("未設定有效的主目錄 cfg.repo_dir")
    try:
        probe = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                               capture_output=True, text=True, timeout=10, check=False)
    except subprocess.TimeoutExpired as e:
        raise ResultError("無法及時核對主 checkout") from e
    if probe.returncode or Path(probe.stdout.strip()).parent.resolve() != root.resolve():
        raise ResultError("cfg.repo_dir 不是 git 主 checkout，不能把 worktree 冒充主目錄")
    return root.resolve()


def reported_path(ref, wt):
    if ref.startswith("file:"):
        uri = urlsplit(ref)
        if uri.netloc not in ("", "localhost"):
            raise ResultError("本機結果不能指向遠端 file URI")
        ref = unquote(uri.path)
    path = Path(ref).expanduser()
    if not path.is_absolute():
        path = wt / path
    # Check before abspath collapses '..' so a symlink/../file spelling cannot evade the guard.
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise ResultError(f"不接受 symlink：{path}")
    return Path(os.path.abspath(path))


def checkout_of(path, _cache={}):
    """The git toplevel a directory sits in, or None for a directory outside git (a scratchpad) or one that is gone."""
    path = str(path or "")
    if path not in _cache:
        top = None
        if path and Path(path).is_dir():
            r = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                               timeout=10, check=False)
            top = str(Path(r.stdout.strip()).resolve()) if r.returncode == 0 and r.stdout.strip() else None
        _cache[path] = top
    return _cache[path]


def worktree_root(cwd, root, known=()):
    """The checkout a cwd belongs to: its git toplevel, or for a worktree already deleted, <main>/.worktrees/<name> or
    the outermost other known directory above it (never main itself). None outside git, or when nothing fits."""
    top = checkout_of(cwd)
    if top or not cwd or Path(cwd).exists():
        return top
    path, worktrees = Path(cwd), root / ".worktrees"
    if worktrees in path.parents:
        return str(worktrees / path.relative_to(worktrees).parts[0])
    above = [k for k in known if k and k != cwd and under(cwd, k) and not under(str(root), k)]
    return min(above, key=len) if above else None


def at_checkout(o, listed, root, known=()):
    """An observation with its cwd moved to the worktree it belongs to: agents often run in a subdirectory (apps/web)
    or a scratchpad while their results sit in the worktree's root .orch/. Outside git the checkout holding the
    reported file decides; a directory outside git that the plan lists as this agent's source keeps only results with
    no checkout of their own (main .orch files, scratch files). None: nothing to keep (no result, outside git)."""
    cwd = str(o.get("cwd") or "")
    if not cwd:
        return o
    top = worktree_root(cwd, root, known)
    if top:
        return dict(o, cwd=top)
    if not Path(cwd).is_dir():
        return o  # gone, and nothing says which worktree it was
    here = (o.get("agent"), Path(cwd).resolve()) in listed
    ref = str(o.get("result") or "")
    if not ref or re.match(r"^https?://", ref):
        return o if here or ref else None
    try:
        path = reported_path(ref, Path(cwd))
    except ResultError:
        return o
    if here and (root / ".orch" in path.parents or under(path, Path(cwd).resolve())):
        return o
    top = checkout_of(path.parent)
    return dict(o, cwd=top) if top else o


def observations(d, t, root, sources):
    """What the card says each agent produced, cwds moved to their worktrees: (observed, main_refs, gave_back, agents).
    The same reading feeds the Done check and the plan draft, so a draft agrees with what the check will ask for."""
    agents = [a.strip() for a in str(t.get("a") or "orch").split(",") if a.strip()]
    gone = released_worktrees(t)

    def released(ref):
        # After a release the card points at the worker archive, which is already saved and never moves.
        return bool(ref) and (any(under(ref, p) for p in gone) or under(ref, root / f".orch/results/K{t['k']}/workers"))

    raw = [o for o in t.get("result_sources", []) if isinstance(o, dict)]
    observed = [o for o in raw if not (released(o.get("cwd")) or released(o.get("result")))]
    listed = {(s.get("agent"), Path(s.get("worktree", ""))) for s in sources}
    known = {str(s.get("worktree", "")) for s in sources} | {str(o.get("cwd") or "") for o in raw} | {str(t.get("cwd") or "")}
    observed = [o for o in (at_checkout(o, listed, root, known) for o in observed) if o is not None]
    # Gave back: released work, and nothing left that still counts (a scratchpad with no result does not).
    gave_back = {o.get("agent") for o in raw if released(o.get("cwd"))} - {o.get("agent") for o in observed}
    card_cwd = t.get("cwd")
    if card_cwd and not released(card_cwd):
        card_cwd = worktree_root(card_cwd, root, known) or card_cwd
    if t.get("cwd") and not released(t["cwd"]):
        owner = next((o.get("agent") for o in observed if o.get("cwd") == card_cwd), agents[0])
        observed.append({"agent": owner, "cwd": card_cwd, "result": ""})
    local_refs = [str(t.get("res_path") or "")]
    if re.match(r"^(?:/|\./|\.\./|~/|file:|\.orch/)", str(t.get("l") or "")):
        local_refs.append(str(t["l"]))
    main_refs = []
    for ref in local_refs:
        if not ref or released(ref):
            continue
        if t.get("cwd") and released(t["cwd"]):
            main_refs.append(ref)  # its worktree is given back, so it can only live in main .orch (checked below)
        elif not any(o.get("result") == ref for o in observed):
            owner = next((o.get("agent") for o in observed if o.get("cwd") == card_cwd), agents[0])
            observed.append({"agent": owner, "cwd": card_cwd or "", "result": ref})
    return observed, main_refs, gave_back, agents


def archive_overlap(rel, k):
    """True when a main-checkout path would take in the archive Done is writing: .orch/results/K<n> itself or above it,
    or its <sha>/, workers/ or .saving-* inside. A single result file next to them is fine."""
    rel, target = str(rel).strip("/"), f".orch/results/K{k}"
    if rel == target or target.startswith(rel + "/"):
        return True
    if not rel.startswith(target + "/"):
        return False
    first = rel[len(target) + 1:].split("/")[0]
    return first == "workers" or first.startswith(".sav") or bool(re.fullmatch(r"[0-9a-f]{64}", first))


def lost_claims(source):
    lost = source.get("lost", {})
    if not isinstance(lost, dict) or not all(isinstance(v, str) and v.strip() for v in lost.values()):
        raise ResultError("lost 要寫成 {回報的結果: 白話原因}")
    return {k: v.strip() for k, v in lost.items()}


def inventory(d, t, saved=None, plan=None):
    root = main_root(d)
    plan_path = root / f".orch/result-plans/K{t['k']}.json"
    plan_raw = encoded(plan) if plan is not None else regular(plan_path)
    plan = plan if plan is not None else json.loads(plan_raw)
    sources = plan.get("sources", [])
    gone = released_worktrees(t)
    observed, main_refs, gave_back, agents = observations(d, t, root, sources)
    listed = {s["agent"] for s in sources}
    past = {o.get("agent") for o in t.get("result_sources", []) if isinstance(o, dict)}
    if (not sources and not gave_back) or (set(agents) - gave_back) - listed or listed - set(agents) - gave_back - past:
        raise ResultError("結果清單必須列齊每個參與者（無檔案也要明記原因）")
    out = []
    file_map = {}
    main_files = {}

    def add_main(path, links=True):
        try:
            path.relative_to(root / ".orch")
        except ValueError as e:
            raise ResultError("回報的結果不在參與者 worktree 或主目錄 .orch") from e
        if path.is_dir() and not path.is_symlink():
            if root / ".orch/results" not in path.parents:
                raise ResultError(f"只接受 .orch/results 底下的卡號資料夾，不能整包保存：{path}")
            for child in sorted(path.iterdir()):
                add_main(child, links=False)  # a whole folder is kept; its Markdown may quote placeholder links
            return
        raw = regular(path)
        key = path.relative_to(root).as_posix()
        if key in main_files:
            return
        main_files[key] = sha(raw)
        file_map[f"main/{key}"] = path
        if links and path.suffix.lower() == ".md":
            for link in re.findall(r"!?\[[^\]]*\]\(([^\s)]+)(?:\s+[^)]*)?\)", raw.decode("utf-8")):
                link = unquote(link.split("#")[0])
                if not link or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                    continue
                add_main(reported_path(link, path.parent))

    for ref in main_refs:
        add_main(reported_path(ref, root))

    for i, source in enumerate(sources):
        wt = Path(source["worktree"])
        if str(wt) in gone:
            continue  # its results already live in the worker archive named in the manifest
        if not wt.is_absolute() or any(p.is_symlink() for p in [wt, *wt.parents]):
            raise ResultError(f"來源路徑不安全：{wt}")
        # Reuse verified archives during cleanup; new missing sources still need the checks below.
        previous = None
        missing = not wt.exists()
        if missing:
            if saved is not None:
                previous = next((s for s in saved["sources"] if s["agent"] == source["agent"] and s["worktree"] == str(wt)), None)
        elif not wt.is_dir():
            raise ResultError(f"來源 worktree 不存在／不安全：{wt}")
        refs = [o for o in observed if o.get("agent") == source["agent"] and
                (not o.get("cwd") or Path(o["cwd"]).resolve() == wt)]
        claims, lost = lost_claims(source), {}

        def gone_result(*keys):
            """A reported result that no longer exists, which the plan says plainly is lost (and why)."""
            for key in keys:
                if key in claims:
                    lost[key] = claims[key]
                    return True
            return False

        local_reported = []
        for obs in refs:
            ref = str(obs.get("result", ""))
            if not ref:
                continue
            if re.match(r"^https?://", ref):
                if missing and previous is None and not gone_result(ref):
                    raise ResultError("消失來源的已回報結果必須是主目錄 .orch 內的一般檔案（或在 lost 寫明原因）")
                continue
            ref_path = reported_path(ref, wt)
            if root / ".orch" in ref_path.parents:
                if not ref_path.exists() and gone_result(ref):
                    continue
                add_main(ref_path)
                continue
            try:
                rel = ref_path.relative_to(wt).as_posix()
            except ValueError as e:
                # Reported from a scratchpad: fine once the worktree holds an identical copy, which gets archived.
                copy = wt / ".orch/results" / ref_path.name
                if not same_copy(copy, ref_path):  # a file or a whole folder (screenshots, logs)
                    if not ref_path.exists() and gone_result(ref):
                        continue
                    raise ResultError("回報的結果不在參與者 worktree 或主目錄 .orch") from e
                local_reported.append((ref, copy.relative_to(wt).as_posix()))
                continue
            if not ref_path.exists() and gone_result(ref, rel):
                continue
            local_reported.append((ref, rel))
        if previous is not None:
            out.append(previous)
            continue
        if set(claims) - set(lost):
            raise ResultError(f"lost 只能列回報過、現在已不在的結果：{'、'.join(sorted(set(claims) - set(lost)))}")
        # A result plan cannot recursively include the archive it is creating.
        if wt == root and any(archive_overlap(p, t["k"]) for p in source.get("paths", [])):
            raise ResultError("主目錄來源請列具體結果，不能整包包含保存目錄")
        paths = list(source.get("paths", []))
        if (wt / ".orch/results").exists() and wt != root:
            paths.append(".orch/results")
        reason = source.get("no_local_results", "")
        if not isinstance(reason, str):
            raise ResultError("no_local_results 必須是白話原因，不接受布林值")
        reason = reason.strip()
        if bool(paths) == bool(reason):
            raise ResultError("每個來源必須有 paths 或明確 no_local_results 原因，不能兩者皆有／皆無")
        if missing and paths:
            raise ResultError("消失的來源不能列 paths，必須明記 no_local_results 原因")
        selected = {}

        def add(rel, wt=wt, selected=selected, index=i, links=True):
            rel = Path(rel)
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                raise ResultError(f"結果或附件跨來源：{rel}")
            path = wt / rel
            if any(p.is_symlink() for p in [path, *path.parents]):
                raise ResultError(f"不接受 symlink：{path}")
            if path.is_dir():
                for child in sorted(path.iterdir()):
                    add(child.relative_to(wt), links=False)
                return
            raw = regular(path)
            key = rel.as_posix()
            if key in selected:
                return
            selected[key] = sha(raw)
            file_map[f"{index}/{key}"] = path
            if links and path.suffix.lower() == ".md":
                # Local Markdown attachments must stay in this worktree and are included recursively.
                for link in re.findall(r"!?\[[^\]]*\]\(([^\s)]+)(?:\s+[^)]*)?\)", raw.decode("utf-8")):
                    link = unquote(link.split("#")[0])
                    if not link or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                        continue
                    target = Path(os.path.abspath(path.parent / link))
                    try:
                        add(target.relative_to(wt))
                    except ValueError as e:
                        raise ResultError(f"附件跨來源：{link}") from e

        for rel in paths:
            add(rel)
        if paths and not selected:
            raise ResultError("結果路徑沒有任何檔案，不得當成已保存")
        for original_ref, rel in local_reported:
            if rel not in selected and not any(k.startswith(rel.rstrip("/") + "/") for k in selected):
                raise ResultError(f"漏了已回報結果：{original_ref}")
        entry = {"agent": source["agent"], "worktree": str(wt), "files": selected, "no_local_results": reason}
        if missing:
            entry["worktree_missing"] = True
        if lost:
            entry["lost"] = lost
        out.append(entry)
    for obs in observed:
        if not any(s["agent"] == obs.get("agent") and
                   (not obs.get("cwd") or Path(s["worktree"]) == Path(obs["cwd"]).resolve()) for s in out):
            raise ResultError("清單漏了參與者的來源 worktree")
    manifest = {"version": 1, "card": f"K{t['k']}", "plan_sha256": sha(plan_raw), "sources": out}
    if main_files:
        manifest["main_files"] = main_files
    if gone:
        manifest["released"] = {p: t["worker_saved"][p] for p in sorted(gone)}
    return manifest, file_map


NO_RESULTS = "沒有回報本地結果（成果在 PR、連結或主目錄 .orch）"
GONE_WORKTREE = "worktree 已刪除，本地結果無法再保存"


def draft_plan(d, t, current=None, copies=None):
    """A result plan built from the card's result_sources that the Done check accepts: one source per agent and
    worktree (cwds moved to their git toplevel), the files they reported as paths (only single files in the main
    checkout), and no_local_results / lost with a reason where nothing is left. Reasons the current plan already gives
    for the same agent and worktree are kept. Returns (plan, notes): notes are what a plan alone cannot fix."""
    root = main_root(d)
    observed, _, gave_back, agents = observations(d, t, root, [])
    old = {(s.get("agent"), str(s.get("worktree"))): s for s in (current or {}).get("sources", [])}
    groups, notes = {}, []
    for o in observed:
        agent, cwd, ref = o.get("agent"), str(o.get("cwd") or ""), str(o.get("result") or "")
        if not cwd:
            cwd = next((w for a, w in groups if a == agent), str(root))
        g = groups.setdefault((agent, cwd), {"paths": [], "lost": {}})
        if not ref:
            continue
        wt = Path(cwd)
        missing = not wt.exists()
        if re.match(r"^https?://", ref):
            if missing:
                g["lost"][ref] = "worktree 已刪除；這是連結，內容在遠端"
            continue
        path = reported_path(ref, wt)
        if root / ".orch" in path.parents:
            if not path.exists():
                g["lost"][ref] = "主目錄 .orch 裡回報的這個檔已不在"
            continue  # an existing main .orch file is saved on its own
        try:
            rel = path.relative_to(wt).as_posix()
        except ValueError:
            copy = wt / ".orch/results" / path.name
            if same_copy(copy, path):
                continue  # a non-main worktree's .orch/results is listed below, so the copy is saved
            if not path.exists():
                g["lost"][ref] = "回報的檔案已不在"
            else:
                notes.append(f"{agent}：{ref} 不在 {wt} 裡，先複製一份到 {copy} 才能保存")
                if copies is not None and wt.is_dir():
                    copies.append((path, copy))
            continue
        if missing or not path.exists():
            g["lost"][rel] = GONE_WORKTREE if missing else "回報的檔案已不在"
        elif wt == root and archive_overlap(rel, t["k"]):
            notes.append(f"{agent}：{rel} 會包進正在寫的保存目錄，改列裡面的具體檔案")
        elif rel not in g["paths"]:
            g["paths"].append(rel)
    for agent in agents:
        if agent not in gave_back and not any(a == agent for a, _ in groups):
            groups[(agent, str(root))] = {"paths": [], "lost": {}}  # never reported a cwd or a result
    sources = []
    for (agent, cwd), g in groups.items():
        wt, source = Path(cwd), {"agent": agent, "worktree": cwd}
        missing = not wt.exists()
        paths = [] if missing else sorted(g["paths"])
        if not missing and wt != root and (wt / ".orch/results").is_dir() and any((wt / ".orch/results").rglob("*")):
            paths = sorted(set(paths) | {".orch/results"})  # Done takes this folder in anyway
        if paths:
            source["paths"] = paths
        else:
            reason = str(old.get((agent, cwd), {}).get("no_local_results") or "").strip()
            source["no_local_results"] = reason or (GONE_WORKTREE if missing else
                                                    "回報的結果已不在本地" if g["lost"] else NO_RESULTS)
        if g["lost"]:
            source["lost"] = dict(sorted(g["lost"].items()))
        sources.append(source)
    # Keep what the current plan adds on purpose and can still be saved: extra files, and sources of its own.
    def keepable(source, rel):
        wt = Path(str(source.get("worktree")))
        return (wt.is_dir() and not (wt == root and archive_overlap(rel, t["k"])) and isinstance(rel, str)
                and not Path(rel).is_absolute() and ".." not in Path(rel).parts and (wt / rel).exists())

    drafted = {(x["agent"], x["worktree"]): x for x in sources}
    for key, s in old.items():
        extra = [rel for rel in s.get("paths") or [] if keepable(s, rel)]
        if not extra:
            continue
        mine = drafted.get(key)
        if mine is None:
            if s.get("agent") in agents:
                drafted[key] = {"agent": s["agent"], "worktree": key[1], "paths": sorted(set(extra))}
                sources.append(drafted[key])
            continue
        mine["paths"] = sorted(set(mine.get("paths", [])) | set(extra))
        mine.pop("no_local_results", None)
    sources.sort(key=lambda x: (agents.index(x["agent"]) if x["agent"] in agents else len(agents), x["worktree"]))
    return {"sources": sources}, notes


def auto_backup(d, t):
    """Done's fallback when the result plan does not fit: copy results reported from outside a worktree (a scratchpad
    file or folder) into that worktree's .orch/results, write the drafted plan (the current one is kept as
    K<n>.json.bak-<time>) and save. Returns what it did, or '' when the draft still needs a person (notes). A failed
    save puts the old plan back and raises, so nothing is ever deleted on a backup that did not happen."""
    root = main_root(d)
    path = root / f".orch/result-plans/K{t['k']}.json"
    current = json.loads(regular(path)) if path.exists() else None
    copies = []
    plan, notes = draft_plan(d, t, current, copies=copies)
    done = []
    for src, dst in copies:
        if dst.exists() or dst.is_symlink():
            return ""  # something else already sits there: a person decides
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst)
        done.append(dst)
    if done:
        plan, notes = draft_plan(d, t, current)
    if notes:
        return ""
    inventory(d, t, plan=plan)  # raises when even the draft does not fit
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}") if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup:
        os.replace(path, backup)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        prepare_done(d, t)
    except Exception:
        path.unlink(missing_ok=True)
        if backup:
            os.replace(backup, path)
        raise
    how = "寫了草稿結果清單" + (f"（舊的留在 {backup.name}）" if backup else "")
    if done:
        how += f"，先把 {len(done)} 份 worktree 外的結果複製進 .orch/results"
    return how


def verify_archive(dest, manifest):
    if regular(dest / "manifest.json") != encoded(manifest):
        raise ResultError("保存 manifest 不符")
    expected = {"manifest.json"}
    for rel, digest in manifest.get("main_files", {}).items():
        path = Path(rel)
        if path.is_absolute() or ".." in path.parts or path.parts[:1] != (".orch",) or len(path.parts) < 2:
            raise ResultError("主目錄保存清單有界外路徑")
        key = f"main/{rel}"
        expected.add(key)
        if sha(regular(dest / key)) != digest:
            raise ResultError(f"保存後雜湊不符：{key}")
    for i, source in enumerate(manifest["sources"]):
        for rel, digest in source["files"].items():
            if Path(rel).is_absolute() or ".." in Path(rel).parts or not Path(rel).parts:
                raise ResultError("保存清單有界外路徑")
            key = f"{i}/{rel}"
            expected.add(key)
            if sha(regular(dest / key)) != digest:
                raise ResultError(f"保存後雜湊不符：{key}")
    actual = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if not p.is_dir() or p.is_symlink()}
    if actual != expected:
        raise ResultError("保存後檔案清單不符")


def prepare_done(d, t):
    root = main_root(d)
    manifest, files = inventory(d, t)
    parent = root / f".orch/results/K{t['k']}"
    if any(p.is_symlink() for p in [parent, *parent.parents]):
        raise ResultError("保存目的地不能是 symlink")
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / sha(encoded(manifest))
    with (parent / ".save.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not dest.exists():
            tmp = Path(tempfile.mkdtemp(prefix=".saving-", dir=parent))
            try:
                for key, path in files.items():
                    target = tmp / key
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(regular(path))
                (tmp / "manifest.json").write_bytes(encoded(manifest))
                verify_archive(tmp, manifest)
                # Catch new/removed/changed attachments or result files while the snapshot was copied.
                if inventory(d, t)[0] != manifest:
                    raise ResultError("複製期間結果仍在改，保留原卡與來源")
                os.rename(tmp, dest)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp)
        verify_archive(dest, manifest)
        if inventory(d, t)[0] != manifest:
            raise ResultError("保存期間結果有變更")
    t["saved_results"] = str(dest / "manifest.json")
    return t["saved_results"]


def verify_saved(d, t):
    path = Path(t.get("saved_results", ""))
    expected_parent = main_root(d) / f".orch/results/K{t['k']}"
    if path.parent.parent != expected_parent or path.name != "manifest.json":
        raise ResultError("結果尚未保存到主目錄")
    manifest = json.loads(regular(path))
    if manifest.get("card") != f"K{t['k']}" or path.parent.name != sha(encoded(manifest)):
        raise ResultError("manifest 身份／hash 不符")
    verify_archive(path.parent, manifest)
    return manifest


def worker_inventory(d, t, worktree):
    """What one finished worker leaves behind while its card stays open: all of .orch and every result it reported."""
    root = main_root(d)
    wt = Path(worktree).resolve()
    files = {}

    def add(path, key):
        if path.is_dir() and not path.is_symlink():
            for child in sorted(path.iterdir()):
                add(child, f"{key}/{child.name}")
        else:
            regular(path)
            files[key] = path

    for top, dirs, names in os.walk(wt / ".orch", followlinks=False):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not (Path(top) / x).is_symlink())
        for name in sorted(names):
            path = Path(top) / name
            if not path.is_symlink() and not SECRET_NAME.search(name):
                files[path.relative_to(wt).as_posix()] = path
    refs = [o.get("result") for o in t.get("result_sources", []) if under(o.get("cwd") or "", wt) or under(o.get("result") or "", wt)]
    if under(t.get("cwd") or "", wt):
        refs.append(t.get("res_path"))
    for ref in refs:
        if not ref or re.match(r"^https?://", str(ref)):
            continue
        path = reported_path(str(ref), wt)
        if root / ".orch" in path.parents:
            continue  # already in the main checkout, which is not being removed
        if not path.exists():
            raise ResultError(f"回報的結果找不到：{ref}")
        add(path, path.relative_to(wt).as_posix() if under(path, wt) else f"outside/{path.name}")
    manifest = {"version": 1, "card": f"K{t['k']}", "worktree": str(wt),
                "files": {key: sha(regular(path)) for key, path in sorted(files.items())}}
    return manifest, files


def verify_worker(dest, manifest):
    if regular(dest / "manifest.json") != encoded(manifest):
        raise ResultError("小弟結果的 manifest 不符")
    for key, digest in manifest["files"].items():
        if Path(key).is_absolute() or ".." in Path(key).parts:
            raise ResultError("小弟結果有界外路徑")
        if sha(regular(dest / key)) != digest:
            raise ResultError(f"保存後雜湊不符：{key}")
    actual = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if not p.is_dir() or p.is_symlink()}
    if actual != {"manifest.json", *manifest["files"]}:
        raise ResultError("保存後檔案清單不符")


def save_worker(d, t, worktree):
    """Copy a finished worker's results to <main>/.orch/results/K<n>/workers/<hash>/; any failure raises and nothing is cleaned."""
    parent = main_root(d) / f".orch/results/K{t['k']}/workers"
    if any(p.is_symlink() for p in [parent, *parent.parents]):
        raise ResultError("保存目的地不能是 symlink")
    manifest, files = worker_inventory(d, t, worktree)
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / sha(encoded(manifest))
    with (parent / ".save.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not dest.exists():
            tmp = Path(tempfile.mkdtemp(prefix=".saving-", dir=parent))
            try:
                for key, path in files.items():
                    target = tmp / key
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(regular(path))
                (tmp / "manifest.json").write_bytes(encoded(manifest))
                verify_worker(tmp, manifest)
                if worker_inventory(d, t, worktree)[0] != manifest:
                    raise ResultError("複製期間結果仍在改，保留來源")
                os.rename(tmp, dest)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp)
        verify_worker(dest, manifest)
    return str(dest / "manifest.json")


def worker_saved_ok(d, t, worktree):
    """True only for an intact archive of exactly what the worktree holds now."""
    saved = t.get("worker_saved")
    ref = saved.get(str(worktree)) if isinstance(saved, dict) else None
    if not ref:
        return False
    path = Path(ref)
    if path.parent.parent != main_root(d) / f".orch/results/K{t['k']}/workers" or path.name != "manifest.json":
        raise ResultError("小弟結果不在主目錄的保存位置")
    manifest = json.loads(regular(path))
    if path.parent.name != sha(encoded(manifest)):
        raise ResultError("小弟結果 manifest 的 hash 不符")
    verify_worker(path.parent, manifest)
    if worker_inventory(d, t, worktree)[0] != manifest:
        raise ResultError(f"K{t['k']} 結果保存後有變，請重新保存")
    return True


def cleanup_gate(d, worktree, stray=False):
    """A worktree a card names may go only once that card's results are saved. stray: one no card names (cleanup v2's
    stray, which archives everything itself) passes; one a card does name still needs that card's saved results."""
    wt = str(Path(worktree).resolve())
    root = main_root(d)
    cards = []
    for t in d["tasks"]:
        refs = {str(Path(t["cwd"]).resolve())} if t.get("cwd") else set()
        refs.update(str(Path(o["cwd"]).resolve()) for o in t.get("result_sources", []) if o.get("cwd"))
        refs.update(str(Path(r["cwd"]).resolve()) for r in (t.get("launch"), t.get("cleanup_on_done"))
                    if isinstance(r, dict) and isinstance(r.get("cwd"), str) and r["cwd"])
        # These untrusted paths only locate a card; full verification is mandatory below.
        # An unrelated corrupt card must not block all other safe cleanup objects.
        candidates = [root / f".orch/result-plans/K{t['k']}.json"]
        if t.get("saved_results"):
            candidates.append(Path(t["saved_results"]))
        for candidate in candidates:
            with suppress(OSError, ValueError, KeyError, TypeError):
                refs.update(s["worktree"] for s in json.loads(regular(candidate))["sources"])
        if not any(under(r, wt) for r in refs):
            continue
        if t["s"] != "done":
            if not worker_saved_ok(d, t, wt):
                raise ResultError(f"{wt} 還有未完成卡 K{t['k']}，結果也還沒保存")
            cards.append(t)
            continue
        if t.get("keep"):
            raise ResultError(f"K{t['k']} 是 bp move … done --keep 留下的，不收")
        saved = verify_saved(d, t)
        current, _ = inventory(d, t, saved=saved)
        if current != saved:
            raise ResultError(f"K{t['k']} 結果保存後有變，請重新保存")
        cards.append(t)
    if not cards and not stray:
        raise ResultError("沒有對應 Done 卡與保存清單，不清來源")


def _cwds(t):
    out = [t.get("cwd")] + [o.get("cwd") for o in t.get("result_sources", []) if isinstance(o, dict)]
    out += [r.get("cwd") for r in (t.get("launch"), t.get("cleanup_on_done")) if isinstance(r, dict)]
    return [str(Path(p).resolve()) for p in out if isinstance(p, str) and p]


def owned_cleanup_guard(d, card, worktree, branch, agents, workspaces):
    """Consent to close a window comes only from a launch.sh --cleanup-on-done receipt for this exact errand.

    Done alone is never enough: the receipt must match the worktree/branch/repo, the card must be the errand's only
    live use, its results saved and unchanged, and the window must still be the one launch created for it (one pane,
    one tab, the same idle agent). Anything else raises and the resource stays.
    """
    if not re.fullmatch(r"K[0-9]+", str(card)):
        raise ResultError("owned card 不明")
    t = next((t for t in d["tasks"] if t["k"] == int(card[1:])), None)
    if t is None or t["s"] != "done" or t.get("prs"):
        raise ResultError("必須是無 PR 的 Done errand 卡")
    if t.get("keep"):
        raise ResultError("卡片標了 --keep，不收")
    r = t.get("cleanup_on_done") or {}
    if not isinstance(r, dict):
        raise ResultError("cleanup-on-done 必須是完整 launch receipt，不是布林值")
    if (r.get("version") != 1 or r.get("created") is not True or r.get("explicit") is not True
            or r.get("role") != "errand" or not str(r.get("agent", "")).startswith("errand")):
        raise ResultError("只有新建且明示 cleanup-on-done 的 errand 可自動關窗，不追溯舊視窗")
    if not isinstance(worktree, str) or not worktree:
        raise ResultError("缺 worktree 路徑")
    wt = str(Path(worktree).resolve())
    if r.get("cwd") != wt or r.get("branch") != branch or r.get("repo_dir") != str(main_root(d)):
        raise ResultError("launch receipt 的路徑／分支／repo 不符")
    if not all(isinstance(r.get(k), str) and r[k] for k in ("workspace", "pane", "agent")):
        raise ResultError("缺專屬 workspace/pane/agent receipt")
    names = [a.strip() for a in str(t.get("a", "")).split(",") if a.strip()]
    if names != [r["agent"]] or r["pane"] == d.get("cfg", {}).get("orch_pane"):
        raise ResultError("不是此卡專屬的單一 errand／不能動 orch pane")
    for other in d["tasks"]:
        if other is t or other.get("s") == "done":
            continue
        records = [x for x in (other.get("launch"), other.get("cleanup_on_done")) if isinstance(x, dict)]
        if (r["agent"] in [a.strip() for a in str(other.get("a", "")).split(",")] or wt in _cwds(other)
                or any(x.get("pane") == r["pane"] or x.get("workspace") == r["workspace"] for x in records)):
            raise ResultError(f"仍有活動卡 K{other['k']} 共用 agent／路徑／workspace")
    saved = verify_saved(d, t)
    if inventory(d, t, saved=saved)[0] != saved:
        raise ResultError("結果保存後改動，不可自動收")

    def checkout(w):
        path = (w.get("worktree") or {}).get("checkout_path")
        return str(Path(path).resolve()) if isinstance(path, str) and path else ""

    if any(checkout(w) == wt and w.get("workspace_id") != r["workspace"] for w in workspaces):
        raise ResultError("另有 workspace 開著這個 worktree，不是 launch 建的那個")
    ws = next((w for w in workspaces if w.get("workspace_id") == r["workspace"]), None)
    members = [a for a in agents if a.get("workspace_id") == r["workspace"] or a.get("pane_id") == r["pane"]
               or a.get("cwd") == wt or str(a.get("cwd") or "").startswith(wt + "/")]
    if ws is None:
        if members:
            raise ResultError("workspace 不在但 agent 還在，狀態不明")
        return  # already closed: safe to finish a previously interrupted worktree/branch removal
    if checkout(ws) != wt or ws.get("pane_count") != 1 or ws.get("tab_count") != 1 or len(members) != 1:
        raise ResultError("workspace 非本卡專屬／拓樸未知或新增了其他 pane")
    a = members[0]
    current = a.get("foreground_cwd") or a.get("cwd") or ""
    if (a.get("name") != r["agent"] or a.get("pane_id") != r["pane"] or a.get("workspace_id") != r["workspace"]
            or a.get("agent_status") not in ("idle", "done")
            or not (current == wt or current.startswith(wt + "/"))):
        raise ResultError("agent 非原 owner 或尚未 idle；保留待下輪")


def cleanup_board(explicit=None):
    path = explicit or os.environ.get("ORCH_BOARD")
    if not path:
        state = Path(os.environ.get("ORCH_STATE_DIR", str(Path.home() / ".cache/orchestrator")))
        path = (state / "board-path").read_text().splitlines()[0]
    return json.loads(Path(path).read_text())
