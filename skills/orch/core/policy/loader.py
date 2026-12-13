"""Read the rule layers and merge them, default -> team -> personal. Nothing here writes anything.

A layer is one TOML file. Which layer it is comes from where the file sits, never from the entries in it.

  [[rule]]           id, section (me agents repo review rules board), lock (floor | required | none),
                     relax (floor only: never | standing-auth), enforced (names from ENFORCED_TESTS), text.
                     Optional: board = "R163", cat = "授權", part = 1 place this entry inside an old board rule, so
                     the board's `bp rule ls` line is the entry texts of that number joined in part order. An entry
                     that fills several places in one line gives text and part as lists of the same length.
                     board_text: what the live board still says for this entry when the rule itself has since
                     changed (single-text entries only); only the board line uses it.
  [[override]]       id plus text = "…" or delete = true. Team and personal layers only.
  [[standing_auth]]  id, relaxes (a floor id), scope, text (and board, cat, part). Team layer only.

Merging (spec §3.2): an override of a `none` entry applies; a personal override of `required` is ignored with a
message; any override or delete of a `floor` is ignored and fails --check; a team standing_auth on a floor applies
with a ⚠ line unless that floor says relax = never; a duplicate id or an override of an unknown id fails --check.
"""
import hashlib
import re
import tomllib
from pathlib import Path

LAYERS = ("default", "team", "personal")
LABEL = {"default": "預設", "team": "團隊", "personal": "個人"}
SECTIONS = ("me", "agents", "repo", "review", "rules", "board")
LOCKS = ("floor", "required", "none")
RELAX = ("never", "standing-auth")
STANDING_CAP = 15

# Each name an entry may list under `enforced`, and the test file that proves that check still blocks. --check fails
# when one of these files is gone. All of them ship with the kit, so the check holds without any settings pack.
ENFORCED_TESTS = {
    "pane-guard": "tests/test_guard_corpus.py",
    "bp:merge-check": "skills/orch/tests/test_guard_worker_limits.py",
    "pr-gate": "skills/orch/tests/test_pr_gate.py",
    "rev-gate": "skills/orch/tests/test_stop_hook_and_delivery_gate.py",
    "text-safety": "skills/orch/tests/test_text_safety.py",
    "review-rounds": "skills/orch/tests/test_rules_reach_orch.py",
    "stop-guard": "skills/orch/tests/test_stop_guard.py",
    "bp:rule-add": "skills/orch/tests/test_rules_reach_orch.py",
    "rules-resolve": "tests/test_rules_resolve.py",
}

PLACE_KEYS = {"board", "cat", "part", "board_text"}
KEYS = {
    "rule": {"id", "section", "lock", "relax", "enforced", "text"} | PLACE_KEYS,
    "standing_auth": {"id", "relaxes", "scope", "section", "enforced", "text"} | PLACE_KEYS,
    "override": {"id", "text", "delete"},
}
WHERE = {"rule": {"default", "team", "personal"}, "standing_auth": {"team"}, "override": {"team", "personal"}}


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def text_of(entry):
    return "".join(entry["fragments"])


def name(entry):
    return f"〔{LABEL[entry['layer']]}〕{entry['id']}"


def empty_layer(layer, source, missing=True):
    return {"layer": layer, "source": str(source), "missing": missing, "rule": [], "override": [],
            "standing_auth": [], "problems": []}


def load_layer(path, layer):
    """Read one layer file. A file that is not there is an empty layer, not a problem."""
    path = Path(path)
    if not path.is_file():
        return empty_layer(layer, path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        out = empty_layer(layer, path, missing=False)
        out["problems"].append(f"{path} 讀不了：{e}")
        return out
    return parse_layer(data, layer, path)


def parse_layer(data, layer, source):
    out = empty_layer(layer, source, missing=False)
    problems = out["problems"]
    for key, rows in data.items():
        if key not in KEYS:
            problems.append(f"{source}：不認得的表 {key}")
            continue
        if not isinstance(rows, list):
            problems.append(f"{source}：{key} 要寫成 [[{key}]]")
            continue
        if layer not in WHERE[key]:
            problems.append(f"{source}：[[{key}]] 不能寫在{LABEL[layer]}層，已忽略")
            continue
        for i, raw in enumerate(rows, 1):
            entry = parse_entry(raw, key, layer, f"{source} 第 {i} 個 [[{key}]]", problems)
            if entry is not None:
                out[key].append(entry)
    return out


def _texts(raw, where, problems):
    text = raw.get("text")
    if isinstance(text, str) and text:
        return [text]
    if isinstance(text, list) and text and all(isinstance(t, str) for t in text) and "".join(text):
        return list(text)
    problems.append(f"{where}：text 要是一段字，或幾段字的清單")
    return None


def parse_entry(raw, kind, layer, where, problems):
    if not isinstance(raw, dict):
        problems.append(f"{where}：不是一張表")
        return None
    eid = raw.get("id")
    if not isinstance(eid, str) or not eid.strip():
        problems.append(f"{where}：沒有 id")
        return None
    where = f"{where}（{eid}）"
    if "layer" in raw:
        problems.append(f"{where}：layer 由檔案位置決定，不能自己寫")
    unknown = sorted(set(raw) - KEYS[kind] - {"layer"})
    if unknown:
        problems.append(f"{where}：不認得的欄位 {', '.join(unknown)}")
    if kind == "override":
        delete = raw.get("delete", False)
        if delete is not False and delete is not True:
            problems.append(f"{where}：delete 只能是 true 或 false")
            return None
        if delete:
            return {"id": eid, "layer": layer, "delete": True, "text": None}
        texts = _texts(raw, where, problems)
        return None if texts is None else {"id": eid, "layer": layer, "delete": False, "text": "".join(texts)}

    fragments = _texts(raw, where, problems)
    if fragments is None:
        return None
    entry = {"id": eid, "layer": layer, "shown": layer, "kind": kind, "fragments": fragments,
             "section": raw.get("section", "rules"), "lock": "none", "relax": None, "enforced": [],
             "board": None, "cat": None, "part": None, "board_text": None, "relaxes": None, "scope": None}
    if entry["section"] not in SECTIONS:
        problems.append(f"{where}：section 要是 {' '.join(SECTIONS)} 其中一個")
    enforced = raw.get("enforced", [])
    if not isinstance(enforced, list) or not all(isinstance(n, str) for n in enforced):
        problems.append(f"{where}：enforced 要是名字的清單")
        enforced = []
    for n in enforced:
        if n not in ENFORCED_TESTS:
            problems.append(f"{where}：enforced 的 {n} 沒有對到測試檔（loader.py ENFORCED_TESTS）")
    entry["enforced"] = list(enforced)
    if kind == "rule":
        lock = raw.get("lock", "none")
        if lock not in LOCKS:
            problems.append(f"{where}：lock 要是 floor、required 或 none")
            lock = "none"
        if lock == "floor" and layer != "default":
            problems.append(f"{where}：底線只能寫在預設層，當成一般條目")
            lock = "none"
        if lock == "required" and layer == "personal":
            problems.append(f"{where}：個人層沒有必守，當成一般條目")
            lock = "none"
        entry["lock"] = lock
        relax = raw.get("relax")
        if lock == "floor":
            if relax not in RELAX:
                problems.append(f"{where}：底線要寫 relax = \"never\" 或 \"standing-auth\"，當成 never")
                relax = "never"
            entry["relax"] = relax
        elif relax is not None:
            problems.append(f"{where}：只有底線有 relax")
    else:
        for key in ("relaxes", "scope"):
            if not isinstance(raw.get(key), str) or not raw[key].strip():
                problems.append(f"{where}：[[standing_auth]] 要寫 {key}")
                return None
            entry[key] = raw[key]
    _place(raw, entry, where, problems)
    return entry


def _place(raw, entry, where, problems):
    """Where this entry sits inside an old board rule (board, cat, part, board_text)."""
    board, part = raw.get("board"), raw.get("part")
    if board is None:
        for key in ("cat", "part", "board_text"):
            if key in raw:
                problems.append(f"{where}：有 {key} 卻沒有 board")
        return
    if not isinstance(board, str) or not re.fullmatch(r"R\d+", board):
        problems.append(f"{where}：board 要寫成 R 加數字，例如 \"R163\"")
        return
    n = len(entry["fragments"])
    if part is None:
        part = list(range(1, n + 1))
    elif isinstance(part, int) and not isinstance(part, bool):
        part = [part]
    if not (isinstance(part, list) and len(part) == n
            and all(isinstance(p, int) and not isinstance(p, bool) and p > 0 for p in part)):
        problems.append(f"{where}：part 的個數要跟 text 的段數一樣，而且都是正整數")
        return
    cat = raw.get("cat")
    if cat is not None and (not isinstance(cat, str) or not cat):
        problems.append(f"{where}：cat 要是一段字")
        cat = None
    board_text = raw.get("board_text")
    if board_text is not None and (not isinstance(board_text, str) or n != 1):
        problems.append(f"{where}：board_text 只給只有一段 text 的條目用")
        board_text = None
    entry.update(board=board, part=part, cat=cat, board_text=board_text)


def merge(layers):
    """Merge parsed layers in order. Returns the merged entries plus every note and problem along the way."""
    result = {"rules": [], "notes": [], "problems": [], "rejected": 0, "deleted": 0, "overridden": 0,
              "added": {layer: 0 for layer in LAYERS}, "layers": layers}
    merged = {}  # id -> entry, in insertion order
    notes, problems = result["notes"], result["problems"]
    for layer in layers:
        lname = layer["layer"]
        problems.extend(layer["problems"])
        below = set(merged)
        for entry in layer["rule"]:
            if entry["id"] in merged:
                problems.append(f"id 重複：{name(entry)}，{name(merged[entry['id']])} 已經有了")
                continue
            merged[entry["id"]] = dict(entry)
            result["added"][lname] += 1
        for auth in layer["standing_auth"]:
            if auth["id"] in merged:
                problems.append(f"id 重複：{name(auth)}，{name(merged[auth['id']])} 已經有了")
                continue
            target = merged.get(auth["relaxes"]) if auth["relaxes"] in below else None
            if target is None:
                problems.append(f"找不到要放寬的 id：{name(auth)} 放寬 {auth['relaxes']}")
            elif target["lock"] != "floor":
                problems.append(f"常設授權只放寬底線：{name(auth)} 放寬的 {name(target)} 不是底線")
            elif target["relax"] == "never":
                result["rejected"] += 1
                notes.append(f"⚠ 這條底線連常設授權也不能放寬，已拒絕：{name(auth)} 想放寬 {name(target)}")
                problems.append(f"拒絕的常設授權：{name(auth)} 想放寬 {name(target)}（relax = never）")
            else:
                merged[auth["id"]] = dict(auth)
                result["added"][lname] += 1
                notes.append(f"⚠ 放寬了安全底線：{name(target)}，範圍 {auth['scope']}（{name(auth)}）")
        for over in layer["override"]:
            target = merged.get(over["id"]) if over["id"] in below else None
            what = "刪除" if over["delete"] else "覆寫"
            if target is None:
                problems.append(f"找不到被{what}的 id：〔{LABEL[lname]}〕{what} {over['id']}")
            elif target["lock"] == "floor":
                result["rejected"] += 1
                notes.append(f"⚠ 想改底線，已忽略：〔{LABEL[lname]}〕{what} {name(target)}")
                problems.append(f"想改底線：〔{LABEL[lname]}〕{what} {name(target)}")
            elif target["lock"] == "required" and lname == "personal":
                result["rejected"] += 1
                notes.append(f"團隊必守，你的設定不會生效：〔個人〕{what} {name(target)}")
            elif target["kind"] == "standing_auth" and lname == "personal" and not over["delete"]:
                # A personal layer may narrow a standing authorisation (drop it), never rewrite it wider.
                result["rejected"] += 1
                notes.append(f"常設授權個人只能拿掉、不能改寫，你的設定不會生效：〔個人〕覆寫 {name(target)}")
            elif over["delete"]:
                del merged[over["id"]]
                result["deleted"] += 1
                notes.append(f"刪掉了〔{LABEL[target['shown']]}〕：{target['id']} {text_of(target)}")
            else:
                notes.append(f"蓋過了〔{LABEL[target['shown']]}〕：{target['id']} {text_of(target)}")
                n = len(target["fragments"])
                target.update(fragments=[over["text"]] + [""] * (n - 1), shown=lname, board_text=None)
                result["overridden"] += 1
    result["rules"] = list(merged.values())
    return result


def check_floor(result, prints):
    """Every floor in the golden file is still there, still a floor from the default layer, with the same text."""
    problems = result["problems"]
    floors = {e["id"]: e for e in result["rules"] if e["lock"] == "floor"}
    bad = 0
    for fid, digest in prints.items():
        entry = floors.get(fid)
        if entry is None or entry["layer"] != "default":
            problems.append(f"底線少了：{fid}")
            bad += 1
        elif text_hash(text_of(entry)) != digest:
            problems.append(f"底線文字和指紋不一致：{fid}（改了底線就要一起改 floor.json，審查才看得到）")
            bad += 1
    for fid in floors:
        if fid not in prints:
            problems.append(f"底線沒有指紋：{fid}（加進 floor.json）")
            bad += 1
    result["floor_problems"] = bad


def check_enforced(result, kit):
    if not (Path(kit) / "tests").is_dir():
        # An installed copy carries no tests; the source checkout and CI are where this is checked.
        result["notes"].append("這份是安裝出來的副本，沒有測試檔可查，enforced 對到的測試檔沒有檢查")
        return
    for entry in result["rules"]:
        for n in entry["enforced"]:
            path = ENFORCED_TESTS.get(n)
            if path and not (Path(kit) / path).is_file():
                result["problems"].append(f"{name(entry)} 的 enforced {n} 對到的測試檔不在：{path}")


def check_places(result):
    """Two entries in the same place of one board line, or one line with two categories."""
    seen, cats = {}, {}
    for entry in result["rules"]:
        if not entry["board"]:
            continue
        for p in entry["part"]:
            key = (entry["board"], p)
            if key in seen:
                result["problems"].append(f"{entry['board']} 第 {p} 段重複：{name(seen[key])}、{name(entry)}")
            seen[key] = entry
        if entry["cat"]:
            cats.setdefault(entry["board"], set()).add(entry["cat"])
    for board, found in cats.items():
        if len(found) > 1:
            result["problems"].append(f"{board} 的 cat 不一致：{'、'.join(sorted(found))}")
    for entry in result["rules"]:
        if entry["board_text"] is not None:
            result["notes"].append(f"看板上的字跟規則不同：{name(entry)}（{entry['board']}）；--board-rules 印看板上的字，"
                                   "等 bp rule ls 改讀合併結果、看板更新後拿掉 board_text")


def standing_count(result):
    return sum(1 for e in result["rules"]
               if e["layer"] in ("team", "personal") and (e["kind"] == "standing_auth" or e["lock"] == "none"))


def resolve(layers, prints, kit):
    result = merge(layers)
    check_floor(result, prints)
    check_enforced(result, kit)
    check_places(result)
    added, final = result["added"], len(result["rules"])
    if sum(added.values()) - result["deleted"] != final:
        result["problems"].append(f"對帳算不起來：新增 {sum(added.values())} − 刪除 {result['deleted']} ≠ 最終 {final}")
    standing = standing_count(result)
    if standing > STANDING_CAP:
        result["notes"].append(f"⚠ 常駐規則 {standing} 條，超過上限 {STANDING_CAP}：先改舊條，或改成工具、hook 擋")
    return result


def label(entry):
    tag = LABEL[entry["shown"]]
    if entry["kind"] == "standing_auth":
        return f"〔{tag}·⚠放寬底線〕"
    if entry["lock"] == "floor":
        return f"〔{tag}·底線〕"
    if entry["lock"] == "required":
        return f"〔{tag}·必守〕"
    return f"〔{tag}〕"


def report(result):
    """The merged rules, then notes and problems, then the reconciliation lines."""
    lines = []
    for entry in result["rules"]:
        extra = f"（範圍：{entry['scope']}）" if entry["kind"] == "standing_auth" else ""
        lines.append(f"{label(entry)}{entry['id']}  {text_of(entry)}{extra}")
    lines += result["notes"]
    lines += [f"✗ {p}" for p in result["problems"]]
    rules, added = result["rules"], result["added"]
    floors = sum(1 for e in rules if e["lock"] == "floor")
    required = sum(1 for e in rules if e["lock"] == "required")
    standing = standing_count(result)
    lines.append(f"對帳：預設 {added['default']}（底線 {floors}）＋團隊新增 {added['team']} ＋個人新增 {added['personal']}"
                 f" − 刪除 {result['deleted']} ＝ 最終 {len(rules)} 條；覆寫文字 {result['overridden']} 條")
    floor_state = (f"底線 {floors} 條全在、文字與指紋一致" if not result.get("floor_problems")
                   else f"底線有 {result['floor_problems']} 個問題（見上面 ✗）")
    over = "，⚠ 超過上限" if standing > STANDING_CAP else ""
    lines.append(f"{floor_state}；必守 {required} 條；被拒的覆寫 {result['rejected']} 條；"
                 f"常駐（團隊＋個人、非底線）{standing} 條，上限 {STANDING_CAP}{over}")
    return lines


def board_lines(result):
    """The merged rules in the live board's `bp rule ls` format: one line per old rule number, parts in order."""
    slots, cats, problems = {}, {}, []
    for entry in result["rules"]:
        if not entry["board"]:
            continue
        texts = [entry["board_text"]] if entry["board_text"] is not None else entry["fragments"]
        for p, text in zip(entry["part"], texts):
            slots.setdefault(entry["board"], {})[p] = text
        if entry["cat"]:
            cats.setdefault(entry["board"], set()).add(entry["cat"])
    lines = []
    for board in sorted(slots, key=lambda b: int(b[1:])):
        parts = sorted(slots[board])
        if parts != list(range(1, len(parts) + 1)):
            problems.append(f"{board} 缺段：只有第 {'、'.join(map(str, parts))} 段")
        found = sorted(cats.get(board, ()))
        if len(found) != 1:
            problems.append(f"{board} 沒有唯一的 cat：{'、'.join(found) or '沒寫'}")
        cat = found[0] if found else "?"
        lines.append(f"{board} [{cat}] " + "".join(slots[board][p] for p in parts))
    return lines, problems
