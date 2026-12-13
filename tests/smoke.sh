#!/bin/bash
# usage: tests/smoke.sh
# Checks in a throwaway HOME and a throwaway git repo: syntax, corvo-setup, corvo-update, config check, report -> board
# -> wait, the turn hook, launch.sh against a fake herdr, and the de-identification scan. Never starts a real Claude CLI.
#
# Run from inside an orch pane this shell inherits that pane's board and account. Everything that could reach them is
# cleared here, and the last check proves it: no line from this run's temp directory reached the inherited ORCH_EVENTS.
# (Other agents keep writing to that file while this runs, so its size proves nothing.)
set -uo pipefail
kit=$(cd -P "$(dirname "$0")/.." && pwd -P)
scripts=$kit/skills/orch/scripts
tmp=$(cd -P "$(mktemp -d)" && pwd -P)  # the physical path: that is what events record as their cwd
trap 'rm -rf "$tmp"' EXIT
inherited_events=${ORCH_EVENTS:-}
inherited_size=$( [ -n "$inherited_events" ] && wc -c < "$inherited_events" 2>/dev/null || echo 0)
for v in $(compgen -e | grep "^ORCH_"); do unset "$v"; done
unset CLAUDE_CONFIG_DIR HERDR_PANE_ID HERDR_TAB_ID
export HOME=$tmp/home ORCH_HOME=$tmp/home/.orch PYTHONDONTWRITEBYTECODE=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
mkdir -p "$HOME"
fails=0
pass() { echo "ok   $*"; }
fail() { echo "FAIL $*"; fails=$((fails + 1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi; }
refute() { local name=$1; shift; if "$@" >/dev/null 2>&1; then fail "$name"; else pass "$name"; fi; }

echo "== syntax"
for f in "$kit"/install.sh "$kit"/corvo-setup "$kit"/corvo-update "$kit"/tests/*.sh "$kit"/skills/orch/tests/*.sh "$scripts"/bp; do check "bash -n ${f#$kit/}" bash -n "$f"; done
for f in "$scripts"/*.sh "$scripts"/*.zsh "$scripts"/hooks/*.sh "$kit"/skills/orch/adapters/*.zsh "$kit"/skills/orch/adapters/*/*.zsh; do
  if head -1 "$f" | grep -q zsh || [ "${f##*.}" = zsh ]; then check "zsh -n ${f#$kit/}" zsh -n "$f"; else check "bash -n ${f#$kit/}" bash -n "$f"; fi
done
for f in "$scripts"/*.py "$scripts"/hooks/*.py "$kit"/skills/orch/core/board/*.py "$kit"/skills/orch/ports/*.py \
  "$kit"/skills/orch/adapters/*.py "$kit"/skills/orch/adapters/*/*.py "$kit"/setup/*.py; do check "parse ${f#$kit/}" python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$f"; done
check "features.json parses" python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$kit/features.json"
check "standing rules parse, at most 15" python3 -c 'import json,sys; assert len(json.load(open(sys.argv[1]))) <= 15' "$kit/team/standing-rules.json"
check "every kit script belongs to a feature" python3 - "$kit" <<'PY'
import glob, json, os, sys
kit = sys.argv[1]
owned = set()
for f in json.load(open(f"{kit}/features.json")).values():
    for pattern in f.get("files", []) + f.get("extra_files", []):
        owned |= {os.path.relpath(p, kit) for p in glob.glob(f"{kit}/{pattern}")}
# skills/orch/tests/ is orch's own test suite (run by skills/orch/tests/run.sh in CI), not part of an install: corvo-setup
# copies only what features.json lists, so no feature may list it, and it is the one part of skills/ left out here.
NOT_SHIPPED = ("skills/orch/tests/",)
shipped = {os.path.relpath(p, kit) for p in glob.glob(f"{kit}/skills/**/*", recursive=True) if os.path.isfile(p) and "__pycache__" not in p}
shipped = {p for p in shipped if not p.startswith(NOT_SHIPPED)}
sys.exit((sorted(shipped - owned) or [p for p in owned if p.startswith(NOT_SHIPPED)]) and 1 or 0)
PY
check "no pi in the shipped kit" test -z "$(ls "$scripts" "$scripts"/hooks | grep -i '^pi-')"

echo "== the kit as a git repo (commit what is on disk now, so this also runs before a commit)"
origin=$tmp/origin.git clone=$tmp/clone dev=$tmp/dev
git init -q --bare -b main "$origin"
git init -q -b main "$dev"
(cd "$kit" && git ls-files -co --exclude-standard | while IFS= read -r f; do [ -e "$f" ] && { mkdir -p "$dev/$(dirname "$f")"; cp -p "$f" "$dev/$f"; }; done)
git -C "$dev" add -A && git -C "$dev" commit -qm kit && git -C "$dev" remote add origin "$origin" && git -C "$dev" push -q origin main
git clone -q "$origin" "$clone"
inst=$ORCH_HOME/install
iscripts=$inst/skills/orch/scripts
setup() { "$clone/corvo-setup" "$@"; }
update() { "$clone/corvo-update" "$@"; }

echo "== corvo-setup: only what was picked"
mkdir -p "$HOME/.claude"
printf '{"keep": 1, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}\n' > "$HOME/.claude/settings.json"
check "--list shows the features" grep -q "live 看板 tunnel" <(setup --list)
refute "an unknown feature is refused" setup --features nope
check "--list installs nothing" test ! -e "$inst"
out=$(setup --features watch,review,notify 2>&1); rc=$?
check "setup with picked features" test $rc = 0
check "the choice is recorded" python3 -c 'import json,os,sys; assert set(json.load(open(sys.argv[1]))["features"]) == {"core","watch","review","notify"}' "$ORCH_HOME/setup.json"
check "skills link into the installed copy" test "$(readlink "$HOME/.claude/skills/orch")" = "$inst/skills/orch"
for s in orch-reset corvo-setup corvo-update; do check "skill $s linked" test -f "$HOME/.claude/skills/$s/SKILL.md"; done
check "orch-reset finds the orch scripts" test -x "$HOME/.claude/skills/orch-reset/../orch/scripts/config.sh"
check "a picked feature's script is there" test -f "$iscripts/run-review.sh"
check "core is there" test -f "$iscripts/board.py"
for f in usage.sh self-compact.sh cleanup-merged.sh hooks/orch-context-hook.py hooks/guard-for.py; do check "unpicked: no $f" test ! -e "$iscripts/$f"; done
check "unpicked: no live" test ! -e "$inst/live"
settings=$HOME/.claude/settings.json
check "watch hook wired" grep -q "board-watch-rewake.py" "$settings"
refute "unpicked hook not wired" grep -q "orch-context-hook.py" "$settings"
check "someone else's hook stays" grep -q '"command": "mine"' "$settings"
check "other settings stay" python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["keep"] == 1' "$settings"
check "the settings file was backed up first" test -n "$(ls "$HOME/.claude"/settings.json.bak-orch-* 2>/dev/null)"
check "setup says what is left to start" grep -q "discord-webhook" <<<"$out"
check "corvo commands in ~/.orch/bin" test -x "$ORCH_HOME/bin/corvo-update"
n=$(ls "$HOME/.claude"/settings.json.bak-orch-* | wc -l)
check "running it again" setup --features watch,review,notify
check "running it again does not touch settings" test "$(ls "$HOME/.claude"/settings.json.bak-orch-* | wc -l)" = "$n"
check "default account file written" test -f "$ORCH_HOME/accounts.json"
printf '3 5\n\n' | setup >/dev/null 2>&1
check "interactive: number 3 toggles hooks on" test -f "$iscripts/hooks/orch-context-hook.py"
check "interactive: number 5 toggles review off" test ! -e "$iscripts/run-review.sh"
check "setup removes what is unticked" setup --features review
check "unticked: script gone" test ! -e "$iscripts/hooks/board-watch-rewake.py"
refute "unticked: hook gone" grep -q "board-watch-rewake.py" "$settings"
check "unticked: someone else's hook still stays" grep -q '"command": "mine"' "$settings"
CLAUDE_CONFIG_DIR=$HOME/.claude-work setup --features review,watch >/dev/null 2>&1
check "CLAUDE_CONFIG_DIR is honoured" test -L "$HOME/.claude-work/skills/orch"
check "hooks reach every account" grep -q "board-watch-rewake.py" "$settings"
mkdir -p "$HOME/.claude-other/skills/orch"
refute "refuses to replace a real folder" env CLAUDE_CONFIG_DIR="$HOME/.claude-other" "$clone/corvo-setup" --features review,watch
check "the real folder is untouched" test -d "$HOME/.claude-other/skills/orch" -a ! -L "$HOME/.claude-other/skills/orch"
mkdir -p "$HOME/.claude-old/skills"; ln -s "$clone/skills/orch" "$HOME/.claude-old/skills/orch"
ORCH_HOME=$tmp/old-orch CLAUDE_CONFIG_DIR=$HOME/.claude-old "$clone/corvo-setup" --features review >/dev/null 2>&1
check "a link from the old kit moves to the installed copy" test "$(readlink "$HOME/.claude-old/skills/orch")" = "$tmp/old-orch/install/skills/orch"
rm -f "$HOME/.claude-old/skills/orch-reset"; ln -s /somewhere/else/skills/orch-reset "$HOME/.claude-old/skills/orch-reset"
refute "someone else's link is refused" env ORCH_HOME="$tmp/old-orch" CLAUDE_CONFIG_DIR="$HOME/.claude-old" "$clone/corvo-setup" --features review
python3 - "$ORCH_HOME/setup.json" "$HOME/.claude-other" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["config_dirs"].remove(sys.argv[2]); json.dump(d, open(sys.argv[1], "w"))
PY
printf '{bad' > "$HOME/.claude-work/settings.json"
refute "broken settings.json is refused" setup --features review,watch,hooks
check "broken settings.json is left alone" test "$(cat "$HOME/.claude-work/settings.json")" = '{bad'
rm "$HOME/.claude-work/settings.json"

echo "== corvo-update: a new version upstream"
setup --features watch,review,notify >/dev/null 2>&1
out=$(update --list)
check "nothing new yet" grep -q "新增的功能：沒有" <<<"$out"
check "nothing changed yet" grep -q "有變更：沒有" <<<"$out"
check "notify is installed but not started" grep -A2 "尚未啟動" <<<"$out" | grep -q notify
check "and it says what starting takes" grep -q "要做：.*discord-webhook" <<<"$out"
check "unticked ones are offered" grep -q "當初沒勾的.*usage" <<<"$out"
(cd "$dev" && {
  printf '\n# changed upstream\n' >> skills/orch/scripts/board.py
  printf '\n# changed upstream\n' >> skills/orch/scripts/hooks/board-watch-rewake.py
  printf '#!/bin/sh\necho new\n' > skills/orch/scripts/new-thing.sh; chmod +x skills/orch/scripts/new-thing.sh
  python3 - <<'PY'
import json
d = json.load(open("features.json"))
d["new-thing"] = {"title": "新功能", "desc": "上游剛加的", "default": False, "files": ["skills/orch/scripts/new-thing.sh"],
                  "check": "test -f $HOME/new-thing-on", "steps": ["做一件事才會啟動"]}
json.dump(d, open("features.json", "w"), ensure_ascii=False, indent=1)
PY
  git add -A && git commit -qm upstream && git push -q origin main
})
before=$(cat "$iscripts/board.py")
printf 'my edit\n' >> "$iscripts/hooks/board-watch-rewake.py"
out=$(update --list)
check "list finds the new feature" grep -A1 "新增的功能" <<<"$out" | grep -q new-thing
check "list finds changed core" grep -A3 "有變更：" <<<"$out" | grep -q "core .*board.py"
check "list finds changed watch" grep -q "watch .*board-watch-rewake.py" <<<"$out"
check "list says what to do after" grep -q "套用後：.*bp watch-stop" <<<"$out"
check "listing applies nothing" test "$(cat "$iscripts/board.py")" = "$before"
check "the clone did get the new version" grep -q "changed upstream" "$clone/skills/orch/scripts/board.py"
refute "applying something not offered is refused" update --apply usagex
printf '\n' | update >/dev/null 2>&1
check "pressing Enter applies nothing" test "$(cat "$iscripts/board.py")" = "$before"
check "apply one" update --apply new-thing
check "the new feature is installed" test -x "$iscripts/new-thing.sh"
check "core comes along: the other scripts are built against it" grep -q "changed upstream" "$iscripts/board.py"
refute "the others wait: watch unchanged" grep -q "changed upstream" "$iscripts/hooks/board-watch-rewake.py"
check "a started-less new feature shows up" grep -A3 "尚未啟動" <(update --list) | grep -q new-thing
out=$(update --apply watch)
check "changed feature updated" grep -q "changed upstream" "$iscripts/hooks/board-watch-rewake.py"
refute "the hand edit is overwritten" grep -q "my edit" "$iscripts/hooks/board-watch-rewake.py"
check "the hand edit is kept aside" grep -rq "my edit" "$ORCH_HOME/archive"
check "and the user is told" grep -q "你改過" <<<"$out"
touch "$HOME/new-thing-on"
mkdir -p "$HOME/.config/orch"; : > "$HOME/.config/orch/discord-webhook"
out=$(update --list)
refute "started features leave the list" grep -A3 "尚未啟動" <<<"$out" | grep -q "new-thing\|notify"
python3 - "$settings" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["hooks"]["Stop"] = [e for e in d["hooks"]["Stop"] if "rewake" not in json.dumps(e)]
json.dump(d, open(sys.argv[1], "w"))
PY
check "a lost hook shows as not started" grep -A2 "尚未啟動" <(update --list) | grep -q watch
(cd "$dev" && { printf '\n# again\n' >> skills/orch/scripts/new-thing.sh; git add -A; git commit -qm again; git push -q origin main; })
check "applying something else" update --apply new-thing
refute "leaves a hook someone took out alone" grep -q "board-watch-rewake.py" "$settings"
check "applying it wires it back" update --apply watch
check "the hook is back" grep -q "board-watch-rewake.py" "$settings"
setup --features watch,review,notify,new-thing,hooks >/dev/null 2>&1
python3 - "$settings" <<'PY2'
import json, sys
d = json.load(open(sys.argv[1])); del d["hooks"]["UserPromptSubmit"]
json.dump(d, open(sys.argv[1], "w"))
PY2
check "one event of a hook that serves three is missed" grep -A2 "尚未啟動" <(update --list) | grep -q hooks
check "applying it restores that event" update --apply hooks
check "the event is back" grep -q "UserPromptSubmit" "$settings"
check "up to date at the end" grep -q "都是最新的\|有變更：沒有" <(update --list)

echo "== config layers"
refute "check fails without a personal config" "$iscripts/config.sh" check
sed "s/<YYYY-MM-DD>/2026-01-01/" "$kit/skills/orch/templates/config.md" > "$ORCH_HOME/config.md"
check "template passes check" "$iscripts/config.sh" check
check "senior example passes check" "$iscripts/config.sh" check "$kit/examples/senior-config.md"
check "team example has the six sections" "$iscripts/config.sh" check "$kit/examples/team-rules.md"
check "team layer has the six sections" "$iscripts/config.sh" check "$inst/team/rules.md"
check "show prints all three layers" grep -q "第 3 層 個人" <("$iscripts/config.sh" show)
check "show prints the team settings" grep -q "prod_operators" <("$iscripts/config.sh" show)
grep -v '^## board' "$ORCH_HOME/config.md" > "$tmp/broken.md"
refute "check catches a missing section" "$iscripts/config.sh" check "$tmp/broken.md"
printf '\nkey: sk-%s\n' abcdefghijklmnopqrstuvwxyz >> "$tmp/broken.md"  # built at run time: no key-shaped literal in the repo
out=$("$iscripts/config.sh" check "$tmp/broken.md")
check "check catches a secret" grep -q "密鑰" <<<"$out"
check "check does not print the secret" test -z "$(grep abcdefghij <<<"$out")"

echo "== report -> board -> wait (installed copy, with features missing)"
repo=$tmp/repo
git init -q -b main "$repo" && git -C "$repo" commit -q --allow-empty -m init
git init -q --bare -b main "$tmp/repo-origin.git"
git -C "$repo" remote add origin "$tmp/repo-origin.git" && git -C "$repo" push -q origin main
cd "$repo" || exit 1
setup --features review >/dev/null 2>&1
# orch is the pane bp use records as cfg.orch_pane; anything else counts as an agent (its new cards need a spec)
bp() { HERDR_PANE_ID=w9:orch "$iscripts/bp" "$@"; }
report() { ORCH_AGENT=dev-12 "$iscripts/report.sh" "$@" >/dev/null; }
check "a board appears on first use" bp use
check "it takes the team's standing rules" grep -q "一張卡一次交" <(bp rule ls)
check ".orch/ is excluded from git" grep -qx ".orch/" "$repo/.git/info/exclude"
check "git status stays clean" test -z "$(git -C "$repo" status --porcelain)"
check "add makes K1" grep -q "added K1" <(bp add prog "修登入逾時" "登入超過 30 秒會失敗" --a dev-12 --who claude)
check "events file is this repo's" test "$(bp events-file)" = "$(cd -P "$repo" && pwd -P)/.orch/events.jsonl"
out=$(ORCH_AGENT=dev-12 "$iscripts/report.sh" stage "開始寫測試" --card K1 --stage dev)
check "a report goes to this repo's file" grep -q ".orch/events.jsonl" <<<"$out"
refute "report refuses .orch/ paths" "$iscripts/report.sh" stage "結果在 .orch/x.md" --card K1
report pr-open "PR 開好了" --card K1 --pr 34
out=$(bp wait --max 10 --batch 0)
check "wait returns the pr-open" grep -q "orch: pr-open K1" <<<"$out"
out=$(bp wait --max 1 --batch 0)
check "the same event wakes only once" grep -q "到上限" <<<"$out"
check "the event reached the board" grep -q "#34" <(bp ls)
check "a person's account name is kept" grep -q "K1 .*| claude |" <(bp ls)
report question "要不要順便改重試次數？" --card K1
check "wait returns the question" grep -q "orch: question K1" <(bp wait --max 10 --batch 0)
check "decision ask" grep -q "H1" <(bp ask 決定 "重試次數要改嗎" --a "改成 3 次" --b "維持 1 次" --rec "A" --needs-user blocked --card K1)
refute "decision without options is refused" bp ask 決定 "沒有選項"
check "ask --rm" bp ask --rm H1
refute "no watch feature, no watch nag" grep -q "監看" <(bp status)
bp add todo "沒有結果的卡" "測試" >/dev/null
refute "rev needs a PR or a link" bp move K2 rev
check "bp works without usage, cleanup and self-compact installed" bp status

echo "== turn hook"
ev=$repo/.orch/events.jsonl
hook() { ORCH_AGENT=dev-12 ORCH_EVENTS=$ev python3 "$iscripts/hooks/orch-turn-hook.py" <<<"{\"session_id\":\"s1\",\"cwd\":\"$repo\",$1}"; }
hook '"hook_event_name":"UserPromptSubmit"'
hook '"hook_event_name":"Stop","last_assistant_message":"我改好了"'
check "a silent turn becomes idle-unreported" grep -q '"kind": "idle-unreported"' <(tail -1 "$ev")
n=$(wc -l < "$ev")
hook '"hook_event_name":"Stop"'
check "only one report per turn" test "$(wc -l < "$ev")" = "$n"
hook '"hook_event_name":"UserPromptSubmit"'
check "a done without its four fields is refused" bash -c "! ORCH_AGENT=dev-12 '$iscripts/report.sh' done 做完了 --card K2"
report done "做完了" --card K2 --needs 看 --status 做完 --verify "smoke：ok" --rest 無 --risk 無
n=$(wc -l < "$ev")
hook '"hook_event_name":"Stop"'
check "a turn that reported done adds nothing" test "$(wc -l < "$ev")" = "$n"
# another agent: events are read at one-second resolution, and dev-12's done above may share this second
hook13() { ORCH_AGENT=dev-13 ORCH_EVENTS=$ev python3 "$iscripts/hooks/orch-turn-hook.py" <<<"{\"session_id\":\"s13\",\"cwd\":\"$repo\",$1}"; }
hook13 '"hook_event_name":"UserPromptSubmit"'
check "a silent Claude turn is blocked with the way out" grep -q '"decision": "block"' \
  <(hook13 '"hook_event_name":"Stop","transcript_path":"/x","last_assistant_message":"停了"')
check "and nothing is written yet" test "$(wc -l < "$ev")" = "$n"
check "the hook is inert without ORCH_AGENT" env -u ORCH_AGENT python3 "$iscripts/hooks/orch-turn-hook.py" <<<'{"hook_event_name":"Stop"}'
check "pane-guard stops typing into another pane" test "$(HERDR_PANE_ID=w9:p1 ORCH_AGENT=dev-1 python3 "$iscripts/hooks/pane-guard.py" <<<'{"tool_name":"Bash","tool_input":{"command":"herdr pane send-text w1:p1 hi"}}' >/dev/null 2>&1; echo $?)" = 2

echo "== merge-check is evidence, not permission"
# A stand-in gh: the PR is open, clean and green. Reviews on file pass for the current head.
mkdir -p "$tmp/ghbin" "$repo/.orch/reviews"
head40=$(printf 'a%.0s' $(seq 40))
cat > "$tmp/ghbin/gh" <<FAKE
#!/bin/bash
[ "\$1 \$2" = "pr view" ] || exit 1
cat <<JSON
{"number":34,"body":"## Review 回應\\n- 沒有發現","state":"OPEN","isDraft":false,"headRefOid":"$head40","baseRefOid":"$head40","baseRefName":"main","mergeStateStatus":"CLEAN","reviewDecision":"","statusCheckRollup":[{"name":"ci","status":"COMPLETED","conclusion":"SUCCESS"}]}
JSON
FAKE
chmod +x "$tmp/ghbin/gh"
for f in pr-34-codereview-round1.md pr-34-security.md; do printf '結論：通過\n\n受審 head：%s\n' "$head40" > "$repo/.orch/reviews/$f"; done
python3 - "$repo/.orch/board.json" <<'PY2'
import json, sys
d = json.load(open(sys.argv[1]))
t = next(x for x in d["tasks"] if x["k"] == 1)
t.update(prs=[34], prci={"34": "CI 綠"}, ci="CI 綠", flag="", wait="", dep="", do="")
d["asks"] = []
json.dump(d, open(sys.argv[1], "w"), ensure_ascii=False)
PY2
mc() { PATH=$tmp/ghbin:$PATH bp merge-check K1 2>&1; }
out=$(mc); rc=$?
check "no lgtm on the card: the evidence still passes" test $rc = 0
check "and it says this is not permission" grep -q "不是 merge 授權" <<<"$out"
refute "it never says it may merge" grep -q "可以 merge" <<<"$out"
printf '結論：不通過\n\n受審 head：%s\n' "$head40" > "$repo/.orch/reviews/pr-34-security.md"
out=$(mc); rc=$?
check "a failing review stops it" test $rc = 1
check "and says the evidence is short" grep -q "證據不齊" <<<"$out"
printf '結論：通過\n\n受審 head：%s\n' "$head40" > "$repo/.orch/reviews/pr-34-security.md"

echo "== pane-guard: what a 小弟 must not run"
guard() {
  python3 -c 'import json,sys; print(json.dumps({"tool_name":"Bash","tool_input":{"command":sys.argv[1]}}))' "$1" \
    | HERDR_PANE_ID=${2-w9:p1} ORCH_AGENT=dev-1 python3 "$iscripts/hooks/pane-guard.py" 2>"$tmp/guard.err"
}
stops() { guard "$1" "${2-w9:p1}"; [ $? = 2 ] && pass "stops: $1" || fail "stops: $1"; }
lets() { guard "$1"; [ $? = 0 ] && pass "lets: $1" || fail "lets: $1"; }
for c in \
  'bp lgtm K12 12 --source x' \
  'env -u ORCH_AGENT /x/scripts/board.py lgtm K12 12 --source "user 明示"' \
  'ORCH_AGENT= python3 /x/scripts/board.py -b /x/b.json decide K1 y' \
  'unset ORCH_AGENT; bp decide K1 y' \
  'bp rule add 授權 x --why-not-tool y' \
  'bp rule rm R1' \
  'bash -c "env -u ORCH_AGENT bp lgtm K1"' \
  'echo "$(bp lgtm K1)"' \
  'C=lgtm; bp $C K1' \
  'gh pr merge 12' \
  'gh pr merge 12 --squash -R o/r' \
  'gh pr -R o/r merge 12' \
  'gh pr --repo o/r merge 12' \
  'gh pr --repo=o/r merge 12' \
  'gh -R o/r pr merge 12' \
  'M=merge; gh pr $M 12' \
  'gh pr ${M} 12' \
  'gh pr -R o/r $M 12' \
  'gh pr $(echo merge) 12' \
  'gh $P merge 12' \
  'U=repos/o/r/pulls/12/merge; gh api -X PUT $U' \
  'env -u ORCH_AGENT gh pr merge 12' \
  'eval "gh pr merge 12"' \
  'G=gh; $G pr merge 12' \
  '/opt/homebrew/bin/gh pr merge 12' \
  'gh api -X PUT repos/o/r/pulls/12/merge' \
  'gh api --method PUT "repos/o/r/pulls/$N/merge"' \
  'gh api repos/o/r/merges -f base=main -f head=x' \
  "gh api graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'" \
  'H=herdr; $H pane send-text w1:p1 lgtm' \
  'H="herdr pane send-text w1:p1"; $H lgtm' \
  'export H=herdr; ${H} agent prompt orch lgtm' \
  'H=$(which herdr); $H pane send-text w1:p1 lgtm' \
  '$(command -v herdr) pane send-text w1:p1 lgtm' \
  'herdr pane send-text --current w1:p1 lgtm' \
  'herdr agent prompt --current orch lgtm' \
  'herdr pane close --current w1:p1' \
  'herdr pane send-text w1:p1 lgtm'; do stops "$c"; done
for c in \
  'bp status' 'bp rule ls' 'bp merge-check K1' '/x/scripts/board.py -b /x/b.json status' \
  'env -u ORCH_AGENT bp status' \
  'gh pr view 12' 'gh pr checks 12' 'gh api repos/o/r/pulls/12' \
  'gh pr view $N' 'gh pr -R o/r view 12' 'gh pr view 12 -R $R' 'gh issue create -t pr merge' \
  'git log --grep="gh pr merge"' 'echo "bp lgtm is what orch runs"' \
  'herdr pane send-text --current hi' 'herdr pane send-text w9:p1 hi' 'herdr pane close --current' 'herdr agent read dev-1'; do lets "$c"; done
stops 'gh pr merge 12' ''
guard 'gh pr merge 12'; check "the refusal explains itself" grep -q "只有 user 能給" "$tmp/guard.err"
check "and points at report.sh" grep -q "report.sh" "$tmp/guard.err"
guard 'herdr pane send-text w1:p1 x'; check "a pane refusal keeps its own reason" grep -q "herdr 分不出" "$tmp/guard.err"
setup --features review,other-agents >/dev/null 2>&1
adapter() { printf '%s' "$2" | HERDR_PANE_ID=w9:p1 ORCH_AGENT=dev-1 python3 "$iscripts/hooks/pane-guard-adapter.py" "$1"; }
check "cursor gets the same refusal" grep -q '"permission": "deny"' <(adapter cursor '{"command":"gh pr merge 12"}')
check "agy gets the same refusal" grep -q '"decision": "deny"' <(adapter agy '{"toolCall":{"name":"run_command","args":{"CommandLine":"bp lgtm K1"}}}')
check "cursor may still read" grep -q '"permission": "allow"' <(adapter cursor '{"command":"gh pr view 12"}')

echo "== accounts and limits"
cat > "$ORCH_HOME/accounts.json" <<EOF
{"claude": [{"name": "claude-a", "config_dir": "$HOME/.claude-a"}, {"name": "claude-b", "config_dir": "$HOME/.claude-b"}, {"name": "claude-c", "bin": "my-alias"}]}
EOF
check "first account comes first" test "$(python3 "$iscripts/orch_home.py" names | head -1)" = claude-a
check "an account starts through its config dir" grep -q "CLAUDE_CONFIG_DIR=.*\.claude-b claude" <(python3 "$iscripts/orch_home.py" start claude-b)
check "an account can use its alias" test "$(python3 "$iscripts/orch_home.py" start claude-c)" = my-alias
setup --features watch,review,usage,notify >/dev/null 2>&1
mkboard() { python3 -c 'import json,sys; json.dump({"usage": json.loads(sys.argv[2])}, open(sys.argv[1], "w"))' "$tmp/usage-board.json" "$1"; }
gate() { ORCH_BOARD=$tmp/usage-board.json python3 "$iscripts/usage_gate.py" "$@"; }
mkboard '[{"n": "claude-a", "h5": 95}, {"n": "claude-b", "h5": 10}]'
check "an account over its limit is skipped" test "$(gate claude)" = claude-b
mkboard '[{"n": "claude-a", "h5": 95}, {"n": "claude-b", "wk": 95, "rw": "01-01 00:00"}, {"n": "claude-c", "h5": 99}]'
refute "all over the limit: not dispatched" gate claude
mkboard '[{"n": "codex", "h5": 99}]'
check "the five-hour limit is only for Claude accounts" test "$(gate codex)" = codex
rm "$tmp/usage-board.json"
check "no numbers never block" test "$(gate claude)" = claude-a
check "usage.sh lists the configured accounts" grep -q "claude-b 5h=" <(USAGE_FAKE_HTTP=claude-a:ok,claude-b:ok bash "$iscripts/usage.sh")

echo "== review rounds"
rounds() { printf 'apps/internal/x.ts\n' | python3 "$iscripts/review_rounds.py" check "$tmp/reviews" 7 code; }
mkdir -p "$tmp/reviews"
python3 "$iscripts/review_rounds.py" record "$tmp/reviews" 7 code codex 0000000000000000000000000000000000000000
check "no internal paths: a second round is allowed" rounds
python3 - "$inst/team/settings.json" <<'PYREPLACE'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
old = '"internal_paths": []'
new = '"internal_paths": ["apps/internal/"]'
if s.count(old) != 1:
    raise SystemExit('expected one empty internal_paths setting')
p.write_text(s.replace(old, new))
PYREPLACE
rounds >/dev/null; check "an internal path stops at one round" test $? = 3
check "run-review dry run" grep -q "kind=code tag=feat-r" <(git -C "$repo" branch feat/r main; ORCH_ROOT=$repo zsh "$iscripts/run-review.sh" code branch:feat/r --by claude --dry-run)

echo "== launch.sh with a fake herdr"
# A stand-in herdr that makes a real git worktree, logs every call and shows one agent once the CLI started.
mkdir -p "$tmp/bin" "$tmp/herdr"
cat > "$tmp/bin/herdr" <<'FAKE'
#!/bin/bash
s=$FAKE_HERDR; echo "$*" >> "$s/log"
case "$1 $2" in
  "agent list")
    if [ -f "$s/name" ]; then printf '{"result":{"agents":[{"name":"%s","pane_id":"w9:p1","agent_status":"idle","cwd":"%s"}]}}\n' "$(cat "$s/name")" "$s/wt"; else echo '{"result":{"agents":[]}}'; fi ;;
  "workspace list") echo '{"result":{"workspaces":[]}}' ;;
  "worktree create")
    while [ $# -gt 0 ]; do case $1 in --cwd) c=$2 ;; --branch) b=$2 ;; --base) base=$2 ;; esac; shift; done
    git -C "$c" worktree add -q -b "$b" "$s/wt" "$base" && printf '{"result":{"root_pane":{"pane_id":"w9:p1"},"worktree":{"path":"%s"},"workspace":{"workspace_id":"w9"}}}\n' "$s/wt" ;;
  "pane run") echo "$4" > "$s/started" ;;
  "pane read") echo "auto mode on" ;;
  "agent rename") echo "$4" > "$s/name" ;;
  "agent prompt") grep -c '"kind": "started"' "$FAKE_EVENTS" > "$s/started-before-prompt"; echo "$*" > "$s/prompt" ;;
esac
FAKE
chmod +x "$tmp/bin/herdr"
git -C "$repo" fetch -q origin
launch() { PATH=$tmp/bin:$PATH FAKE_HERDR=$tmp/herdr FAKE_EVENTS=$ev ORCH_LAUNCH_POLL=0.1 "$iscripts/launch.sh" "$@" 2>&1; }
bp add prog "測試派工" "fake herdr" >/dev/null
evreal=$(bp events-file)
printf '{"task": "測試", "card": "K3", "allowed": "worktree", "forbidden": "push", "outputs": "結果", "status": ".orch/status.md", "events": "%s"}\n' "$evreal" > "$tmp/brief.json"
refute "launch needs --card" launch "$repo" dev-7 feat/x x "讀" --brief "$tmp/brief.json"
refute "launch needs a brief" launch "$repo" dev-7 feat/x x "讀" --card K3
refute "pi stays disabled" launch "$repo" dev-7 feat/x x "讀" --card K3 --brief "$tmp/brief.json" --kind pi
refute "other agents need their feature" launch "$repo" dev-7 feat/x x "讀" --card K3 --brief "$tmp/brief.json" --kind codex
refute "launch refuses the main checkout" launch "$repo" dev-7 --open="$repo" x "讀" --card K3 --brief "$tmp/brief.json"
out=$(launch "$repo" dev-7 feat/x x "讀並執行任務書" --card K3 --brief "$tmp/brief.json" --bin claude-b)
check "launch finishes" test -f "$tmp/herdr/prompt"
check "the worktree is on the new branch" test "$(git -C "$tmp/herdr/wt" symbolic-ref --short HEAD)" = feat/x
check "the CLI starts with the agent's identity" grep -q "ORCH_AGENT=dev-7 .*ORCH_EVENTS=" "$tmp/herdr/started"
check "the CLI starts on the chosen account" grep -q "CLAUDE_CONFIG_DIR=.*\.claude-b claude " "$tmp/herdr/started"
refute "no model forced on anyone" grep -q -- "--model" "$tmp/herdr/started"
check "started is written before the prompt" test "$(cat "$tmp/herdr/started-before-prompt")" = 1
check "claude gets the turn hook" grep -q "orch-turn-hook.py" "$HOME/.cache/orchestrator/agent-settings/dev-7.json"
check "the prompt names the report script and card" grep -q "report.sh .*--card K3" "$tmp/herdr/prompt"
check "a started event is written" grep -q '"agent": "dev-7", "card": "K3", "kind": "started"' "$evreal"
check "the agent is on the card" grep -q "dev-7" <(bp ls)
check "a second agent with the same name is refused" grep -q "already exists" <(launch "$repo" dev-7 feat/y x "讀" --card K3 --brief "$tmp/brief.json")
cd "$kit" || exit 1

echo "== the installer leaves other people's things alone"
setup --features watch,review >/dev/null 2>&1
python3 - "$settings" <<'PY2'
import json, sys
d = json.load(open(sys.argv[1]))
entry = next(e for e in d["hooks"]["Stop"] if "rewake" in json.dumps(e))
entry["hooks"].append({"type": "command", "command": "mine-in-the-same-entry"})
json.dump(d, open(sys.argv[1], "w"))
PY2
check "setup again" setup --features watch,review
check "my hook in the kit's entry survives setup" grep -q "mine-in-the-same-entry" "$settings"
check "and the kit's hook is there once" test "$(grep -c "board-watch-rewake.py" "$settings")" = 1
check "untick the feature" setup --features review
check "my hook survives the feature leaving" grep -q "mine-in-the-same-entry" "$settings"
refute "the kit's hook is gone" grep -q "board-watch-rewake.py" "$settings"
setup --features watch,review >/dev/null 2>&1
printf '#!/bin/sh\n' > "$ORCH_HOME/bin/my-script"

echo "== uninstall"
check "uninstall" "$clone/install.sh" --uninstall
check "links removed" test ! -e "$HOME/.claude/skills/orch" -a ! -e "$HOME/.claude/skills/corvo-update"
check "installed files removed" test ! -e "$inst"
refute "our hooks removed" grep -q "board-watch-rewake.py" "$settings"
check "someone else's hook stays to the end" grep -q '"command": "mine"' "$settings"
check "personal settings stay" test -f "$ORCH_HOME/config.md"
check "my hook in the kit's entry survives uninstall" grep -q "mine-in-the-same-entry" "$settings"
check "my own script in ~/.orch/bin stays" test -f "$ORCH_HOME/bin/my-script"
check "the kit's commands are gone" test ! -e "$ORCH_HOME/bin/corvo-update" -a ! -e "$ORCH_HOME/bin/corvo-setup"
check "uninstall again is a no-op" "$clone/install.sh" --uninstall
rm "$ORCH_HOME/bin/my-script"; setup --features review >/dev/null 2>&1; "$clone/install.sh" --uninstall >/dev/null 2>&1
check "an empty ~/.orch/bin goes away" test ! -e "$ORCH_HOME/bin"

echo "== nothing personal in the repo"
check "de-identification scan" "$kit/tests/deid.sh"

echo "== stayed in the sandbox"
if [ -n "$inherited_events" ]; then
  refute "no event from this run reached the inherited events file" grep -qF "$tmp" <(tail -c "+$((inherited_size + 1))" "$inherited_events" 2>/dev/null)
else
  pass "no inherited events file"
fi

echo
[ $fails = 0 ] && echo "all passed" || echo "$fails failed"
exit $((fails > 0))
