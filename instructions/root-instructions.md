<!-- orchestra:begin (managed by orchestra/install.sh: edits inside this block are replaced on the next install) -->
# Ticket orchestration (Herdr and Rex)

This folder holds the repos and a ticket workflow run by agents: one orchestrator per Linear
ticket, plan reviewers from different vendors, and one worker per round. It works the same
with Claude, Gemini (AGY), GPT (Codex) or a local model, in Herdr (`hrd`) or Rex (`rxd`).

```sh
HRD={{ROOT}}/.orchestra/bin/hrd      # in a Herdr terminal ($HC_TERMINAL_ID is set)
RXD={{ROOT}}/.orchestra/bin/rxd      # in a Rex terminal   ($REX_BLOCK is set)
```

## Sign-off rules (every role, every repo)

- The user approves every plan file before any worker edits a repo.
- A worker makes one local commit per round. Nothing is pushed and no pull request is opened
  or changed until the user has reviewed that exact commit.
- An earlier approval never covers new work.

## Which role are you?

- **Plan reviewer or worker**: your first message says "You are a Herdr plan-reviewer",
  "You are a Rex worker" and so on. Follow only the role file it names under
  `{{ROOT}}/.orchestra/herdr/roles/`. Never start other agents.
- **Ticket orchestrator**: your first message says "You are a Herdr ticket orchestrator" or
  "You are a Rex ticket orchestrator". Follow `{{ROOT}}/.orchestra/herdr/roles/orchestrator.md`.
- **General window**: any other session started in this folder inside Herdr or Rex. You
  handle setup, changes to this workflow and questions across tickets. You do not run a
  ticket: when the user brings a task, start an orchestrator for it with `$HRD new` or
  `$RXD new` (`--model <name>` picks its model; `$HRD models` lists what this machine can
  run). After a restart of the app, run `$HRD restore` or `$RXD restore --nudge`. Read
  `roles/orchestrator.md` to know how the rest works. Never answer another agent's permission
  prompt for the user, and never stop or restart the user's Herdr or Rex.
- **Outside Herdr and Rex**: work normally.
<!-- orchestra:end -->
