#!/usr/bin/env python3
"""PreToolUse hook for 小弟 sessions (wired by settings-for.sh): a 小弟 must not type into or close panes that are not
its own, stop herdr, write the board's decision records, or merge. herdr cannot tell who sent a request (every pane runs
as the same Unix user), so text a 小弟 types into orch's pane looks exactly like the user typing there, and keys sent to
another pane can approve its dialog.

Blocked Bash commands (exit 2, the reason goes to Claude):
  herdr agent prompt|send-keys <target>    herdr pane send-text|send-keys|run|close <pane>
      when <target> is not this pane ($HERDR_PANE_ID, --current) or this agent's own name ($ORCH_AGENT)
  herdr tab close <tab> unless it is $HERDR_TAB_ID;  herdr workspace close;  herdr server stop;  herdr session stop|delete
  a raw socket request (herdr.sock / HERDR_SOCKET_PATH in the command) naming one of those methods
  bp or board.py lgtm|decide|rule (rule ls is fine), however the environment is rewritten on that line
  bp add|move|set with size/e/est/ws/spec/by_agent (key=value or --flag), or a field that is a bare $ expansion: they
      decide whether a card is large and needs an approved spec (board.py refuses them outside orch's pane too);
  bp use, and bp config with a value: they move the board or rewrite cfg.orch_pane, which is how orch is told apart
  gh pr merge;  gh api on a merge endpoint or merge mutation;  gh api graphql whose query comes from a file or stdin
  gh api with any $ expansion, unless it is a plain GET whose one path argument is exactly "$NAME" or "${NAME}" and
      that is the only expansion (unquoted variables, bash/zsh arrays even in quotes, ${x/…}, $(...), backticks and
      arguments fed by xargs/parallel/find -exec can all become several arguments, such as -X PUT)
  Merge paths are matched after URL-decoding, lowercasing, joining repeated slashes and resolving ./..
  gh api or gh's subcommand words with an unquoted { } ? * [ (brace expansion and globs rewrite them after this look);
  gh api with a Method-Override header; an endpoint that starts with graphql (after a leading /) counts as graphql
  gh alias set|import (an alias would hide what a later gh <alias> runs)
  a whole-repo test or build (pnpm test, pnpm test:slow, pnpm build, turbo run test|build) at the repo root without
      with-test-lock.sh in front: many workers share this Mac, the lock lets two run at a time. A filtered run
      (--filter/-F/-C/--dir), one after a cd into a package, or one from a directory that is not a repo root passes.
  gh pr create|new, or gh api POST to repos/<o>/<r>/pulls, while the worker's card already has an open PR: one card,
      one PR. The refusal names that PR and its branch. A card orch marked split=<reason> may open more. Reads the
      board (ORCH_BOARD or the bp use pointer); a board it cannot read lets the command through.
A target it cannot resolve (an unexpanded $(...) or unknown variable) is refused too. It also sees through a simple
H=herdr; $H ... on the same line. Best effort only, this is not a security boundary: a script file, a program that talks
to the socket or to GitHub itself, or a direct edit of the board's files is not visible here. Branch protection is what
actually stops a merge. launch.sh's own herdr calls run inside launch.sh and are not affected. Fails open on a payload it
cannot read; inert unless HERDR_PANE_ID or ORCH_AGENT is set (the herdr checks need HERDR_PANE_ID, the bp and gh checks
need ORCH_AGENT: those decisions are orch's and the user's, so they stay open to orch).
"""
import json
import os
import re
import shlex
import sys

TARGETED = {
    ("agent", "prompt"), ("agent", "send-keys"),
    ("pane", "send-text"), ("pane", "send-keys"), ("pane", "run"), ("pane", "close"),
}
ALWAYS = {("workspace", "close"), ("server", "stop"), ("session", "stop"), ("session", "delete")}
GLOBAL_OPTS = {"--session", "--machine", "--remote", "--remote-keybindings"}
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "|&", ";;", "`"}
RAW_METHODS = re.compile(
    r"agent\.(prompt|send_keys)|pane\.(send_text|send_keys|send_input|close)|tab\.close|workspace\.close|server\.stop"
)
RAW_SOCKET = re.compile(r"herdr\.sock|HERDR_SOCKET_PATH")
LOOSE = re.compile(
    r"\bherdr\b[^;&|\n]*\b(agent\s+(prompt|send-keys)|pane\s+(send-text|send-keys|run|close)|tab\s+close|"
    r"workspace\s+close|server\s+stop|session\s+(stop|delete))\b|"
    r"\bgh\b[^;&|\n]*\bpr\s+merge\b|\b(bp|board\.py)\b[^;&|\n]*\b(lgtm|decide|rule)\b"
)
WATCHED = re.compile(r"herdr|\bgh\b|\bbp\b|board\.py", re.I)
MERGE_API = re.compile(r"pulls/[^/\s]+/merge\b|/merges\b|mergePullRequest|enablePullRequestAutoMerge|mergeBranch", re.I)
LOOKUP = re.compile(r"\b([A-Za-z_]\w*)=(?:\$\(|`)\s*(?:which|command\s+-v|type\s+-p)\s+([^\s)`]+)\s*(?:\)|`)")
# gh api flags that take a value (pflag: -XPUT / --method=PUT also work).
API_VALUE_SHORT = set("XHqtp")
API_VALUE_LONG = {"method", "header", "jq", "template", "preview", "hostname", "cache"}
API_FIELDS = {"field", "raw-field", "input"}
# A refusal tagged [key] gets this way out appended (four sessions in one research round each had to find it alone).
# bp add/move/set fields that decide whether a card is large and needs an approved spec (size=, --est 1h, --ws=a,b).
SPEC_FIELD = re.compile(r"(?:--)?(?:size|e|est|ws|spec|by_agent)(?:=|$)")
SPLIT_FIELD = re.compile(r"(?:--)?split(?:=|$)")
FIX = {
    "spec": ("size、e、est、ws、spec、by_agent 決定卡是不是大卡、要不要先核准 spec，split 允許一張卡開第二張 PR，"
             "看板位置和設定決定誰算 orch，"
             "都只有 orch 能改；覺得卡的大小、估時或設定不對，就用 report.sh question 告訴 orch，由 orch 改"),
    "api": ("改成這樣就會過：唯讀查詢拿掉 -X／--method（或寫 -X GET）和 -f／-F／--field／--input，gh api 預設就是 GET，"
            "路徑先整個放進變數再用 \"$U\" 當唯一的路徑參數就放行（U=\"repos/o/r/pulls/$N/files\"; gh api \"$U\"）；"
            "真的要寫入，就先把變數展開成字面路徑再寫（例：gh api -X PATCH repos/o/r/issues/12 -f title=x）"),
    "quote": ("改成這樣就會過：先把整個路徑放進變數，再用 \"$U\" 當唯一的路徑參數（U=\"repos/o/r/pulls/$N/files\"; gh api \"$U\"）；"
              "其他含 $ 的寫法（沒加引號、陣列、${x/…}、放在旗標值或路徑中間）都可能變成好幾個參數、藏著 -X PUT，一律擋"),
    "subst": ("改成這樣就會過：先存進變數，整個路徑放進一個變數再用（N=$(…); U=\"repos/o/r/pulls/$N/files\"; gh api \"$U\"）；"
              "多筆就用 for 迴圈（for n in 1 2; do U=\"repos/o/r/pulls/$n\"; gh api \"$U\"; done），不要用 xargs；"
              "guard 看不到 $(…) 和 xargs 送進來的東西"),
    "gql": "改成這樣就會過：查詢直接寫在 -f query='…' 裡（唯讀 query 會放行），不要用 --input 或 -F query=@檔案",
    "sub": "改成這樣就會過：子指令寫成字面（gh pr view $N 可以，gh pr $X 不行）",
    "glob": ("改成這樣就會過：路徑和 jq 都用引號包起來（gh api 'repos/o/r/issues?state=open' --jq '.[0]'）；"
             "沒加引號的 { } ? * [ 會被 shell 展開成別的字"),
}
# mark_quotes(): an expansion the shell will word-split, and a "$" that is only a character.
SPLIT, LITERAL, GLOB = "\x01", "\x02", "\x03"
GLOB_CHARS = "{}?*["  # unquoted, bash/zsh rewrite them (brace expansion, filename globs)
FED = {"xargs", "parallel"}
# The one expansion gh api may hold: a quoted "$NAME" / "${NAME}" that is the whole argument (always one word in bash
# and zsh). mark_quotes() left a quoted $ as is, so an unquoted one never matches.
WHOLE_VAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")
FED_FLAGS = {"-exec", "-execdir", "-ok", "-okdir"}
HOW = ("要問 orch 或 user 就用 report.sh question（或 blocked）回報，orch 會轉達；要開幫手用 launch.sh。"
       "只能對自己的 pane（$HERDR_PANE_ID 或 --current）打字")


def tokens(cmd):
    cmd = cmd.replace("\\\n", " ").replace("\n", " ; ").replace("$(", " ( ").replace("`", " ` ")
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()`")
    lex.whitespace_split = True
    # shlex would end the line at a # inside a word (gh api /graphql# --input q); bash keeps it. Reading a real
    # comment as words only makes the guard see more.
    lex.commenters = ""
    return list(lex)


def message(why):
    """The whole refusal: the merge and record checks have a different reason and a different way out."""
    key = re.search(r" \[([\w-]+)\]$", why)
    if key and key.group(1) in ("one-pr", "lock"):
        return f"pane-guard 擋下：{why[:key.start()]}"
    if key and key.group(1) == "spec":
        return f"pane-guard 擋下：{why[:key.start()]}。{FIX['spec']}"
    if key and key.group(1) in FIX:
        return (f"pane-guard 擋下：{why[:key.start()]}。{FIX[key.group(1)]}。"
                "merge 只有 user 能給，做好了就用 report.sh done 回報")
    if why.startswith(("bp ", "gh ")):
        return (f"pane-guard 擋下：{why}。merge 和 lgtm、決定、規則只有 user 能給，小弟不能代記也不能代做。"
                "做好了就用 report.sh done 或 question 回報，由 orch 問 user")
    return f"pane-guard 擋下：{why}。herdr 分不出是誰送的，打進 orch 的 pane 會像 user 本人在打字。{HOW}"


def expand_assigned(cmd):
    """H=herdr; $H pane ...: put a variable that holds a watched command back where it is used."""
    pairs = LOOKUP.findall(cmd)
    try:
        pairs += [m.groups() for m in (re.fullmatch(r"([A-Za-z_]\w*)=(.+)", t, re.S) for t in tokens(cmd)) if m]
    except ValueError:
        pass
    for name, value in pairs:
        if WATCHED.search(value):
            cmd = re.sub(r"\$\{?" + name + r"\}?(?!\w)", lambda _, v=value: v, cmd)
    return cmd


def check_bp(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-b", "--out") else 1
    sub = args[i] if i < len(args) else ""
    if sub in ("lgtm", "decide") or (sub == "rule" and args[i + 1:i + 2] != ["ls"]):
        return f"bp {sub} 是 user 的放行、決定或規則紀錄"
    if sub == "use" or (sub == "config" and args[i + 1:]):
        return f"bp {sub} 改看板位置或設定（含 orch_pane，也就是誰算 orch），這是 orch 的 [spec]"
    if sub in ("add", "move", "set"):
        for a in args[i + 1:]:
            if SPLIT_FIELD.match(a):
                return f"bp {sub} 設 split（同一張卡開第二張 PR 的許可），這是 orch 設的 [spec]"
            if SPEC_FIELD.match(a):
                return f"bp {sub} 改了大卡判定或 spec（{a.split('=', 1)[0].lstrip('-')}），這是 orch 設的 [spec]"
            if a.startswith("$"):
                return f"bp {sub} 的欄位 {a} 看不出來是什麼（可能是 size/est/ws/spec） [spec]"
    return f"bp 的子指令 {sub} 看不出來是什麼" if "$" in sub else None


def next_word(args, i):
    """Index of the next word that is not a flag or the value of a flag that takes one."""
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-R", "--repo", "--hostname") else 1
    return i


def clean(arg):
    return arg.replace(SPLIT, "").replace(GLOB, "").replace(LITERAL, "$")


def unquote_lower(text):
    from urllib.parse import unquote

    return unquote(text).lower()


def merge_api(text):
    """A merge endpoint or mutation in text, also when spelled //merge, /MERGE, %6derge or x/../merge."""
    from posixpath import normpath

    t = re.sub(r"/+", "/", unquote_lower(text))
    return bool(MERGE_API.search(t) or MERGE_API.search(normpath(t)) or MERGE_API.search(text))


def mark_quotes(cmd):
    """The command with every unquoted $ expansion (not $(, which tokens() handles) prefixed by SPLIT, every unquoted
    { } ? * [ prefixed by GLOB, and every $ that the shell keeps as a character (single quotes, a backslash) replaced
    by LITERAL. Same words as the original."""
    out, quote, i = [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'" and i + 1 < len(cmd):
            out.append(c + (LITERAL if cmd[i + 1] == "$" else cmd[i + 1]))
            i += 2
            continue
        if quote is None and c in "'\"":
            quote = c
        elif quote is not None and c == quote:
            quote = None
        elif c == "$" and quote == "'":
            c = LITERAL
        elif c == "$" and quote is None and cmd[i + 1:i + 2] != "(":
            c = SPLIT + "$"
        elif c in GLOB_CHARS and quote is None:
            c = GLOB + c
        out.append(c)
        i += 1
    return "".join(out)


def api_parse(args):
    """gh api's own reading of its arguments: (method, [(field flag, value)], uses --input, [positional], [header])."""
    method, fields, inputs, pos, headers, i = "GET", [], False, [], [], 0
    while i < len(args):
        a = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a == "--":
            pos += args[i + 1:]
            break
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a[2:].partition("=")
            value = val if eq else nxt
            if name == "method":
                method = value
            elif name == "header":
                headers.append(value)
            elif name in ("field", "raw-field"):
                fields.append((name, value))
            elif name == "input":
                inputs = True
            i += 1 if eq or name not in API_VALUE_LONG | API_FIELDS else 2
            continue
        if a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 1):  # a cluster such as -iX PUT
                if ch in API_VALUE_SHORT or ch in "fF":
                    value = a[k + 1:] or nxt
                    if ch == "X":
                        method = value
                    elif ch == "H":
                        headers.append(value)
                    elif ch in "fF":
                        fields.append(("field" if ch == "F" else "raw-field", value))
                    i += 0 if a[k + 1:] else 1
                    break
            i += 1
            continue
        pos.append(a)
        i += 1
    return method, fields, inputs, pos, headers


def check_gh(args, line=""):
    """args come from mark_quotes(): SPLIT before an unquoted expansion, LITERAL for a $ that is only a character, and
    "$(" for a substitution or arguments fed by xargs (verdict())."""
    i = next_word(args, 0)
    group = args[i] if i < len(args) else ""
    j = next_word(args, i + 1)
    word = args[j] if j < len(args) else ""
    if "$" in group or (group == "pr" and "$" in word):
        return "gh 的子指令含變數，看不出來是不是 merge [sub]"
    if GLOB in group or (group == "pr" and GLOB in word):
        return "gh 的子指令有沒加引號的 { } ? * [，shell 會把它展開成別的字 [glob]"
    if group == "pr" and word == "merge":
        return "gh pr merge 是 merge"
    if group == "alias" and word in ("set", "import"):
        return "gh alias 可以把 merge 藏進別名，之後的 gh <別名> 看不出來"
    if group != "api":
        return None
    if any(merge_api(clean(a)) for a in args):
        return "gh api 打 merge 的 API 也是 merge"
    rest = args[i + 1:]
    if any(GLOB in a for a in rest):
        return "gh api 有沒加引號的 { } ? * [，shell 會把它展開成別的路徑，看不出來是不是 merge [glob]"
    method, fields, inputs, pos, headers = api_parse([clean(a) for a in rest])
    if any("method-override" in h.lower() for h in headers):
        return "gh api 帶 Method-Override 標頭，GET 也能變成 PUT"
    endpoint = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]*", "", unquote_lower(pos[0])) if pos else ""
    graphql = endpoint.lstrip("/").startswith("graphql")  # graphql?a=1, /graphql#, graphql/ are all graphql
    if graphql and (inputs or any(f == "field" and v.partition("=")[2].startswith("@") for f, v in fields)):
        return "gh api graphql 的查詢從檔案或 stdin 讀，看不到是不是 merge 的 mutation [gql]"
    if not any("$" in a for a in rest):
        return None
    if "$(" in rest:  # tokens() cut the line at the substitution: what follows it is not in args
        return "gh api 裡有 $(…)、反引號或 xargs 送進來的參數，看不到它展開成什麼 [subst]"
    if merge_api(line):  # A="-X PUT …/merge"; gh api "$A"
        return "gh api 用的變數，這一行裡有 merge 的 API"
    how = (f"-X {method}" if method.upper() != "GET" else f"-{'F' if fields[0][0] == 'field' else 'f'}" if fields
           else "--input" if inputs else "graphql" if graphql else "")
    if how:
        return f"gh api 的路徑或內容含變數，又帶 {how}，看不出來是不是 merge [api]"
    held = [a for a in rest if "$" in a]
    if len(held) != 1 or not WHOLE_VAR.fullmatch(held[0]) or pos != [held[0]]:
        return "gh api 的 $ 不是剛好一個 \"$NAME\" 當唯一的路徑參數，可能變成好幾個參數、藏著 -X PUT [quote]"
    return None


PULLS = re.compile(r"^repos/[^/]+/[^/]+/pulls$")


def api_endpoint(arg):
    """gh api's endpoint as GitHub reads it: decoded, lowercased, without scheme and host (a full api.github.com URL
    works too), query or fragment, with repeated slashes joined and ./ .. resolved."""
    import posixpath
    e = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]*", "", unquote_lower(arg))
    e = re.split(r"[?#]", e, maxsplit=1)[0]
    e = posixpath.normpath("/" + re.sub(r"/+", "/", e))
    return e.strip("/")


def creates_pr(args):
    """gh pr create / gh pr new; gh api POSTing to repos/<owner>/<repo>/pulls (fields imply POST); or a graphql
    createPullRequest mutation."""
    i = next_word(args, 0)
    group = args[i] if i < len(args) else ""
    j = next_word(args, i + 1)
    word = args[j] if j < len(args) else ""
    if group == "pr" and word in ("create", "new"):
        return True
    if group != "api":
        return False
    method, fields, inputs, pos, _ = api_parse([clean(a) for a in args[i + 1:]])
    if not pos:
        return False
    endpoint = api_endpoint(pos[0])
    if endpoint.startswith("graphql"):
        return any("createpullrequest" in unquote_lower(v).replace(" ", "") for _, v in fields)
    post = method.upper() == "POST" or (method.upper() == "GET" and (fields or inputs) and "--method" not in args)
    return post and bool(PULLS.match(endpoint))


def card_open_prs(env):
    """(card, [(name, branch)]) for the worker's live card and its open PRs, or None when the board cannot be read,
    the card is unknown, or orch marked it split=<reason>."""
    try:
        from pathlib import Path
        me = env.get("ORCH_AGENT")
        state = Path(env.get("ORCH_STATE_DIR") or Path(env.get("HOME") or Path.home()) / ".cache/orchestrator")
        board = env.get("ORCH_BOARD") or (state / "board-path").read_text().splitlines()[0].strip()
        board = Path(board).expanduser()
        d = json.loads(board.read_text())
        mine = [t for t in d.get("tasks", []) if t.get("s") != "done"
                and me in {x.strip() for x in str(t.get("a") or "").split(",")}]
        want = str(env.get("ORCH_CARD") or "").upper()
        t = next((x for x in mine if f"K{x.get('k')}" == want), mine[0] if len(mine) == 1 else None)
        if t is None or str(t.get("split") or "").strip():
            return None
        watch = board.parent / "orch-watch"

        def branch(cache, n):
            try:
                return str(json.loads((watch / cache).read_text())["prs"][str(n)].get("headRefName") or "")
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return ""

        state_of = t.get("prst") or {}
        found = [(f"#{n}", branch("pr-cache.json", n)) for n in t.get("prs") or []
                 if state_of.get(str(n)) not in ("merged", "closed")]
        for key, f in (t.get("xprfacts") or {}).items():
            if isinstance(f, dict) and f.get("st") == "open":
                repo, _, n = key.partition("#")
                found.append((key, branch("pr-cache-" + re.sub(r"[^A-Za-z0-9_.-]", "_", repo.lower()) + ".json", n)))
        return f"K{t.get('k')}", found
    except Exception:
        return None


def one_pr_per_card(args, env):
    if not creates_pr(args):
        return None
    hit = card_open_prs(env)
    if not hit or not hit[1]:
        return None
    card, prs = hit
    name, branch = prs[0]
    where = f"推到它的分支 {branch}" if branch else f"推到它的分支（gh pr view {name.lstrip('#')} --json headRefName 查）"
    return (f"{card} 已有 {name}，一張卡只開一張 PR：{where}，用同一張 PR 繼續。"
            f"真的要拆成兩張，用 report.sh question 請 orch 在卡上設 split=<理由> [one-pr]")


HEAVY = re.compile(r"(?<![\w./-])(pnpm\s+(?:(?:-r|--recursive|-w|--workspace-root|--parallel|-s|--silent|--stream|"
                   r"--if-present|--no-bail)\s+)*(?:run\s+)?(?:test(?::slow)?|build)|turbo\s+(?:run\s+)?(?:test|build))"
                   r"(?![\w:-])([^;&|\n]*)")
CD = re.compile(r"(?:^|[;&|]\s*)cd\s+([^\s;&|]+)")
SCOPED = re.compile(r"(?:^|\s)(?:--filter|-F|-C|--dir)(?:[=\s]|$)")
LOCK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "with-test-lock.sh")


def repo_root(path):
    try:
        p = os.path.realpath(path)
        return any(os.path.exists(os.path.join(p, f)) for f in (".git", "pnpm-workspace.yaml", "turbo.json"))
    except (TypeError, OSError):
        return True


def heavy_without_lock(cmd, env):
    """A worker's whole-repo test or build must queue behind with-test-lock.sh. The refusal gives the line that passes."""
    if "with-test-lock.sh" in cmd:
        return None
    cwd = env.get("ORCH_GUARD_CWD")
    cds = CD.findall(cmd)
    if cds:
        # A cd into a package scopes the run; "cd ." / ".." / "$X" / "~" may land on the root, so they do not.
        target = cds[-1].strip("'\"")
        if target not in (".", "./", "..", "../", "~", "-") and not target.startswith(("$", "`", "~")):
            path = target if os.path.isabs(target) else os.path.join(cwd, target) if cwd else None
            if path is None or (os.path.isdir(path) and not repo_root(path)):
                return None
        elif cwd and target in (".", "./") and not repo_root(cwd):
            return None
    elif cwd and not repo_root(cwd):
        return None  # already inside a package
    for m in HEAVY.finditer(cmd):
        if SCOPED.search(m.group(2)):
            continue
        line = (m.group(1) + m.group(2)).strip()
        return (f"全 repo 的測試或 build 要排隊（很多小弟共用這台機器）：改成 {shlex.quote(LOCK)} {line}；"
                f"只測自己改的 package 就加 --filter <package>，不用排隊 [lock]")
    return None


def is_herdr(tok):
    return os.path.basename(tok) == "herdr" or tok in ("$HERDR_BIN_PATH", "${HERDR_BIN_PATH}")


def resolve(tok, env):
    value = re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: env.get(m.group(1), m.group(0)), tok)
    return None if "$" in value or "`" in value else value


def teammate_ok(target, text, env):
    """A 小弟 may send plain text to another 小弟 on the same open card, signed "[from <me>]", unless the target sits
    on a dialog (text could answer it). Never orch's pane, never keys."""
    me = env.get("ORCH_AGENT")
    if not me or not text.startswith(f"[from {me}]"):
        return False
    try:
        import subprocess
        from pathlib import Path
        state = Path(env.get("ORCH_STATE_DIR") or Path.home() / ".cache/orchestrator")
        board = env.get("ORCH_BOARD") or (state / "board-path").read_text().splitlines()[0].strip()
        d = json.loads(Path(board).expanduser().read_text())
        orch_pane = d.get("cfg", {}).get("orch_pane")
        if target == orch_pane:
            return False
        same = any(t.get("s") != "done" and {me, target} <= {x.strip() for x in str(t.get("a") or "").split(",")}
                   for t in d.get("tasks", []))
        if not same:
            return False
        out = subprocess.run(["herdr", "agent", "list"], capture_output=True, text=True, timeout=5).stdout
        hit = next((a for a in json.loads(out)["result"]["agents"] if a.get("name") == target), None)
        return bool(hit) and hit.get("agent_status") != "blocked" and hit.get("pane_id") != orch_pane
    except Exception:
        return False


def check_call(args, env, me):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GLOBAL_OPTS else 1
    if len(args) - i < 2:
        return None
    verb = (args[i], args[i + 1])
    rest = args[i + 2:]
    if verb in ALWAYS:
        return f"herdr {verb[0]} {verb[1]} 會關掉別人的工作"
    if verb == ("tab", "close"):
        tab = resolve(rest[0], env) if rest else None
        return None if tab and tab == env.get("HERDR_TAB_ID") else "herdr tab close 只能關自己的 tab"
    if verb not in TARGETED:
        return None
    positional = [a for a in rest if not a.startswith("-")]
    # --current names this pane, so what follows is text; two words could be someone else's pane plus text.
    if "--current" in rest and len(positional) <= (0 if verb[1] == "close" else 1):
        return None
    target = positional[0] if positional else None
    value = resolve(target, env) if target else None
    if value and value in me:
        return None
    if verb == ("agent", "prompt") and value and len(positional) >= 2 and teammate_ok(value, positional[1], env):
        return None
    shown = target if target else "（沒有目標）"
    return f"herdr {verb[0]} {verb[1]} 的目標 {shown} 不是你自己的 pane"


def verdict(cmd, env):
    if env.get("ORCH_AGENT") and HEAVY.search(cmd):
        why = heavy_without_lock(cmd, env)
        if why:
            return why
    if not WATCHED.search(cmd) and not RAW_SOCKET.search(cmd):
        return None
    in_pane = bool(env.get("HERDR_PANE_ID"))
    worker = bool(env.get("ORCH_AGENT"))  # set by the hook's own wiring, so env -u in the command cannot clear it; orch has none
    if in_pane and RAW_SOCKET.search(cmd) and RAW_METHODS.search(cmd):
        return "直接對 herdr socket 送控制指令"
    cmd = expand_assigned(cmd)
    me = {x for x in (env.get("HERDR_PANE_ID"), env.get("ORCH_AGENT")) if x}
    try:
        toks = tokens(cmd)
    except ValueError:
        return "看不懂這行 herdr 指令（引號沒配對），拆開寫" if LOOSE.search(cmd) else None
    try:
        marked = tokens(mark_quotes(cmd))
    except ValueError:
        marked = []
    if len(marked) != len(toks):  # cannot line the two up: every expansion counts as unquoted
        marked = [t.replace("$", SPLIT + "$") for t in toks]
    for i, tok in enumerate(toks):
        # code inside a string runs only after bash/sh -c, eval, or as "$(...)" / `...` (tokens() spaced them out)
        runs = i > 0 and toks[i - 1] in ("-c", "eval") or "( " in tok or "` " in tok
        if runs and WATCHED.search(tok):
            why = verdict(tok, env)
            if why:
                return why
        name = os.path.basename(tok)
        if not ((name in ("bp", "board.py", "gh") and worker) or (in_pane and is_herdr(tok))):
            continue
        args = []
        # $(which herdr) pane ...: the ")" that closes the lookup is not the end of this command
        looked_up = i > 0 and toks[i - 1] in ("which", "-v", "-p")
        for j, t in enumerate((marked if name == "gh" else toks)[i + 1:]):
            if t in SEPARATORS and not (j == 0 and looked_up):
                if t in ("(", "`") and name == "gh":  # gh pr $(echo merge): a word only the shell knows
                    args.append("$(")
                break
            if t not in SEPARATORS:
                args.append(t)
        if name == "gh":
            k = i - 1
            while k >= 0 and toks[k] not in SEPARATORS:  # xargs gh api: more arguments come from stdin
                if os.path.basename(toks[k]) in FED or toks[k] in FED_FLAGS:
                    args.append("$(")
                    break
                k -= 1
        why = (check_bp(args) if name in ("bp", "board.py")
               else (check_gh(args, cmd) or one_pr_per_card(args, env)) if name == "gh" else check_call(args, env, me))
        if why:
            return why
    return None


def main():
    try:
        p = json.load(sys.stdin)
        if p.get("tool_name") != "Bash":
            return 0
        cmd = str((p.get("tool_input") or {}).get("command") or "")
    except Exception:
        return 0
    env = dict(os.environ)
    if p.get("cwd"):
        env["ORCH_GUARD_CWD"] = str(p["cwd"])  # where the command runs: a package directory needs no test lock
    if not env.get("HERDR_PANE_ID") and not env.get("ORCH_AGENT"):
        return 0
    why = verdict(cmd, env)
    if not why:
        return 0
    print(message(why), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
