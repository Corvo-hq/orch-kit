---
name: orch-reset
description: Set up or redo your orch personal settings (who you are, your 小弟, repo rules, review level, what orch must ask first, how it reports) with a few short questions. Run /orch-reset for everything, or /orch-reset <me|agents|repo|review|rules|board> for one part.
argument-hint: "[me|agents|repo|review|rules|board]"
disable-model-invocation: true
---

# /orch-reset

Write the user's personal orch settings (layer 3) by asking a few short questions. Talk in the user's language, plain
and short. Scripts: `${CLAUDE_SKILL_DIR}/../orch/scripts/` (below `scripts/`). Personal file: `~/.orch/config.md`
(`$ORCH_HOME/config.md` when that is set). Format: `${CLAUDE_SKILL_DIR}/../orch/templates/config.md`.

Part to redo: `$ARGUMENTS` (empty = everything; `rules` covers ask-first items and standing authorizations).

## Steps

1. **Check the machine**: run `scripts/doctor.sh`. Pass on each ✗ line in plain words with its fix. Missing herdr or
   gh blocks dispatching but not this setup: continue, and say so.
2. **Read what exists**: `scripts/config.sh show`. Remember which rules come from 〔預設〕 and 〔團隊〕 so you don't ask
   what is already decided; ask only where the user may want something different.
   - A personal file exists and no part was named: ask once whether to start over (the old file is kept as
     `config.md.bak-<YYYYMMDD-HHMM>`) or redo only some parts.
   - A part was named: ask only that part's questions, rewrite only that `## <part>` section, keep the rest unchanged.
3. **Ask** with AskUserQuestion, at most 4 questions per call, options first with a recommended one; free text goes
   through "Other". The whole setup is about 10 questions. Skip any question the team layer already decides, and say
   so in one line. For each part:
   - **me**: what to call them; reply language; style (短、白話、先講結論 / 詳細).
   - **agents**: from doctor's list, which tools are 小弟 and what each does (開發 / review / 研究); the start command
     (a shell alias is fine; launch.sh starts Claude with `--permission-mode auto`, and a 小弟 which must ask for every
     permission will sit waiting; more than one Claude account goes in `~/.orch/accounts.json`, see the README); model (or 預設); usage rule (到 X% 停手回報 / 用完換下一個 / 不限).
     Dispatch order when more than one can do the same job.
   - **repo**: branch naming; PR title format; PR body language; who merges (我說 merge，orch 才 merge / 我自己
     merge); CI must be green; the pre-push command (or 照 repo 的 AGENTS.md).
   - **review**: 只開發 / 開發＋review (recommended) / 開發＋review＋security. One line on what each means (see
     `templates/BRIEF.md`).
   - **rules**: extra things orch must ask first (multiSelect: 部署、動 prod、對外訊息、刪除、在 GitHub 留言、開 issue,
     plus "Other"; the safety floor stays whatever they pick). Standing authorizations: default none; if they name
     one, it must be one specific action (e.g. "可以直接 push 到自己的 feature branch"), never secrets.
   - **board**: how often orch speaks up (只講要我決定或要我看的 / 每換一個階段都講).
4. **Write** `~/.orch/config.md` in the template's format: all six `## <part>` headings, `updated:` today, only what
   differs from layers 1–2 (write 照預設 or 照團隊 otherwise). No secrets, tokens, or emails.
5. **Check**: `scripts/config.sh check`. Fix the file until it prints ok.
6. **Read back** a summary of the merged rules, about 10 lines, each tagged 〔預設〕〔團隊〕〔個人〕. Call out:
   - 「你的設定蓋過了團隊規則：…」 for each personal rule that replaces a team rule;
   - 「團隊必守，你的設定不會生效：…」 for each clash with a team [必守] item;
   - 「⚠ 放寬了安全底線：…」 for each standing authorization.
   Ask "對嗎？" and fix what they correct. End with one line on what to say next, e.g. 「幫我派 #12 和 #15」.
