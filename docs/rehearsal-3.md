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

## 3c: room `48d477c9`, result `/workspaces/band-work/r3c-result` (20:22 UTC 14 Dec to 04:30 UTC 15 Dec)

Same room as 3b: the dispatch was posted there by mistake, so the run went on in it with a fresh result
repository. Coordinator, verifier and gate as in 3b; builder on GLM 5.3 Flash; customer on MiniMax M3.1 Flash.
The watchdog (`tools/watchdog.py`) ran for the whole stage.

| Time (UTC) | Event |
|---|---|
| 20:22 | Dispatch arrives. Coordinator posts ROSTER and LEDGER (L1 to L17) and assigns work items. |
| 21:06 | Verifier commits its suite (a74e7c7) before the first candidate. |
| 21:11 | First CANDIDATE fa86a14 (CLI, Dockerfile, RUN.md). |
| 21:23 | 46c782f applies RULING R1 (five parts). |
| 22:27 | Gate REJECTED round 1; a66c5fa fixes six findings and applies R2 (seat names, not ids). |
| 23:52 | Verifier finds 1.25 rendered as 1.2; ee48168 adds half-up rounding (R3). |
| 00:41 | Gate round 3 finds the even-count median wrong in binary floats (600/700 ms gave 0.6); 25a2014 moves to integer milliseconds. R4 settles a disputed addressee in the suite's own fixture. |
| 01:16, 01:34 | NVIDIA failures end the customer's and the verifier's turns. A watchdog bug drops both wakes; the band waits 80 minutes. |
| 02:53 | Operator replays the two missed wakes (same fixed RESUME text, logged); both seats resume within a minute. |
| 03:08 | Verifier PASS 17/17 on 25a2014 with final suite f1adcb2; customer LOOK clear; gate ACCEPTED 25a2014: clean `docker build --no-cache`, 17/17, 15 of 15 planted faults caught, zero mismatches against its own reference on 600 random rooms, 10,000 messages in 0.547 s on 2 CPUs. |
| 04:08 | The codespace restarts on its own. The daemon stops and `/tmp` is wiped, including the daemon log. |
| ~04:12 | Operator restarts the daemon and the watchdog, now logging to `/workspaces/band-work/ops/`. |
| 04:30 | Coordinator, in a restored session, posts STAGE CLOSED and FINAL REPORT: accepted 25a2014, rulings R1 to R4, three rejected candidates and what fixed each, two non-blocking risks, no accepted gaps. |

Model requests (OpenCode step records, 20:15 to 04:40): coordinator 362, verifier 223, builder 197,
customer 145, total 927. The gate (Claude Code) used 19.3 M tokens, mostly cache reads; `band usage` estimates
$3.98 at list price, covered by the subscription. Watchdog wakes: 30 automatic, 3 operator replays. The NVIDIA
failure count after 02:05 was lost with `/tmp`; up to then there were 70, all 503 queue timeouts or 429s.

Also seen during 3c: the rehearsal-2 room (`3bdb4c9a`) came back to life on its own between 23:00 and 01:43, ran
its own stage 1 to ACCEPTED 05622d5, and shared the same NVIDIA key (40 requests a minute for all seats).

## Findings

1. A seat whose model call fails ends its turn, and nothing wakes it again: a seat only takes a turn when a
   message mentions it. One provider error at the coordinator stalls the whole band. The factory needs a way
   to resume a failed seat with no human in the loop.
2. NVIDIA's free endpoints are shared and queue-limited. Kimi K3.1 Pro was refused after 15 s in the queue
   twice in twelve seconds.
3. Nemotron 3 Ultra is fast because it does not follow role instructions: as coordinator it built the product;
   as builder it started building with no TASK.
4. The watchdog judged recovery against the time of its last wake, so a clean turn from before a new failure
   cancelled that failure's wake. Fixed in 24d915e with a regression test from the real 01:52 log lines; after the
   fix it woke seats on its own (03:00, 03:07, 03:15).
5. A codespace can restart on its own. Everything a run needs to keep (daemon log, operator scripts) must live
   on `/workspaces`, and something must restart the daemon and the watchdog. `ops/snap.sh` now does both.
6. The verifier changed its sealed suite five times after it had seen candidates (69fa612, 51c0536, 2d19d93,
   9a3df26, f1adcb2). Each change was announced with a new hash before reuse, and each answered a gate or
   customer finding or a ruling. The protocol says nothing about this, which weakens the claim that the suite was
   written before the product. The protocol needs a SUITE AMENDED message that names its reason, and the final
   report must carry the original suite's result next to the amended one.
7. A stopped room is not dead: a message from an operator command can revive it, and it then spends the shared
   provider allowance. The judged run needs a fresh machine with only its own room.
8. Kimi K3.1 Pro as coordinator spends idle time running `true` while it waits (03:43 to 04:05) rather than ending
   its turn. It still closed the stage, but each `true` is a model request against the 40-per-minute limit.
9. One stage took eight hours, of which about two were the stall and the restart. At 927 requests a stage, four
   stages fit the NVIDIA free tier's rate limit; no total cap was hit.

