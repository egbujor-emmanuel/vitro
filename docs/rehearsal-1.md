# Rehearsal 1: the band builds the verifier

Room `4aabb787-a51c-45a9-af6a-aafea705f638`, result repository
`/workspaces/band-work/r1-result`, specifications `specs/verifier/stage-1.md` … `stage-4.md`.
Seats: coordinator, builder, verifier, gate in the room; measurer, customer, builder-2,
auditor on the bench. All Claude seats `claude-sonnet-5-5`; auditor
`opencode/deepseek-v4.1-flash-free`.

## Timeline (UTC)

| Time | Event |
|---|---|
| 07:20:59 | Dispatch from the human reaches the coordinator |
| 07:23:45 | builder commits candidate `0254d42` (S1-B1) |
| 07:23:47 | verifier asks for permission to write test data in `/tmp`: its turn stops |
| 07:24:34 | builder commits a second candidate `fc6fc98` |
| 07:25:16 | builder withdraws `fc6fc98`, restores `0254d42` |
| 07:25:39 | coordinator, builder and gate go idle, waiting on the verifier |
| 07:38:03 | operator denies the request; the verifier resumes |
| — | gate commits `2221145`: keeps the withdrawn `fc6fc98` as a differential reference |

## Human interventions

1. **07:38, permission denied** (operator, not in the room). The verifier's write outside
   its workspace waited for approval for 14 minutes. A dark-factory run cannot have
   this. Fix: PROTOCOL P7.2, every file stays inside the result repository, scratch in
   `.scratch/<handle>/` (commit `95a66d1`, pushed to all seats' instructions at 07:37).
   The watcher now reports pending permission requests.

## Lessons for the factory

- Workspace boundary: Band asks a human before a seat writes outside its workspace.
  Either keep everything inside the repository (adopted) or grant
  `files_outside_workspace` (needs the owner's decision).
- Two candidates for one work item within a minute: to be read from the room log.

## Outcome

Stopped at 07:54 UTC: every Claude seat hit the Claude Pro 5-hour session limit
("resets 9:10am UTC"). The window had opened at about 04:10 on the same account, so the
four Sonnet seats used what was left in 34 minutes. Last state: gate REJECTED round 1 of
stage 1 (`7e3a067`). After the reset nothing resumed: Band does not redeliver a message
whose turn ended in a limit error, and a restarted daemon brought the seats back idle.
The codespace later stopped for inactivity and the hand-started daemon did not return.

## What changed for rehearsal 2

- Heavy seats moved to free open-weight models through OpenCode (tested on a coding task
  with hidden checks: DeepSeek V4.1 Flash, Big Pickle and MiMo V2.6 Flash each 6/6).
  Only the gate stays on Claude, so a builder on one model is always judged by another.
- One room per stage, each dispatched on its own, as the FAQ allows.
- `seats.sh` sets each seat's Git author and runtime from its mandate.
