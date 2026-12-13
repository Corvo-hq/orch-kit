#!/bin/bash
# Read subscription usage and each tool's default model/effort without starting a
# model turn or printing credentials. Output lines (one per line, stable prefixes):
#   <acct> 5h=<X%|n/a> (reset HH:MM) week=<Y%|n/a> (reset MM-DD HH:MM)[ note=<zh>]
#   <acct> month=<n/a|X%>[ (reset MM-DD HH:MM)][ note=<zh>]
#   <acct> error <code> <zh reason>    code: expired|auth|ratelimit|network|timeout|missing|parse|other
#   <acct> default model="<m>" effort="<e>"[ launch="<model> <effort>"]
# Test-only: USAGE_FAKE_HTTP=acct:outcome,... replaces those accounts' readers with
# fakes (no credential, network or CLI access) and skips the other usage readers.
# Under any HOME that is not this user's real home (tests, scratch homes) no reader touches a login: Claude's keychain
# entries, codex, agy and cursor all answer "missing" without running anything. A CLI with no login file is not run
# either (agy would open a browser sign-in page).
USAGE_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" exec python3 - <<'PY'
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import math
import os
import re
import selectors
import shutil
import socket
import subprocess
import sys
import tempfile
import time
try:
    import tomllib
except ImportError:  # python < 3.11 (macOS system python3 is 3.9)
    tomllib = None
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("USAGE_SCRIPT_DIR", ""))
import orch_home


HOME = Path.home()


def real_home():
    """True only when HOME is this user's own home directory (not a test's or a scratch one)."""
    import pwd
    try:
        return HOME.resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError):
        return False


def logged_in(name, login_file=None):
    """Refuse before touching a real login: under a scratch HOME, or when the CLI's login file is not there."""
    if not real_home():
        raise Fail("missing", f"暫存或測試用的 HOME：不讀 {name} 的登入，也不執行它")
    if login_file is not None and not login_file.exists():
        raise Fail("missing", f"{name} 還沒登入（找不到 {login_file.name}）：開一次 {name} 登入")
CLAUDE_FETCH_TIMEOUT = 15
CLAUDE_REFRESH_TIMEOUT = 25
AGY_TIMEOUT = 40

EXPIRED_REASON = "登入憑證過期（帳號閒置超過約 8 小時），自動刷新沒成功：在那個帳號開一次 claude 就會更新"
AUTH_REASON = "登入被拒，要重新登入"
RATELIMIT_REASON = "被限流（HTTP 429），稍後再讀"
NETWORK_REASON = "連不上網路"
PARSE_REASON = "回應格式看不懂"


class Fail(Exception):
    """An error whose code and reason are written here, never taken from a server or credential."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


def percentage(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Fail("parse", "回應裡沒有用量百分比")
    if not math.isfinite(value) or value < 0:
        raise Fail("parse", "用量百分比不合理")
    return f"{value:g}%"


def reset_time(value, pattern):
    if isinstance(value, str):
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise Fail("parse", "重置時間沒有時區")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        stamp = datetime.fromtimestamp(value, timezone.utc)
    elif value is None:
        return "no active window"  # an idle window has no reset time yet
    else:
        raise Fail("parse", "回應裡沒有重置時間")
    return stamp.astimezone().strftime(pattern)


def format_usage(windows):
    short, weekly = windows
    return (
        f"5h={percentage(short[0])} (reset {reset_time(short[1], '%H:%M')}) "
        f"week={percentage(weekly[0])} (reset {reset_time(weekly[1], '%m-%d %H:%M')})"
    )


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest() if isinstance(token, str) else None


# ---------- claude ----------

class ClaudeIO:
    """Real credential/network/refresh access for one Claude config dir."""

    def __init__(self, directory):
        self.config = Path(directory).expanduser()
        # The default config (~/.claude, no CLAUDE_CONFIG_DIR) keeps its login under the unsuffixed Keychain name.
        self.default = self.config == HOME / ".claude"

    def read_oauth(self):
        # A config can have both a .credentials.json and a Keychain entry, and only one of them is kept
        # fresh (seen on ~/.claude: a stale file next to a live Keychain login): use the later expiry.
        payloads = []
        credentials = self.config / ".credentials.json"
        if credentials.is_file():
            payloads.append(json.loads(credentials.read_text()))
        suffix = "" if self.default else "-" + hashlib.sha256(str(self.config).encode()).hexdigest()[:8]
        result = subprocess.run(
            ["security", "find-generic-password", "-s",
             "Claude Code-credentials" + suffix, "-w"],
            capture_output=True, timeout=10, check=False,
        )
        if not result.returncode:
            payloads.append(json.loads(result.stdout))
        if not payloads:
            raise Fail("missing", "找不到這個帳號的登入憑證（Keychain 沒有）")
        expiry = lambda p: (p.get("claudeAiOauth") or {}).get("expiresAt") or 0 if isinstance(p, dict) else 0
        payload = max(payloads, key=expiry)
        oauth = payload.get("claudeAiOauth")
        token = oauth.get("accessToken") if isinstance(oauth, dict) else None
        if not isinstance(token, str) or not token:
            raise Fail("missing", "登入憑證裡沒有 access token")
        return oauth

    def fetch(self, token):
        request = urllib.request.Request(
            "https://api.anthropic.com/api/oauth/usage",
            headers={
                "Authorization": "Bearer " + token,
                "anthropic-beta": "oauth-2025-04-20",
                "User-Agent": "claude-code/2.1.301",
            },
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=CLAUDE_FETCH_TIMEOUT) as response:
            return json.load(response)

    def refresh(self):
        # An idle account's access token (about 8 h) expires because only a running
        # Claude Code refreshes it. `claude plugin list` makes Claude Code refresh and
        # store it (no model turn, no manual OAuth call); then read the Keychain again.
        refresh_env = {k: v for k, v in os.environ.items() if k not in (
            "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")}
        if self.default:
            refresh_env.pop("CLAUDE_CONFIG_DIR", None)
        else:
            refresh_env["CLAUDE_CONFIG_DIR"] = str(self.config)
        subprocess.run(["claude", "plugin", "list"], env=refresh_env, timeout=CLAUDE_REFRESH_TIMEOUT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def claude_windows(usage):
    windows = []
    for field in ("five_hour", "seven_day"):
        window = usage.get(field)
        if window is None:  # just reset, nothing used yet
            windows.append((0, None))
            continue
        if not isinstance(window, dict):
            raise Fail("parse", f"回應裡沒有 {field} 額度")
        # utilization is already a percentage, including values <= 1.
        windows.append((window.get("utilization"), window.get("resets_at")))
    return windows


def claude_usage(io):
    oauth = io.read_oauth()
    try:
        return {"windows": claude_windows(io.fetch(oauth["accessToken"]))}
    except urllib.error.HTTPError as error:
        if error.code != 401:
            raise
    before = digest(oauth["accessToken"])
    expires = oauth.get("expiresAt")
    expired = not isinstance(expires, (int, float)) or expires <= time.time() * 1000
    try:
        io.refresh()
    except FileNotFoundError:
        raise Fail("expired", EXPIRED_REASON + "（找不到 claude 指令，沒辦法刷新）")
    except (OSError, subprocess.TimeoutExpired):
        raise Fail("expired", EXPIRED_REASON + "（刷新指令沒跑完）")
    oauth = io.read_oauth()  # Claude Code wrote a new token; never reuse the old one
    if digest(oauth["accessToken"]) == before:
        # Claude Code only renews a token that is about to expire, so an unchanged,
        # still-valid token that gets a 401 was revoked rather than left idle.
        raise Fail("expired", EXPIRED_REASON) if expired else Fail("auth", AUTH_REASON)
    try:
        usage = io.fetch(oauth["accessToken"])
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise Fail("auth", AUTH_REASON)
        raise
    return {"windows": claude_windows(usage), "note": "已自動刷新登入憑證"}


# ---------- codex ----------

def codex_usage():
    logged_in("codex", HOME / ".codex" / "auth.json")
    process = subprocess.Popen(
        ["codex", "app-server", "--listen", "stdio://"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            buffer = bytearray()
            deadline = time.monotonic() + 25

            def send(message):
                process.stdin.write((json.dumps(message) + "\n").encode())
                process.stdin.flush()

            def receive(request_id):
                while True:
                    while b"\n" in buffer:
                        line, _, remainder = buffer.partition(b"\n")
                        buffer[:] = remainder
                        message = json.loads(line)
                        if message.get("method") == "account/chatgptAuthTokens/refresh":
                            raise Fail("auth", "Codex 登入要更新：開一次 codex 或跑 codex login")
                        if message.get("id") == request_id:
                            if "error" in message:
                                error = message["error"]
                                code = error.get("code") if isinstance(error, dict) else None
                                detail = f"（code {code}）" if isinstance(code, int) else ""
                                raise Fail("other", "Codex 用量 RPC 失敗" + detail)
                            return message["result"]
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise Fail("timeout", "Codex 用量 RPC 25 秒沒回應")
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        raise Fail("other", "codex app-server 還沒回應就結束了")
                    buffer.extend(chunk)

            send({"method": "initialize", "id": 0, "params": {
                "clientInfo": {"name": "usage_readonly", "version": "0.1.0"},
            }})
            receive(0)
            send({"method": "initialized", "params": {}})
            send({"method": "account/rateLimits/read", "id": 1})
            response = receive(1)
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdin.close()
        process.stdout.close()

    buckets = response.get("rateLimitsByLimitId") or {}
    snapshot = buckets.get("codex") or response.get("rateLimits")
    if not isinstance(snapshot, dict):
        raise Fail("missing", "讀不到 Codex 訂閱額度：確認 codex 有登入")
    windows = {}
    for field in ("primary", "secondary"):
        window = snapshot.get(field)
        if isinstance(window, dict):
            windows[window.get("windowDurationMins")] = (
                window.get("usedPercent"), window.get("resetsAt"),
            )
    if 300 not in windows or 10080 not in windows:
        raise Fail("parse", "Codex 回應裡沒有 5h 或週額度")
    return {"windows": (windows[300], windows[10080])}


# ---------- agy ----------

AGY_GROUPS = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude/GPT"}


def agy_parse(text):
    buckets = {"5h": [], "week": []}
    for raw in text.splitlines():
        fields = [f.strip() for f in (raw.split("\t") if "\t" in raw else re.split(r"\s{2,}", raw.strip()))]
        if len(fields) != 4 or not re.fullmatch(r"\d+(?:\.\d+)?%", fields[2]):
            continue
        group, label, remaining, reset = fields
        window = "5h" if "Five Hour" in label else "week" if "Weekly" in label else None
        if window:
            used = max(0.0, 100 - float(remaining.rstrip("%")))
            buckets[window].append((used, reset, AGY_GROUPS.get(group, group)))
    if not buckets["5h"] or not buckets["week"]:
        raise Fail("parse", "看不懂 agy /usage 的輸出")
    picked = [max(buckets[w], key=lambda b: b[0]) for w in ("5h", "week")]
    notes = [f"{name} 週 {used:g}%" for used, _, name in buckets["week"]
             if name in AGY_GROUPS.values() or used > 0]
    notes += [f"{name} 5h {used:g}%" for used, _, name in buckets["5h"] if used > 0]
    return {"windows": [(used, reset) for used, reset, _ in picked], "note": "、".join(notes)}


def agy_usage():
    # Without its OAuth token agy -p /usage opens the Google sign-in page in the browser: never run it then.
    logged_in("agy", HOME / ".gemini" / "antigravity-cli" / "antigravity-oauth-token")
    binary = HOME / ".local" / "bin" / "agy"
    if not binary.is_file():
        found = shutil.which("agy")
        if not found:
            raise Fail("missing", "沒裝 agy（~/.local/bin/agy）")
        binary = Path(found)
    # /usage is a local slash command in print mode: no model token is spent.
    result = subprocess.run([str(binary), "-p", "/usage"], capture_output=True, timeout=AGY_TIMEOUT,
                            stdin=subprocess.DEVNULL, cwd=tempfile.gettempdir(), check=False)
    if result.returncode:
        raise Fail("other", f"agy /usage 結束碼 {result.returncode}")
    return agy_parse(result.stdout.decode(errors="replace"))


# ---------- cursor ----------

def cursor_usage():
    logged_in("cursor")
    if not (HOME / ".local" / "bin" / "cursor-agent").exists() and not shutil.which("cursor-agent"):
        raise Fail("missing", "沒裝 cursor-agent")
    # Monthly plan without 5h/week windows. The user authorised reading cursor's login token from the
    # Keychain (local only, never printed) for the dashboard's read-only usage call.
    result = subprocess.run(["security", "find-generic-password", "-s", "cursor-access-token", "-w"],
                            capture_output=True, text=True, timeout=10, check=False)
    token = result.stdout.strip()
    if result.returncode or not token:
        raise Fail("missing", "找不到 cursor 的登入憑證：開一次 cursor-agent 登入")
    request = urllib.request.Request(
        "https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage", data=b"{}", method="POST",
        headers={"Authorization": "Bearer " + token, "Connect-Protocol-Version": "1", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        usage = json.load(response)
    plan = usage.get("planUsage") or {}
    # The "Included" row of cursor-agent's /usage: the server's totalPercentUsed, else includedSpend/limit.
    # totalSpend/limit is not it: limit is the $20 API allowance, while Auto spend counts against a larger Auto pool.
    # Proto3 JSON leaves out zero values, so a missing number is 0.
    total, auto, api = plan.get("totalPercentUsed"), plan.get("autoPercentUsed", 0), plan.get("apiPercentUsed", 0)
    if total is None:
        included, limit = plan.get("includedSpend", 0), plan.get("limit", 0)
        if not isinstance(included, (int, float)) or not isinstance(limit, (int, float)) or limit <= 0:
            raise Fail("parse", "看不懂 cursor 用量的回應")
        total = 100 * included / limit
    if not all(isinstance(x, (int, float)) for x in (total, auto, api)):
        raise Fail("parse", "看不懂 cursor 用量的回應")
    reset = reset_time(int(usage["billingCycleEnd"]) / 1000, "%m-%d %H:%M") if str(usage.get("billingCycleEnd", "")).isdigit() else ""
    on_demand = (usage.get("spendLimitUsage") or {}).get("individualUsed", 0)
    note = f"Auto {round(auto, 1):g}%・API {round(api, 1):g}%" + (f"・超額 ${on_demand / 100:.2f}" if on_demand else "")
    return {"line": f"cursor month={round(total, 1):g}%" + (f" (reset {reset})" if reset else "") + f" note={note}"}


# ---------- errors ----------

def is_timeout(error):
    return isinstance(error, (TimeoutError, socket.timeout, subprocess.TimeoutExpired))


MISSING = {"codex": "沒裝 codex 指令", "agy": "沒裝 agy", "cursor": "沒裝 cursor-agent"}


def classify(account, error):
    # Only reasons written in this file; never raw credentials, exception text or server bodies.
    if isinstance(error, Fail):
        return error.code, error.reason
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 429:
            return "ratelimit", RATELIMIT_REASON
        if error.code in (401, 403):
            return "auth", AUTH_REASON
        return "other", f"伺服器回 HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        return ("timeout", "讀取逾時") if is_timeout(error.reason) else ("network", NETWORK_REASON)
    if is_timeout(error):
        return "timeout", "讀取或讀登入憑證逾時"
    if isinstance(error, FileNotFoundError):
        return "missing", MISSING.get(account, "找不到 claude 指令或讀憑證的工具")
    if isinstance(error, (ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError)):
        return "parse", "登入憑證或用量回應格式看不懂"
    return "other", f"其他錯誤（{type(error).__name__}）"


def account_line(account, future):
    try:
        result = future.result()
        if "line" in result:
            return result["line"]
        note = f" note={result['note']}" if result.get("note") else ""
        return f"{account} {format_usage(result['windows'])}{note}"
    except Exception as error:
        code, reason = classify(account, error)
        return f"{account} error {code} {reason}"


# ---------- default model / effort (config files only; read only these keys) ----------

UNKNOWN = "未知"


def clean(value):
    if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
        return re.sub(r'["\s]+', " ", str(value)).strip()
    return UNKNOWN


def load_json(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def claude_default(directory):
    data = load_json(Path(directory).expanduser() / "settings.json")
    model = data.get("model")
    effort = data.get("effortLevel")
    settings = data.get("modelSettings")
    if effort is None and isinstance(model, str) and isinstance(settings, dict):
        base = re.sub(r"\[.*\]$", "", model)
        keys = [base] if base in settings else [k for k in settings if k.startswith(f"claude-{base}-")]
        efforts = {settings[k].get("effortLevel") for k in keys if isinstance(settings[k], dict)}
        if len(efforts) == 1:
            effort = efforts.pop()
    return clean(model), clean(effort)


def codex_default():
    try:
        text = (HOME / ".codex" / "config.toml").read_text()
        if tomllib is not None:
            data = tomllib.loads(text)
        else:
            data = {}
            for line in text.splitlines():
                if line.lstrip().startswith("["):
                    break
                m = re.match(r'\s*(model|model_reasoning_effort)\s*=\s*"([^"]*)"', line)
                if m:
                    data[m.group(1)] = m.group(2)
    except (OSError, ValueError):
        data = {}
    return clean(data.get("model")), clean(data.get("model_reasoning_effort"))


def cursor_default():
    data = load_json(HOME / ".cursor" / "cli-config.json")
    selected = data.get("selectedModel") if isinstance(data.get("selectedModel"), dict) else {}
    legacy = data.get("model") if isinstance(data.get("model"), dict) else {}
    model = selected.get("modelId") or legacy.get("modelId")
    params = selected.get("parameters")
    if not isinstance(params, list):
        by_model = data.get("modelParameters")
        params = by_model.get(model) if isinstance(by_model, dict) and isinstance(model, str) else None
    effort = next((p.get("value") for p in params or [] if isinstance(p, dict)
                   and p.get("id") == "reasoning_effort"), None)
    return clean(model), clean(effort)


def agy_default():
    model = load_json(HOME / ".gemini" / "antigravity-cli" / "settings.json").get("model")
    match = re.search(r"\(([^()]+)\)\s*$", model) if isinstance(model, str) else None
    return clean(model), clean(match.group(1) if match else None)


def default_lines():
    """What orch dispatches with when settings.json names it (dispatch_models), else each tool's own configured default."""
    named = orch_home.setting("dispatch_models")
    if isinstance(named, dict) and named:
        rows = {k: (clean(v[0]), clean(v[1])) for k, v in named.items() if isinstance(v, list) and len(v) == 2}
    else:
        rows = {row["name"]: claude_default(row.get("config_dir") or "~/.claude") for row in orch_home.accounts()}
        if orch_home.feature_on("other-agents"):
            rows.update(codex=codex_default(), cursor=cursor_default(), agy=agy_default())
    for account, (model, effort) in rows.items():
        yield f'{account} default model="{model}" effort="{effort}"'

# ---------- test-only fakes ----------

def fake_http(code):
    return urllib.error.HTTPError("https://fake.invalid/", code, "fake", {}, None)


class FakeClaudeIO:
    """Exercises claude_usage() without touching credentials, network or the claude CLI."""

    def __init__(self, outcome):
        self.outcome, self.token, self.fetches = outcome, "old", 0

    def read_oauth(self):
        if self.outcome == "missing":
            raise Fail("missing", "找不到這個帳號的登入憑證（Keychain 沒有）")
        expires = (time.time() + 3600) * 1000 if self.outcome == "401-valid" else 0
        return {"accessToken": self.token, "expiresAt": expires}

    def fetch(self, token):
        self.fetches += 1
        sample = {"five_hour": {"utilization": 12, "resets_at": "2026-10-18T12:00:00Z"},
                  "seven_day": {"utilization": 34, "resets_at": "2026-10-22T12:00:00Z"}}
        outcome = self.outcome
        if outcome == "ok":
            return sample
        if outcome == "timeout":
            raise urllib.error.URLError(socket.timeout("timed out"))
        if outcome == "network":
            raise urllib.error.URLError(OSError("no route"))
        if outcome.isdigit():
            raise fake_http(int(outcome))
        if outcome.startswith("401"):
            if self.fetches == 1 or outcome == "401-rejected":
                raise fake_http(401)
            if outcome == "401-429":
                raise fake_http(429)
            return sample
        raise ValueError("unknown fake outcome")

    def refresh(self):
        if self.outcome == "401-noclaude":
            raise FileNotFoundError("claude")
        if self.outcome in ("401-refreshed", "401-rejected", "401-429"):
            self.token = "new"


AGY_SAMPLE = ("Gemini Models\tWeekly Limit Remaining\t98%\t2026-10-24T01:00:24Z\n"
              "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-10-18T19:13:48Z\n"
              "Claude and GPT models\tWeekly Limit Remaining\t100%\t2026-10-25T14:13:48Z\n"
              "Claude and GPT models\tFive Hour Limit Remaining\t70%\t2026-10-18T19:13:48Z\n")

def fake_reader(account, outcome):
    def run():
        if account.startswith("claude"):
            return claude_usage(FakeClaudeIO(outcome))
        if account == "agy" and outcome in ("ok", "garbage"):
            return agy_parse(AGY_SAMPLE if outcome == "ok" else "Usage: something else\n")
        if outcome == "missing":
            raise FileNotFoundError(account)
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(account, 1)
        if outcome == "network":
            raise urllib.error.URLError(OSError("no route"))
        if outcome.isdigit():
            raise fake_http(int(outcome))
        raise ValueError("unknown fake outcome")
    return run


def external_usage(account, command):
    """accounts.json extra_usage: a command of the person's own that prints one usage line for this account."""
    def run():
        result = subprocess.run(command, shell=True, capture_output=True, timeout=40, check=False)
        line = result.stdout.decode(errors="replace").strip()
        if not line.startswith(f"{account} ") or "\n" in line:
            raise Fail("other", f"{account} 的讀取指令沒有輸出用量")
        return {"line": line}
    return run


EXTRA = orch_home.read("accounts.json").get("extra_usage")
EXTRA = {k: v for k, v in EXTRA.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(EXTRA, dict) else {}

READERS = {
    **{row["name"]: (lambda d=row.get("config_dir") or "~/.claude": (logged_in("claude"), claude_usage(ClaudeIO(d)))[1])
       for row in orch_home.accounts()},
    **({"codex": codex_usage, "agy": agy_usage, "cursor": cursor_usage} if orch_home.feature_on("other-agents") else {}),
    **{name: external_usage(name, os.path.expanduser(command)) for name, command in EXTRA.items()},
}

fakes = dict(item.split(":", 1) for item in os.environ.get("USAGE_FAKE_HTTP", "").split(",") if ":" in item)
with ThreadPoolExecutor(max_workers=len(READERS)) as pool:
    accounts = [
        (account, pool.submit(fake_reader(account, fakes[account]) if account in fakes else reader))
        for account, reader in READERS.items() if not fakes or account in fakes
    ]
    defaults = list(default_lines())
    for account, future in accounts:
        print(account_line(account, future), flush=True)
    for line in defaults:
        print(line, flush=True)
PY
