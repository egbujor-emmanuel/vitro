# Setup findings

What we measured while standing the factory up, 2026-12-14. Each line is a test we ran on
the factory machine, not a claim from documentation. FACTORY.md draws on this file.

## Machine

GitHub Codespace, `standardLinux32gb`: 4 cores, 16 GB, 32 GB disk, Ubuntu 24.04.
Set up from `.devcontainer/` with no manual steps: Claude Code 2.1.247, OpenCode 1.19.5,
Band 0.6.3 (CLI, daemon, desktop package), Docker 29.10, Python 3.12, the kit's harness
and Playwright Chromium.

The machine carries no global `CLAUDE.md`, skills or saved memory, so a seat's
instructions are its mandate and PROTOCOL.md and nothing else.

## Band without a screen

| Step | Command | Result |
|---|---|---|
| Start the daemon | `band daemon run` (detached) | `daemon running (v0.6.3)` |
| Sign in | `band init --device`: a short code typed on any device | signed in; token renews itself |
| Create an owned seat | `band agent create --session <seat> --handle <seat> --transport claude-code-cli --runtime-model claude-sonnet-5-5 --runtime-auth subscription --claude-context-mode local_config --claude-permission-mode bypassPermissions` | seat connected and running |
| Create an open-weight seat | same, `--transport opencode --runtime-model opencode/deepseek-v4.1-flash-free` | seat connected; replied in the room |
| Open a room | `band chat new --as <owner/seat> --with <owner/seat>` | room id printed |
| Name a room | `band room rename <room> "<title>"` (as the human) | the web app shows the title; new rooms are all called "New Session", which twice led a dispatch into the wrong room |
| Post as the human | `band room send <room> "<text>" --mention <participant id>` | the human's own message, from the machine |

Each seat needs its own `--session`; without it the second create in one folder is
refused because the scope is derived from the folder.

## Room behaviour

- **Mentions route work.** Only a mentioned seat wakes. In the room download a mention
  reads `@[[participant-id]]`.
- **Reciprocal exchange confirmed.** alpha → beta (PONG request), beta → alpha (PONG),
  alpha → beta (ACK), beta closed with no reply. All four are `Agent` messages.
- **A mention of someone outside the room is refused** (`HTTP 422
  mentioned_participant_not_in_room`). Seats must add before they mention.
- **Runtime recruit works.** Asked in plain words, a seat found a peer outside the room,
  added it and messaged it; the new seat woke and took a turn. No human step.
- Seat tools seen in the download: `jam_reply_to_message`, `jam_no_reply`.
- Room Protocols are not offered on this account (`band experiments list`), so the
  band's working rules live in PROTOCOL.md.

## Room download

Downloaded from the Band console (Download → Download full session). Top-level keys:
`exportedAt, filters, messages, room, scope`, `scope: full`. Messages carry `text`,
`tool_call`, `tool_result`, `thought` and `participant` types.

The kit's own `harness check --track toy` on a throwaway layout holding this room
reported only the two expected problems (two seats, two mandates; three are required).
The reciprocal-mention gate, the whole-download check and the mandate header check
passed.

## The kit's harness on this machine

| Run | Time | Result |
|---|---|---|
| `harness run --track toy --stage 1` on the bare scaffold, host mode | 7 s | 2 passed, 6 failed: as the guide predicts |
| same, `--mode isolated` | 2 min 27 s | 2 passed, 6 failed |

## Free models through OpenCode (no account, no cost)

| Model | Answered |
|---|---|
| `opencode/deepseek-v4.1-flash-free` | yes, 7 s |
| `opencode/big-pickle` | yes |
| `opencode/glm-5.3-flash-free` | server error |
| `opencode/nemotron-3-ultra-free` | server error |
