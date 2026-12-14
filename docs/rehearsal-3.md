# Rehearsal 3: stage 1 on the NVIDIA free developer tier

Two attempts, both stopped by the operator. No commits reached either result repository.

## 3a: room `fa2074ce`, result `/workspaces/band-work/r3-result` (19:18 to 19:24 UTC, 14 Dec)

Coordinator on Nemotron 3 Ultra. It received its full instructions (18 headings, checked with
`band agent instructions show --reveal`) and ignored them: in three minutes it wrote the whole product
(`vitro.py`, 16 KB), added no seat to the room, and committed into a new Git repository it created inside
`stage-1/`, so the result repository stayed empty. Its mandate says "You never write product code".

Change: coordinator moved to Kimi K3.1 Pro (commit `ac359af`). Run 2's coordinator on DeepSeek V4.1 Flash had
staffed the band correctly, so the model, not the mandate, made the difference.

## 3b: room `48d477c9`, result `/workspaces/band-work/r3b-result` (19:30 to 19:47 UTC)

| Time | Event |
|---|---|
| 19:30:21 | Dispatch arrives. |
| ~19:33 | Coordinator (Kimi) adds builder, verifier, gate and customer, then posts ROSTER. Correct so far. |
| 19:35:50 | Coordinator's turn fails before LEDGER or any TASK: NVIDIA answered `Service Unavailable: router policy class "default" queue max_wait_ms limit reached (current=15002, limit=15000)`. |
| 19:36:02 | Verifier's turn (also Kimi) fails with the same error. It had only read the participants list. |
| 19:30 to 19:47 | Builder (Nemotron) works with no TASK: 62 model requests, 37 files in `stage-1/`, among them `test_room_human.json` to `test_room_human10.json`, and no commit. |
| 19:47 | Operator ends the builder's turn. |

Model requests used (from OpenCode's own session records): coordinator 4, verifier 1, customer 3, builder 62.
`band usage` counts only Claude Code sessions, so it cannot measure OpenCode seats.

## Findings

1. A seat whose model call fails ends its turn, and nothing wakes it again: a seat only takes a turn when a
   message mentions it. One provider error at the coordinator stalls the whole band. The factory needs a way
   to resume a failed seat with no human in the loop.
2. NVIDIA's free endpoints are shared and queue-limited. Kimi K3.1 Pro was refused after 15 s in the queue
   twice in twelve seconds.
3. Nemotron 3 Ultra is fast because it does not follow role instructions: as coordinator it built the product;
   as builder it started building with no TASK.
