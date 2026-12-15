# Orchestra: one agent orchestrator per ticket, in Herdr or Rex

You describe a task. An orchestrator agent finds or creates the Linear ticket, writes a plan
with you, has the plan reviewed by agents from different vendors, starts a worker to implement
it, shows you the diff in nvim, and opens the pull request after you approve. You sign off on
every plan and every diff; nothing is pushed before that.

It runs with whichever agent CLIs you have installed and signed in: Claude Code, Antigravity
(Gemini), Codex (GPT), or Codex pointed at a local model.

## Install

```sh
git clone https://github.com/Mothbruh/orchestra ~/orchestra
~/orchestra/install.sh
```

The installer asks for the folder that holds your git checkouts, checks your tools, and lets
you pick the models. To update: `git pull` in the checkout, then run `install.sh` again.

### What you need first

| Need | Why | Get it |
|---|---|---|
| macOS, `python3` 3.9+, `git` | the helpers | `xcode-select --install` |
| [Herdr](https://herdr.dev) or Rex | the terminal app the agents run in, one tab each | install either, or both |
| `gh`, signed in | opening pull requests | the installer offers `brew install gh`; then `gh auth login` |
| `nvim` with `diffview.nvim` | showing you each diff | the installer offers `brew install neovim` and adds the plugin for lazy.nvim setups |
| `leaf` (optional) | reading a Linear issue in a pane, from the Rex palette | the installer offers `brew install leaf-markdown-viewer`; `glow` or `less` is used without it |
| `docker` (optional) | the Containers picker in the Rex palette | OrbStack or Docker Desktop |
| At least one agent CLI, signed in | the agents | `brew install --cask claude-code`, `antigravity-cli` or `codex`; sign in by running it once |
| A Linear API key (optional) | finding and creating tickets from any agent | save it in `~/.config/orchestra/linear-api-key`, `chmod 600` |

Two vendors are better than one: plan reviews are then cross-vendor.

The installer installs missing command-line tools with Homebrew after asking (`--no-deps` only
reports them). It does not install the apps (Herdr, Rex), the agent CLIs or your sign-ins.

### What the installer changes

- `<repos>/.orchestra/bin` and `<repos>/.orchestra/herdr`: copies of the helpers and role files.
  (Copies, not links: an agent's command sandbox refuses to run a helper that links outside the folder.)
- `~/.config/orchestra/config.json`: your repos folder and model choices.
- `<repos>/CLAUDE.md` and `<repos>/AGENTS.md`: one marked block that tells an agent started
  in that folder which role it has. Text outside the block is never touched.
- `~/.claude.json` and `~/.codex/config.toml`, only if you say yes to trusting your repos for
  Claude Code and Codex (backups are kept).
- `~/.config/rex/init.lua` (Rex only, and only if you have none): palette actions and shortcuts.
- `~/.config/nvim/lua/plugins/diffview.lua` (only for lazy.nvim setups without Diffview).

- Herdr only, asked first: [a fork of Herdr Power Tools](https://github.com/Mothbruh/herdr-powertools)
  (`--herdr-pack <git URL or folder>` picks another copy).
  It adds the pull request, Linear and container side panels, the usage widget with Gemini costs, the
  "Power Tools + PRs" layout, the Noctis themes, files opening in nvim, one shortcut in Herdr's
  `keys.json` and, asked separately, a wrapper around Claude Code's status line. Its own
  `team/README.md` lists every piece.

Anything it would overwrite is kept next to it as `<name>.bak-<date>`.

## First run

**Herdr**

1. Open a tab in your repos folder and run `.orchestra/bin/hrd init`. It adds the palette entries and
   Cmd+Shift+N for new ticket orchestrators. That tab is now the
   *general window*: start your agent in it (`claude`, `agy` or `codex`) for questions and
   setup. Answer its "trust this folder" prompt once here.
2. Claude Code and Codex each ask "trust this folder" once per repo. The installer offers to
   answer it for every repo in your folder (default no; `--trust-repos` does it without
   asking). If you decline, run `claude` and `codex` once in each repo and accept, or the
   first reviewer or worker of that vendor on that repo stops at the prompt. Codex also asks
   once to review the hooks in `~/.codex/hooks.json` when one is new.
3. Command palette > **New ticket orchestrator**. A tab opens and asks what the task is.
   That entry picks the vendor at random; there is also one entry per model you can
   orchestrate with.

**Rex**

1. Run `<repos>/.orchestra/bin/rxd init` once. It makes a session named `Repos` with a
   `general` tab: start your agent there.
2. Option+Cmd+O opens a new ticket orchestrator and asks which model, or Random.

Then answer the orchestrator. When a ticket is finished, `hrd close <TICKET>` (from any terminal, or ask its
orchestrator) stops its agents, closes its space and its orchestrator's tab and removes the worktree.
The rest of the flow:

| Step | What happens | What you do |
|---|---|---|
| 1 | The orchestrator looks for an existing Linear ticket, then creates the worktree and branch (named after the ticket) | Confirm the ticket |
| 2 | It writes `plan-1.md` with you | Shape the plan |
| 3 | Reviewers from two vendors read the plan against the code | Wait |
| 4 | It asks you its merged review questions, then opens the plan for reading (`leaf`) beside its own pane | Answer, then approve the plan |
| 5 | A worker implements and commits locally | Wait |
| 6 | nvim opens the diff | Review; approve or ask for changes |
| 7 | It pushes and opens the pull request | Done |

Each ticket's files are in `<repos>/.orchestra/<TICKET>/`.

## Models

```sh
<repos>/.orchestra/bin/hrd models     # what this machine can run, per tier   (rxd models in Rex)
<repos>/.orchestra/bin/hrd setup      # choose the orchestrator, reviewers and workers
```

A vendor is used only when its CLI is installed **and** signed in, and a model only when
that CLI offers it to your account.

Each role is filled at random from the vendors you can use, so no single model plans, reviews
and writes everything: a new ticket's orchestrator, the two plan reviewers (always two
different vendors) and each round's worker. `hrd setup` narrows the vendors per role; choosing
one vendor for a role fixes it.

| Tier | Job | Claude | Gemini (`agy`) | GPT (`codex`) |
|---|---|---|---|---|
| orchestrator | plans with you, runs the ticket | Fable 5.2 | Gemini 4 Carbon | GPT Astra |
| reviewer | one step down: reviews the plan | Opus 5.5 | Gemini 4 Neon | GPT Sol |
| worker | one more step down: implements | Sonnet 5.5 | Gemini 4 Hydrogen | GPT Terra |

- The list is `herdr/models.json`. Each tier names model ids, best first; the first one your
  CLI offers is used. To change it for yourself only, copy the file to
  `~/.config/orchestra/models.json` and edit the copy.
- For one run: `hrd new --model carbon`, `hrd review <TICKET> --with opus,neon`,
  `hrd work <TICKET> --model sonnet`. A name can be a family (`claude`, `agy`, `codex`), an
  alias from `models.json`, a model id, or `family:model`.
- **Local models:** start Ollama or LM Studio, then put the model names into the `local`
  family's tiers in your copy of `models.json`. They run through `codex --oss`.
- **Another CLI** (Copilot, opencode, ...) needs a small adapter in
  `bin/orchestra_common.py`: how to detect its sign-in, and its command line for each role.

## Per-machine settings

`~/.config/orchestra/config.json`:

```json
{
  "root": "/Users/you/Repos",
  "repos": ["api", "web"],
  "teams": { "api": "ENG" },
  "orchestrator": ["claude", "agy"],
  "reviewers": ["claude", "agy"],
  "workers": ["claude", "agy"]
}
```

`orchestrator`, `reviewers` and `workers` are the vendors each role is picked from at random;
leave one out to use every vendor you have. `repos` is optional: without it, every git checkout directly inside `root` can be used.
`teams` gives the default Linear team per repo; without it the orchestrator asks.

## What is and is not verified

- Claude, Gemini and GPT (Codex) agents in every role, in Herdr: run end to end. For Codex the
  push and pull request step was not run against a real remote.
- **Local models: written from the CLI's documented options, not yet run.**
- Codex agents are limited by Codex's own sandbox rather than permission rules. A Codex
  orchestrator asks you before it runs a command outside that sandbox.
- A restart brings a Claude orchestrator back in its own conversation. Any other
  orchestrator starts again from the ticket's `notes.md`.
- The limits on reviewers and workers match command patterns. They catch a misread brief;
  they are not a security boundary.

## Layout

```
install.sh, install.py        the installer
bin/hrd, bin/rxd              the helpers (Herdr, Rex); bin/orchestra_common.py is shared
herdr/roles/                  the instructions each role follows
herdr/models.json             the model list
herdr/guard.py                refuses pushes and PR changes for Claude agents
instructions/                 the block installed into CLAUDE.md and AGENTS.md
rex/init.lua                  Rex palette actions and shortcuts
nvim/diffview.lua             lazy.nvim spec for the diff view
```
