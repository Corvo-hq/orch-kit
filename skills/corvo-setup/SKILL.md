---
name: corvo-setup
description: Choose which orch features to install on this machine (board watch, hooks, review flow, live board, self-compact and so on). Installs only what is picked. Run /corvo-setup to pick again.
disable-model-invocation: true
---

# /corvo-setup

Talk in the user's language, short and plain. The command is `"${ORCH_HOME:-$HOME/.orch}/bin/corvo-setup"`.

1. Run it with `--list`: every feature with its state and what it does.
2. Ask with AskUserQuestion, multiSelect, at most 4 options per question, already-installed ones marked. `core` is always
   installed; do not offer it. Say in one line what each costs when it matters: `usage` reads local login credentials,
   `other-agents` runs cursor and agy without permission prompts, `live` needs a Cloudflare tunnel.
3. Run it with `--features <comma list of everything picked>`. Unpicked features that were installed get removed.
4. Pass on what it prints under 「還沒啟動」 as the user's next steps. Do not do those steps yourself: they involve
   credentials and outside services. Never ask the user to paste a webhook or key into the chat.
