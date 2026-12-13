---
name: corvo-update
description: Compare the installed orch features with the newest kit, list what is new, changed or not started and what starting it takes, then apply what the user picks. Run /corvo-update.
disable-model-invocation: true
---

# /corvo-update

Talk in the user's language, short and plain. The command is `"${ORCH_HOME:-$HOME/.orch}/bin/corvo-update"`.

1. Run it with `--list`. It pulls the kit and prints four groups: 新增的功能, 有變更, 裝了但尚未啟動, 當初沒勾的.
2. Nothing listed: say it is up to date and stop.
3. Otherwise summarize each group in plain words and ask with AskUserQuestion which to apply (multiSelect, at most 4
   options per question). Nothing gets applied before the user picks.
4. Run it with `--apply <comma list>`. Pass on what it prints after 「套用後」 and 「要做」. Those are the user's steps:
   do not run them yourself, and never ask the user to paste a webhook or key into the chat.
