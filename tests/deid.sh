#!/bin/bash
# usage: tests/deid.sh [denylist-file]
# Looks through every tracked and new file for things that must stay out of this repo. Prints file:line and the kind of
# hit, never the matched text. Exit 1 on any hit.
# denylist-file: one string per line, for names only you know (people, accounts, customers, hosts). Keep it outside the
# repo: a list of personal strings inside it would be the very leak this looks for.
set -uo pipefail
kit=$(cd -P "$(dirname "$0")/.." && pwd -P)
cd "$kit" || exit 2
python3 - "${1:-}" <<'PY'
import re, subprocess, sys

KINDS = {
    "本機絕對路徑": r"(?:/Users|/home)/[a-z][a-z0-9_-]+(?:/|\b)",
    "email": r"[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9-]+\.[A-Za-z]{2,}",
    "webhook 網址": r"discord(?:app)?\.com/api/webhooks/\d|hooks\.slack\.com/services/[A-Z0-9]",
    "tunnel 或內部網址": r"[a-z0-9-]+\.trycloudflare\.com|[a-z0-9-]+\.cfargotunnel\.com|https?://[a-z0-9.-]+\.(?:internal|corp|local)\b",
    "具體的 Artifact": r"claude\.ai/(?:code/)?artifact/[A-Za-z0-9-]{8,}",
    "真實卡號": r"\b[Kk][0-9]{3,}\b",
    "帶日期的個案決定": r"(?:user|retro) \d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[，,]? ?user",
    "密鑰形狀": r"\bsk-[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "pi 派工": r"--kind pi\b(?! ?(?:被|會|要被))",
}
ALLOW = {"tests/deid.sh", "tests/smoke.sh"}  # these two hold the patterns, and build key-shaped test data at run time
# integrations/<pack>/ holds private settings packs: never published, and they hold the very names this scan looks for.
SKIP = re.compile(r"\.(png|woff2)$|(^|/)(pnpm-lock\.yaml|package-lock\.json)$|^integrations/[^/]+/")
patterns = {kind: re.compile(p) for kind, p in KINDS.items()}
deny = []
if sys.argv[1]:
    deny = [line.strip() for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout.split("\n")
hits, scanned, denied = 0, 0, 0
for name in filter(None, files):
    if SKIP.search(name):
        continue
    try:
        text = open(name, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        continue
    scanned += 1
    for no, line in enumerate(text.splitlines(), 1):
        for kind, pattern in patterns.items():
            if name not in ALLOW and pattern.search(line):
                print(f"{name}:{no}: {kind}")
                hits += 1
        low = line.lower()
        for i, word in enumerate(deny):
            if word.lower() in low:
                print(f"{name}:{no}: 名單第 {i + 1} 項")
                denied += 1
print(f"掃了 {scanned} 個檔案；通用類型 {len(patterns)} 種命中 {hits} 筆；名單 {len(deny)} 項命中 {denied} 筆")
sys.exit(1 if hits or denied else 0)
PY
