#!/bin/zsh
# usage: run-review.sh <security|code|simplify> <pr-number | branch:<name>> [round] [--by codex|claude|auto] [--verify] [--dry-run]
# One entry point for the independent reviews. Each run is a fresh headless session of the chosen agent with read-only
# tools, never the author's context. --by auto (default) rotates codex / claude by (PR number + round) so that a
# PR's reviews come from different models; pass --by to choose. Simplify is normally done by the implementer (Claude: /simplify); use `simplify` here as
# a stand-in for an agent that has no /simplify, or for a second pair of eyes.
# Output (.orch/reviews): security -> pr-<tag>-security.md ; code -> pr-<tag>-codereview-round<R>.md ;
# simplify -> pr-<tag>-simplify-round<R>.md. First line is the conclusion; the last line names the reviewer.
# <tag> = the PR number, or the branch name with / replaced by -.
# Round limit: review_rounds.py stops security and code at the limit (internal 1, customer-visible 2) with exit 3; the
# limit is the decision, nothing goes to the user. --verify only checks earlier findings were fixed and uses no round.
# It prints the first line of the report (the conclusion) so nobody has to read the end of the file for it.
# Run it from any checkout of the repo: reviews live in the main checkout's .orch/reviews (ORCH_ROOT overrides).
skill_scripts=${0:A:h}
root=${ORCH_ROOT:-$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)}
root=${root%/.git}
cd "$root" || exit 1
mkdir -p .orch/reviews
review_config() {
  python3 -c 'import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); import orch_home, pathlib; a = orch_home.review_account(); print(pathlib.Path(next(r for r in orch_home.accounts() if r["name"] == a).get("config_dir") or "~/.claude").expanduser())' "$skill_scripts"
}
kind=$1 arg=$2 round=0 by=auto dry=0 verify=0
rounds_py=$skill_scripts/review_rounds.py
[ -z "$kind" ] || [ -z "$arg" ] && { sed -n '2,12p' $0; exit 2; }
shift 2
while (( $# )); do
  case $1 in
    --by) by=$2; shift ;;
    --by=*) by=${1#--by=} ;;
    --dry-run) dry=1 ;;
    --verify) verify=1 ;;
    [0-9]*) round=$1 ;;
    *) echo "unknown arg $1"; exit 2 ;;
  esac
  shift
done
case $kind in security|code|simplify) ;; *) echo "kind must be security|code|simplify"; exit 2 ;; esac
if [[ $arg == branch:* ]]; then
  br=${arg#branch:}; tag=${br//\//-}; ref=$br
  git rev-parse -q --verify $ref >/dev/null || { echo "no such branch $br"; exit 2; }
  title="branch $br"; body=$(git log origin/main..$ref --format='- %s' | head -20); num=0
else
  tag=$arg; num=$arg; ref=refs/tmp/rv-$kind-$arg
  # The ref is only read to write the diff below. Drop it on every exit, including dry runs, errors and Ctrl-C or a
  # killed caller, so these refs don't pile up in `git log --all`.
  trap 'git update-ref -d $ref 2>/dev/null' EXIT
  trap 'exit 130' INT TERM HUP
  git update-ref -d $ref 2>/dev/null; git fetch -q origin pull/$arg/head:$ref 2>/dev/null || { echo "cannot fetch PR $arg"; exit 2; }
  title=$(gh pr view $arg --json title -q .title); body=$(gh pr view $arg --json body -q .body | head -40)
fi
if [[ $kind != simplify ]]; then
  [[ $arg == branch:* ]] && changed= || changed=$(gh pr diff $arg --name-only 2>/dev/null)
  flag=(); (( verify )) && flag=(--verify)
  allowed=$(print -r -- "$changed" | python3 "$rounds_py" check .orch/reviews "$tag" "$kind" $flag)
  rc=$?
  (( rc == 3 )) && { print -r -- "$allowed"; exit 3; }
  (( rc == 0 )) && (( round == 0 )) && round=$allowed
fi
(( round == 0 )) && round=1
if [ $by = auto ]; then
  agents=(codex claude)
  # 額度用完時，在 ~/.cache/orchestrator/<名字>-off-until 寫一個 epoch 秒數，到期前 auto 不輪這個審查者（codex、claude 各一個檔）
  now=$(date +%s)
  [ "$(cat ~/.cache/orchestrator/codex-off-until 2>/dev/null || echo 0)" -gt "$now" ] && agents=(${agents:#codex})
  [ "$(cat ~/.cache/orchestrator/claude-off-until 2>/dev/null || echo 0)" -gt "$now" ] && agents=(${agents:#claude})
  by=${agents[$(( (num + round) % ${#agents[@]} + 1 ))]}
fi
case $kind in
  security) out=pr-$tag-security.md ;;
  code) out=pr-$tag-codereview-round$round.md ;;
  simplify) out=pr-$tag-simplify-round$round.md ;;
esac
out=.orch/reviews/$out
diff_file=.orch/reviews/pr-$tag-$kind-round$round-$$.diff
case $kind in
security) task="獨立的 security reviewer，審這個 repo 的變更：$title。依這份清單逐項審：授權／權限（workspace 邊界、成員角色）、密鑰或個資外流（log、錯誤訊息、頻道訊息）、注入（SQL、prompt、命令、XSS）、SSRF／開放重導、CSRF、輸入驗證、新依賴或版本升級的風險、migration 是否向前相容、錯誤處理是否吞掉失敗、測試有沒有覆蓋安全相關行為。" ;;
code) task="獨立的 code reviewer（第 $round 輪；你沒有看過作者的推理，不要替作者找藉口），審這個 repo 的變更：$title。像審一個要上 prod 的 PR 一樣嚴，逐項審：正確性與邊界條件、競態與並行、錯誤處理（有沒有吞掉失敗、回假成功）、與既有程式與慣例的相容、型別與 API 契約、測試是不是真的斷言要保護的行為（不是只跑過）與漏掉的情境、效能與資源（無上限的迴圈／查詢／記憶體）、可讀性與不必要的複雜度、文件與規則（repo 的 AGENTS.md、.agents/rules）是否要同步。新增的註解照 .agents/rules/coding-standards.md › Comments：只准一行寫外部限制或程式看不出的原因；重述名稱的 docstring、檔頭說明、歷史或 K／issue 編號，每處列一行「低」並建議刪掉（不影響結論）。不要審安全（另有人審），不要審格式。" ;;
simplify) task="獨立的 simplify reviewer（第 $round 輪），看這個 repo 的變更：$title。只找可以更簡單的地方，不找 bug 也不審安全：重複的邏輯或常數（repo 裡已有可重用的函式或型別就指出它在哪）、可刪掉的程式與沒人用的 export、不必要的抽象或多一層包裝、可以更小的做法、不需要的複製或多次迴圈／查詢、與 repo 慣例不一致的寫法、層次放錯的地方。每項寫檔案:行、現在怎麼寫、建議怎麼簡化、為什麼不會改變行為。" ;;
esac
verdict="第一行固定寫「結論：通過」或「結論：有疑慮」或「結論：不通過」"
[ $kind = simplify ] && verdict="第一行固定寫「結論：通過」或「結論：有可簡化處」"
(( verify )) && task="$task 這次只驗上一輪提出的發現有沒有修好，以及修法有沒有弄壞相鄰行為，不找新問題；上一輪報告在 ${out}（會先改名成 ${out%.md}.prev.md）。"
prompt="只讀、不要改任何檔案。你是$task 說明：$body
變更的 diff 在檔案 $diff_file（用讀檔工具讀；需要上下文再讀 repo 內的檔案與測試）。
用白話繁體中文輸出，$verdict，接著 3 行內原因。再列發現：每項寫嚴重度（高／中／低）、檔案:行、問題、什麼情況會壞、建議。沒有發現就寫「沒有發現」，不要為了有東西寫而硬湊。不確定的明講，不要編。總長 50 行內。
鐵律：禁止過度設計與過度安全。只有真的會外洩密鑰或資料、跨 workspace、越權、毀資料或還原失效，才算高／中、才能讓結論變成有疑慮或不通過；危害極低、要刻意構造才會發生的情境最多列一行「低」，結論仍寫通過。不要建議新增 env 開關、dry-run、feature flag 或更多檢查層。"
if (( dry )); then echo "kind=$kind tag=$tag round=$round by=$by out=$out"; exit 0; fi
git fetch -q origin main || { echo "cannot fetch main"; exit 1; }
review_head=$(git rev-parse --verify "$ref^{commit}") || exit 1
review_base=$(git rev-parse --verify 'origin/main^{commit}') || exit 1
git diff "$review_base...$review_head" -- . ':!pnpm-lock.yaml' ':!*.lock' > "$diff_file" || exit 1
[[ $arg == branch:* ]] || git update-ref -d $ref
if (( verify )) && [ -f $out ]; then mv -f $out ${out%.md}.prev.md; else rm -f $out; fi
err=${out%.md}.err
case $by in
  codex) codex exec -s read-only --ephemeral --color never -o $out "$prompt" >/dev/null 2>$err ;;
  # 去掉 HERDR_PANE_ID 免得 orch 的 stop hook 在子程序觸發
  claude) env -u HERDR_PANE_ID ORCH_HEADLESS=1 CLAUDE_CONFIG_DIR="$(review_config)" claude -p --effort xhigh --tools "Read,Grep,Glob" --no-session-persistence "$prompt" > $out 2>$err ;;
  *) echo "unknown reviewer $by (codex|claude|auto)"; exit 2 ;;
esac
review_rc=$?
(( review_rc == 0 )) && [ -s $out ] || { echo "FAILED $tag by $by (exit $review_rc or no review written; see ${err})"; exit 1; }
print -r -- "
受審 head：$review_head
受審 base：$review_base
（審查者：$by；$(date '+%m-%d %H:%M')）" >> $out
[[ $kind == simplify ]] || python3 "$rounds_py" record .orch/reviews "$tag" "$kind" "$by" "$review_head" $flag
echo "done $out by $by"
sed -n 1p $out
