# orch

**English** | [繁體中文](docs/zh-TW/README.md)

![orch: hand the work to a crew of AI agents, keep the decisions for yourself](assets/banner/banner-light.png)

orch turns one Claude Code session into an orchestrator. It hands GitHub issues, PRs and research errands to several
agents that work in parallel, each in its own git worktree and branch, inside a terminal multiplexer
([herdr](https://herdr.dev)). It keeps a live kanban that the agents' own reports move along. orch itself only assigns,
decides and talks with you; reading code, long commands and repo work go to an agent. You answer questions, look at PRs
and decide what gets merged.

You pick the features you want with `corvo-setup`; anything you leave out is not installed.

## Why

With three or four Claude windows open at once you soon lose track of which one is where, which one is stuck waiting
for you, and which one quietly stopped. orch keeps track for you:

- One card per piece of work (K1, K2, ...). When an agent moves to its next stage, its card moves with it.
- orch waits in the background and wakes up only when an agent finishes, opens a PR, gets stuck, or stops without a word.
- A decision it needs from you comes as "option A does this / option B does that / I suggest", so you answer with one letter.
- By its rules it never merges, deploys or sends anything outside on its own; it asks first. How much the rules and
  hooks can actually stop is spelled out in [Safety boundary](#safety-boundary).

## Requirements

Only tried on macOS so far.

- [Claude Code](https://claude.com/claude-code)
- [herdr](https://herdr.dev) (required): every agent runs in its own herdr pane. `brew install herdr`
- `gh` (logged in with `gh auth login`), `git`, `python3` 3.11 or newer (the rule loader uses `tomllib`), `jq`, `zsh`
- **Branch protection on every repo you use orch with**: main requires a PR and a review, no direct pushes. Agents use
  your `gh` login; without branch protection, an agent led astray by a prompt injection that gets around a hook could
  merge on its own.
- Optional: `codex`, `cursor-agent` and `agy` can be agents too (feature `other-agents`).

You do not have to check this list yourself: setup ends with `doctor.sh`, which says in plain words what is missing and
how to install it.

## Install

```sh
git clone <this repo's URL> orch
cd orch && ./corvo-setup
```

`corvo-setup` lists the features for you to tick, copies the chosen ones to `~/.orch/install`, and links the skills
(`orch`, `orch-reset`, `corvo-setup`, `corvo-update`) into `${CLAUDE_CONFIG_DIR:-~/.claude}/skills/`. Your choice is
stored in `~/.orch/setup.json`.

- Non-interactive: `./corvo-setup --features watch,hooks,review`, or `--all` for everything. `--list` shows what is installed.
- Run it again to change your choice: features you untick are removed.
- It never replaces a file or folder in `skills/` that the kit did not create; it stops and tells you instead.
- Hooks are added to `settings.json` of every account it has been run under. Only the kit's own hook entries are added or
  removed, other hooks stay, and the file is backed up next to itself (`settings.json.bak-orch-<time>`) before any change.
- When `~/.orch/accounts.json` does not exist yet, it writes one with the current account.
- It also writes `~/.orch/bin/corvo-setup` and `~/.orch/bin/corvo-update`.

Then open herdr, start Claude Code inside it, and type `/orch-reset`.

`./install.sh` does the same as `./corvo-setup`; `./install.sh --update` is `./corvo-update`. To remove everything run
`./install.sh --uninstall`: it removes the skill links, the kit's hooks, `~/.orch/install`, `~/.orch/bin/corvo-*` and
`setup.json`. Your own settings in `~/.orch` (such as `config.md`) stay.

### More than one Claude account

Run `corvo-setup` once per account with `CLAUDE_CONFIG_DIR` set, and list the accounts in `~/.orch/accounts.json`. The
order is the dispatch order:

```json
{"claude": [{"name": "claude", "config_dir": "~/.claude"},
            {"name": "claude-work", "config_dir": "~/.claude-work"}],
 "review_account": "claude-work"}
```

## Features

| Feature | Default | What it does | What you still do after installing |
| --- | --- | --- | --- |
| `core` | always | Board, reports, launching agents, the rule layers, `/orch-reset` | nothing |
| `watch` | on | Background sync of events, PRs and agent state; wakes orch only when something needs it. Without it, use `bp wait` | nothing, the hooks are wired for you |
| `hooks` | on | Brings the rules and board back at session start and after compaction, points out relevant rules before commands, blocks `sleep` and `pkill` | nothing, the hooks are wired for you |
| `herdr-watch` | on | herdr pushes an agent getting stuck or leaving straight to orch. Without it, orch polls every 60 seconds | install herdr |
| `review` | on | `run-review.sh` runs independent code and security reviews, a review-round limit, and the PR gate before merge | `gh auth login` |
| `self-compact` | on | orch compacts its own context in a quiet moment when it is nearly full | agree once: `self-compact.sh --approve` |
| `cleanup` | on | After a card is Done, removes merged, clean worktrees and local branches; leaves anything it is unsure of | nothing |
| `usage` | off | Reads each account's usage for the board; `launch.sh` stops dispatching over the limit. It reads the local login credentials to ask for usage, but never prints them | list your accounts in `accounts.json` |
| `notify` | off | Sends a Discord card when you are away and something can only wait for you | save the webhook to a file |
| `other-agents` | off | codex, cursor and agy as agents, wired to pane-guard. cursor and agy run in a mode that skips permission prompts | hook codex's notify up (see `skills/orch/scripts/hooks/README.md`) |
| `live` | off | A live board to read on your phone: a small service on the laptop, read through a Cloudflare Tunnel and a claude.ai connector | follow [live/README.md](live/README.md) |

The features and the files each one installs are listed in `features.json`. pi is disabled: `launch.sh` refuses it.

## Update

`git pull` does not touch what is installed. To update, run `/corvo-update` in Claude Code, or `~/.orch/bin/corvo-update`
(`./corvo-update` from the clone).

It first runs `git pull --ff-only` in the clone (skip with `--no-pull`), then compares file contents with what is
installed and reports features that are new, changed, installed but not started, or not picked. Nothing is applied until
you choose: `--list` only reports, `--apply a,b` applies those, `--all` applies everything.

- "Changed" is decided by file hashes, so nobody has to remember to bump a version.
- Updating any feature brings `core` along when `core` changed, because the other scripts are built against it.
- An installed file you edited by hand is copied to `~/.orch/archive/local-edits-<time>/` before it is replaced.
- "Not started" is checked for real: a feature whose hook was removed shows up there, and choosing it wires the hook
  back. Steps that need a login or a secret are only described; the kit never does them for you.

## Configuration

Everything personal lives in `${ORCH_HOME:-~/.orch}`, outside the repo. No secrets go in these files.

| File | Written by | Holds |
| --- | --- | --- |
| `accounts.json` | `corvo-setup` writes a default; you edit it | Claude accounts in dispatch order; optional `review_account`, `primary`, `forbid_dispatch`, `usage_rules`, aliases, retired tools |
| `settings.json` | you, all optional | `models` (launch.sh's default `--model` per kind), `dispatch_models`, `brand` (notification author, board title), `credential_dirs` (folders whose file names, never contents, are listed at session start), `archive_dir`, `adapters` |
| `rules.toml` | you, optional | Your personal rule layer (see [Rules](#rules)) |
| `config.md` | `/orch-reset`, or by hand | Your answers from `/orch-reset`: who you are, your agents, repo rules, review level, what orch must ask first, how it reports |
| `setup.json` | `corvo-setup`, `corvo-update` | Which features are installed, and from which clone |

Every key is explained at the top of `skills/orch/scripts/orch_home.py`. Running straight from a clone with no
`setup.json` counts every feature as installed, so tests and developers see the whole kit.

Team values live in `${ORCH_TEAM:-<kit>/team}/settings.json`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `prod_operators` | empty | Who may do prod work by hand. Empty means ask every time |
| `internal_paths` | empty | Paths of internal services (for example `apps/internal/`). A PR that only touches these gets 1 code and 1 security review round; anything else counts as customer-visible and gets at most 2 of each |
| `auto_merge_internal` | false | Whether such a PR may merge after review without an lgtm |
| `review.rounds` | | Overrides the two round limits above |
| `orphan_patterns` | | `[[name, regex], ...]`: the team's own leftover test processes, added to the read-only orphan list `bp tick` reports |

Environment variables:

- `ORCH_HOME`: where the personal files and the install live (default `~/.orch`).
- `ORCH_TEAM`: the team folder holding `settings.json` and `rules.toml` (default `team/` in the kit). Point it at another
  folder to use a different team's settings without forking.
- `ORCH_TEAM_RULES`: the team's `rules.md` that `config.sh show` prints (default `team/rules.md` in the kit).
- `CLAUDE_CONFIG_DIR`: which Claude account `corvo-setup` and `corvo-update` wire up.

## Rules

orch reads three layers, low to high. A later layer wins, with two exceptions it cannot override:

| Layer | Prose (`config.sh show`) | Structured entries (`orch rules resolve`) | Written by |
| --- | --- | --- | --- |
| 1 default | `skills/orch/defaults.md` | `skills/orch/policy/defaults.toml` | this kit, the same everywhere |
| 2 team | `team/rules.md` | `${ORCH_TEAM:-<kit>/team}/rules.toml` | the team, through PRs |
| 3 personal | `~/.orch/config.md` | `${ORCH_HOME:-~/.orch}/rules.toml` | you |

- **`lock = "floor"`**: the safety floor (no committing secrets, no merging or deploying on its own, ask before acting
  outside, ...). Only the default layer may declare it; no team or personal entry can change or delete it. Its text is
  fingerprinted in `skills/orch/policy/floor.json`. A team `[[standing_auth]]` may relax a floor entry marked
  `relax = "standing-auth"`, and is always printed with a ⚠; a floor marked `relax = "never"` cannot be relaxed.
- **`lock = "required"`**: a team entry a personal override cannot change. orch follows the team rule and says which
  personal rule did not apply.

The rules are being moved from Markdown into structured TOML entries. For now the new command is read-only: it merges,
prints and reconciles, and `config.sh show` and the board's `bp rule ls` work as before.

```sh
./orch rules resolve                 # every merged rule, the layer it came from, and a two-line reconciliation
./orch rules resolve --check         # the same; exits non-zero on any problem
./orch rules resolve --board-rules   # in the board's `bp rule ls` format
```

`--check` fails on a missing or changed floor, an override of a floor, a duplicate or unknown id, a refused
`standing_auth`, or an `enforced` name whose test file is missing. The format and the merge order are in
[docs/rules.md](docs/rules.md) (Chinese).

orch never edits the team rules itself. When you keep correcting it on the same process point, it offers to write a
proposal to `~/.orch/proposals/`; you open the PR, and the team's maintainer merges it. To see how far a personal setup
can go, read [examples/senior-config.md](examples/senior-config.md); a team rules template is in
[examples/team-rules.md](examples/team-rules.md).

## Safety boundary

**The hooks are best effort, not a real boundary.** Agents and orch run as the same Unix user with the same `gh` login,
and can read and write the same files.

- `pane-guard` stops an agent from typing into or closing someone else's pane, running `bp lgtm`, `decide` or `rule`,
  and running `gh pr merge` or a merge through `gh api`. It also sees through common tricks such as `env -u ORCH_AGENT`,
  `bash -c` and `H=herdr; $H ...`.
- It cannot stop a script written to a file and then run, a direct connection to GitHub or the herdr socket, or a
  direct edit of the board file. cursor and agy agents also skip permission prompts.
- So lgtm, decisions, rules and review reports on the board are local records only. `bp merge-check` only checks the
  evidence; passing it does not mean a merge is allowed. Permission is you saying so in the conversation.
- What really stops a merge is GitHub branch protection, outside the machine. That is why it is a requirement.

## Using it

The first `/orch-reset` takes about three minutes and ten questions. It checks the tools on your machine, asks in six
parts (`me`, `agents`, `repo`, `review`, `rules`, `board`), skips anything the team has already decided, writes your
answers to `~/.orch/config.md`, and reads back a summary with each rule tagged by the layer it came from. To redo one
part later: `/orch-reset agents`, `/orch-reset rules`, and so on.

A day with orch looks like this:

```
you:  You're orch. Dispatch #12 and #15; #15 is more urgent.
orch: Opened two cards. K1 (#12 login timeout) goes to dev-12, K2 (#15 export missing a column) to dev-15,
      each in its own worktree.
      ... (you do something else)
orch: K2's PR #48 is open and CI is green, waiting for you.
      K1 needs a decision. H1: change the retry count?
        A: raise it to 3, fewer failures but a bit slower
        B: keep 1
        I suggest A
you:  A. Merge #48.
orch: Replied to dev-12. #48 merged, K2 done.
```

Say "board" for a text version of the whole board. More walkthroughs are in [docs/use-cases.md](docs/use-cases.md)
(Chinese).

## Layout

| Path | What is there |
| --- | --- |
| `skills/orch/SKILL.md`, `defaults.md` | The orch skill and the default rule layer in prose |
| `skills/orch/scripts/` | The scripts: `bp` / `board.py` (board CLI), `report.sh` (agents report), `launch.sh` (start an agent), `config.sh`, `doctor.sh`, `rules.py`, gates, `hooks/` |
| `skills/orch/core/board/` | `board.py`'s code in numbered parts; `board.py` is a thin shell that runs them in order |
| `skills/orch/core/policy/` | The rule loader behind `orch rules resolve` |
| `skills/orch/ports/`, `skills/orch/adapters/` | Five ports (terminal, forge, agent, notifier, usage). Terminal, forge and agent have adapters (`herdr`, `github`, `claude`/`codex`/`cursor`/`agy`, plus a `fake` of each for tests); notifier and usage are interfaces only so far. The core reaches herdr, gh and the agent CLIs only through them, which `tests/test_core_lint.py` checks. Pick adapters with `adapters` in `settings.json`. See [skills/orch/ports/README.md](skills/orch/ports/README.md) (Chinese) |
| `skills/orch/policy/` | The rules as data: `defaults.toml` and the floor fingerprints `floor.json` |
| `skills/orch/templates/` | Agent briefs, the spec template, the personal config template, the board page |
| `skills/orch/tests/` | orch's own tests with neutral fixtures |
| `skills/orch-reset/`, `skills/corvo-setup/`, `skills/corvo-update/` | `/orch-reset`, `/corvo-setup`, `/corvo-update` |
| `setup/corvo_kit.py`, `features.json` | The installer behind `corvo-setup`, `corvo-update` and `install.sh`, and the feature list it copies from |
| `orch` | Command entry point from the clone: `./orch rules resolve [--check] [--board-rules]` |
| `team/` | The team layer: `rules.md`, `settings.json`, `standing-rules.json` (the standing rules a new board starts with) |
| `integrations/<pack>/` | Private settings packs (see below) |
| `live/` | The live board's service, page and launchd templates |
| `examples/` | A heavy user's personal config and a team rules template |
| `docs/` | [Use cases](docs/use-cases.md), [rule layers](docs/rules.md), [open questions](docs/open-questions.md) (Chinese) |
| `tools/` | Maintainer tools: `board-split.py` (rebuild the single-file `board.py` and check the split changed no byte) |
| `assets/banner/` | Source of the banner above (HTML; `fonts/subset.sh` rebuilds the font subsets it embeds); `npm run render` redraws it |

### Settings packs

A team or a person can keep their own settings in a private pack under `integrations/<pack>/`: files for `~/.orch`
(`accounts.json`, `settings.json`, `rules.toml`), a team folder to point `ORCH_TEAM` at, and checks that only hold under
those settings, run by the pack's own `tests/run.sh`. The code under `skills/orch/` never imports or reads a pack; a
pack reaches it only through `~/.orch` and `ORCH_TEAM`. Packs are not published, and `tests/deid.sh` does not scan them.

## Tests

All offline: no real herdr, Claude CLI or GitHub, and the runners work in a throwaway HOME or `ORCH_HOME`. CI
(`.github/workflows/test.yml`, Ubuntu) runs:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'   # kit-level unit tests: orch_home, rules resolve, ports contract, core lint, guard corpus
bash tests/smoke.sh                                   # setup, update, report -> board -> wait, the turn hook, launch.sh on a fake herdr
bash tests/deid.sh [denylist-file]                    # de-identification scan; prints file:line and the kind of hit, never the text
bash skills/orch/tests/run.sh                         # orch's own tests with the neutral fixtures
bash integrations/<pack>/tests/run.sh                 # each private pack's checks with its settings
```

`tests/deid.sh` takes an optional list of extra strings to look for (names only you know). Keep that file outside the
repo.

## Not verified yet

The kit has not been run against a real herdr, a real Claude Code or a real Cloudflare setup; the tests use a fake herdr
and temporary directories. Linux is untested. Each open point is in [docs/open-questions.md](docs/open-questions.md)
(Chinese).

## License

[Apache License 2.0](LICENSE).
