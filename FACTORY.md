# FACTORY

VITRO is a band of eight seats in Band Desktop that turns one specification into an
accepted service. Nobody types into the room after the stage's single dispatch message.
One seat writes the product. A second seat writes an independent test suite and seals it
before it reads any product file. A gate accepts or rejects an exact commit using only
evidence it reproduces itself, including the simulator's own player run against the
service. Bench seats join only when the task calls for them.

The band took the Exposure track through all four stages in four rooms, with one dispatch
per room and no other human message in any room. Stages 3 and 4 are the band's second
dispatch of those stages (section 8).

| Stage | Room (download) | Dispatch (UTC) | Gate ACCEPTED | STAGE CLOSED | Seat span | Candidates rejected | Accepted commit |
|---|---|---|---|---|---|---|---|
| 1 | `room-1.json` | 15 Dec 07:27:56 | 15 Dec 23:39:47 | 16 Dec 00:10:57 | 16 h 53 m | 4 | `435dcd5` |
| 2 | `room-2.json` | 16 Dec 00:19:04 | 16 Dec 06:58:56 | 16 Dec 07:20:07 | 7 h 21 m | 5 | `c571ffd` |
| 3 | `room-3.json` | 17 Dec 05:36:26 | 17 Dec 11:53:34 | 17 Dec 12:07:54 | 7 h 56 m | 2 | `400cb3b` |
| 4 | `room-4.json` | 17 Dec 12:10:59 | 21 Dec 07:07:37 | — | 94 h 30 m | 3 | `075a173` |

The seat span is the time from a room's first seat activity to its last, which is how the
kit measures delivery time; `tools/vitro` computes it from the downloads. The four spans add
up to **126 h 41 m**. Stage 4's span holds a stall of almost three days, when the free model
endpoint its seats ran on stopped answering (section 7), and the watchdog's automatic
RESUME posts after the acceptance.

In the four rooms the gate rejected 14 candidates and accepted the four above. Each
acceptance is sealed in Sigstore's public Rekor log (section 11).

## Contents

1. [Stand it up](#1-stand-it-up)
2. [Seats](#2-seats)
3. [How a stage runs](#3-how-a-stage-runs)
4. [How it catches bad work](#4-how-it-catches-bad-work)
5. [Design choices and what they cost](#5-design-choices-and-what-they-cost)
6. [Measured time and model spend](#6-measured-time-and-model-spend)
7. [What failed and how the factory recovered](#7-what-failed-and-how-the-factory-recovered)
8. [Operator actions during the judged run](#8-operator-actions-during-the-judged-run)
9. [What we tried before the judged run](#9-what-we-tried-before-the-judged-run)
10. [Files](#10-files)

## 1. Stand it up

These steps need a Band Desktop account, the `band` CLI, Python 3.12+, Docker, Git, Node 22,
[Claude Code](https://docs.anthropic.com/en/docs/claude-code) signed in to a Claude plan
(for the gate), and [OpenCode](https://opencode.ai) with an NVIDIA API key from
build.nvidia.com, whose free developer tier serves every other seat.

1. **Daemon and account.** Run `band init --device` once, then keep `band daemon run`
   running.
2. **Seats from mandates.** Run `tools/seats.sh <workspace-root>`. It creates one
   Band-owned seat per file in `mandates/`. Each seat gets its mandate, a `---` line, then
   `PROTOCOL.md` verbatim as its owner instructions. The `Harness:`, `Model:` and `Effort:`
   header lines set the seat's runtime, and the seat's Git author becomes
   `<seat>@seats.invalid`. The mandate is the only place a seat is configured. Run the
   script again after editing one and it refreshes the seat. The OpenCode provider
   configuration is in `.devcontainer/opencode.jsonc`.
3. **Open a stage.** Run `bash tools/ops/stage.sh <N> --post`. It refreshes the kit and
   every seat's instructions, creates the room `VITRO JUDGED stage <N>` with the
   coordinator, you and the watchdog, points the watchdog at that room, fills in
   `DISPATCH.md` and posts it as you. Posting the dispatch is the only thing you do in the
   room.
4. **Keep the band moving.** Run `python3 tools/watchdog.py <room> <owner> <wake-log>
   <seat ...>` for the whole stage, and `tools/ops/stuckguard.sh` on a timer (every
   minute in our host). `tools/ops/autopilot.sh` opens stage N+1 with its prepared
   dispatch once stage N's room holds the gate's ACCEPTED and then the coordinator's
   STAGE CLOSED. After stage 4 it writes DONE.
5. **Optional: a host that needs no laptop.** `.github/workflows/factory-host.yml` runs all
   of the above on GitHub Actions in shifts of about 5.5 hours. Each shift restores the
   factory's state from the Actions cache, starts the daemon, the watchdog and the
   autopilot, holds while the stage runs, stops every seat cleanly, saves the state, and
   dispatches the next shift. `factory-guardian.yml` restarts the chain if a shift dies.
   Repository secrets: `NVIDIA_API_KEY`, and `CODESPACE_TOKEN` (a GitHub token used to
   dispatch shifts and copy the first state). Commands reach the running factory through
   the `factory-control` branch (`tools/ops/control.sh`), and its state is published on
   `factory-status`.

`tools/lint_mandates.py` scans the mandates and `PROTOCOL.md` against every track
vocabulary the kit ships, so a mandate cannot quietly name the problem it is solving.

## 2. Seats

| Seat | Owns | Harness (end of run) | Model at the end of the run | Rooms active |
|---|---|---|---|---|
| coordinator | requirements ledger, routing, RULINGs, closure, FINAL REPORT | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 1 2 3 4 |
| builder | one work item of product code at a time, as a CANDIDATE | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 1 |
| builder-2 | a second, disjoint or competing product stream | Claude Code | `claude-sonnet-5-5`, effort high | 1 2 3 4 |
| verifier | the independent suite, sealed before reading any product file | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 1 2 3 4 |
| gate | the only ACCEPTED or REJECTED, on an exact commit, from reproduced evidence | Claude Code | `claude-sonnet-5-5`, effort high | 1 2 3 4 |
| auditor | findings on persistence, concurrency, security and money-like invariants | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 1 2 3 4 |
| measurer | a separate baseline, public and holdout inputs, SCORE on an exact commit | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 1 3 4 |
| customer | what a user sees, at three widths, with measured contrast | OpenCode | `nvidia/qwen/qwen4-35b-a3b` | 2 3 4 |
| watchdog | not a seat: a process that posts one fixed RESUME message | none | none | 1 2 3 4 |

The coordinator picks the roster for each stage and explains it in its ROSTER message
(PROTOCOL P6). Core seats are always present. Bench seats join only when their condition
holds: a measurer when the specification defines a quantity to minimise, a customer for a
human-facing interface, an auditor for persistence or security invariants, and builder-2
for disjoint files or competing candidates. In this run the rosters were:

- **Stage 1:** core seats plus auditor and measurer. builder-2 joined later as a
  competing builder.
- **Stage 2:** builder-2 as sole builder, plus customer and auditor.
- **Stage 3 (room 3):** builder-2, verifier, gate, plus measurer, customer and auditor. The
  measurer rule now also holds when the task ships a simulator, and a later stage inherits
  the conditions of the stages it widens (section 8).
- **Stage 4 (room 4):** the same roster as stage 3.

Each seat joins the room at the moment the coordinator adds it (the `participant` events in
each room download), so the roster is visible in the record, not only in the ROSTER text.

The seats' models changed during the judged run, because the free endpoints differ a lot
in speed, queueing and how well each model follows a role. Every change was made in a
mandate file (see the history of `mandates/`). It took effect at the next shift start, or
at once through a `setmodel` control (section 8). Times are UTC and are the commit times
of the mandate change.

| Seat | Models in the judged run, in order |
|---|---|
| coordinator | Kimi K3.1 Pro → Nemotron 3 Ultra (15 Dec 18:49) → Kimi (19:18) → MiniMax M3.1 Flash (16 Dec 04:28) → Kimi (12:02) → Nemotron (13:32) → Kimi (18:36, applied by `setmodel` in stage 3) |
| builder | GLM 5.3 Flash → Nemotron (15 Dec 18:49) → MiniMax (23:47) → later changes did not matter: the seat was stopped in stage 1 and not rostered again |
| builder-2 | MiniMax M3.1 Flash → Kimi K3.1 Pro (16 Dec 12:02) |
| verifier | Kimi → MiniMax (16 Dec 04:02) → Kimi (11:49). A switch to Inkling 2 Small on 15 Dec was written to the mandate, never applied, and reverted; no tokens were recorded for it |
| gate | Claude Sonnet 5.5 throughout, effort high |
| auditor | MiniMax → Kimi (16 Dec 12:02) → Nemotron (13:32) → Kimi (17 Dec 01:40, applied by `setmodel`) |
| measurer | Kimi throughout its active stage. A Qwen4 35B line was written and reverted before it was applied |
| customer | MiniMax throughout its active stage (2) |

Rooms 3 and 4 (17 to 21 Dec), as committed to `mandates/` on the `ops` branch:

| When (UTC) | Change |
|---|---|
| 17 Dec 04:38, before room 3 | measurer and customer on Kimi K3.1 Pro; the end-to-end play rule (section 8) |
| 17 Dec 16:12, room 4 | gate from Claude Code (Sonnet 5.5) to OpenCode on Kimi K3.1 Pro; the gate's end-to-end play must use the simulator's own player |
| 21 Dec 04:29, room 4 | every OpenCode seat from Kimi to Qwen4 35B A3B: the Kimi endpoint had stopped answering |
| 21 Dec 04:53, room 4 | builder-2 and gate to Claude Code, Claude Sonnet 5.5, effort high |

The stage-4 commit the gate accepted, `075a173`, was written by builder-2 on Claude and
accepted by the gate on Claude. Every earlier acceptance paired an open-weight writer with a
Claude gate.

The mandates are generic. They say how a seat works, not what it builds. The judged task
came only from the dispatch and the specification file the dispatch names.

## 3. How a stage runs

Every message type, and what it must contain, is listed in `PROTOCOL.md` P4. A stage goes
like this:

1. **Dispatch.** The human posts the filled-in `DISPATCH.md` to the coordinator. It names
   the specification file, the result repository, the stage folder, and the checks that
   come with the task (evidence, never requirements).
2. **ROSTER and LEDGER.** The coordinator adds the seats the task needs and sends a
   numbered list of every requirement. Each requirement is tagged EXPLICIT, IMPLIED or
   ASSUMPTION, with how it will be evidenced.
3. **TASK handoffs.** Each TASK carries the whole job: the item, the specification path,
   its sha256 and sections, the paths the seat may write, the commands, what a pass looks
   like, and where to report. "See above" is not a handoff (P3).
4. **SUITE SEALED.** The verifier writes its suite from the specification alone, commits
   it, and posts the commit and the suite's sha256 before it opens any product file. A
   later change is a SUITE AMENDED message that names its cause. The earlier suite stays
   in history, and the FINAL REPORT gives the original suite's result next to the
   amended one.
5. **CANDIDATE `<sha>`.** A builder freezes an exact commit. Any later change is a new
   candidate and voids every verdict on the old one (P7.5).
6. **Reviews on the exact sha.** The auditor sends AUDIT, the customer LOOK and the
   measurer SCORE. Each is written before reading any other seat's verdict.
7. **Verdict.** From a clean `git archive` of the sha, the gate builds the image, runs the
   kit's harness in isolated mode, runs every sealed suite, and probes for faults. Then it
   sends ACCEPTED, listing commands, results and accepted risks, or REJECTED, listing each
   defect with its ledger id, spec citation, reproduction, and expected against actual.
   It never accepts on another seat's word (P8.2). After 4 rejected rounds on one item the
   coordinator must split the item or change the approach (P10).
8. **STAGE CLOSED, FINAL REPORT.** The coordinator closes the stage with the accepted sha
   and the open risks, then writes the FINAL REPORT. That report covers the rulings, the
   rejects, the suite history and the risks.

Stages run strictly in order. Stage N's material opens only after stage N−1 is closed, and
nobody changes stage N−1's folder afterwards. A defect found later is fixed forward and
listed as a risk (P5). Each stage has a room of its own, so each room's evidence stands
alone and the wait between stages is not counted.

Every seat commits only the paths its TASK assigns, under its own Git identity, and never
rewrites history (P7). The band made 99 commits in the four stage folders
(`git log --full-history --no-merges -- stage-1 stage-2 stage-3 stage-4`):

| Author | Commits | Where |
|---|---|---|
| verifier | 59 | the suites in each `stage-N/verification/` (4 + 13 + 15 + 27) |
| builder-2 | 20 | stage 1 competing candidate (2), stages 2 to 4 product (5 + 6 + 7) |
| builder | 15 | stage 1 product candidates |
| measurer | 4 | `stage-1/measurement/` (1) and the stage-3 baseline and bench (3) |
| coordinator | 1 | `435dcd5`, the stage-1 integration: builder-2's candidate `c535475` combined with the sealed suite |

The branches `s1-builder2`, `s1-integration` and `s2-d4-builder-2` are pushed as the
seats left them.

## 4. How it catches bad work

The factory never takes a seat's word for its own work. Every catch below is in the room
logs.

- **A builder that only looked busy (stage 1).** The first builder kept posting plans and
  announced candidate SHAs that did not exist in the repository. The coordinator added
  builder-2 as a competing builder under P6 (21:56), then stopped the first builder's
  runtime (22:19). It also told every seat not to announce a candidate until
  `git cat-file` resolves it. builder-2's candidate, combined with the sealed suite in
  `435dcd5`, is the one the gate accepted.
- **A correct-looking candidate with no real gain (stage 1).** The measurer built the
  specification's starting policy as a separate baseline, with a public input set and a
  holdout set the builders never saw. Candidate `2b47024` passed its checks but scored
  exactly the baseline: holdout loss 1846 against 1846, a gap of 0%. P9 refuses a change
  aimed at the objective without a holdout gain, so it was not accepted. The accepted
  `435dcd5` scored a holdout loss of 0 (from 1846) and a public loss of 0 (from 150), with
  0 rule breaks. Its slowest response was 0.018 s against a 1 s limit.
- **Fourteen candidates rejected** across the four rooms (4, 5, 2 and 3). Some examples
  from the gate:
  - Stage 2, round 1: after a valid token the dashboard throws, shows an error and hides
    the fleet.
  - Stage 2, round 2: the version order is wrong whenever one part has more runs than the
    other.
  - Stage 2, round 4: a tampered import is not refused as the stage-1 behaviour requires.
  - Stage 2, round 5: a genuine stage-1 export is rejected on import.

  Each verdict names the ledger item and the spec line, gives the reproduction, and the
  fix came back as a new candidate.
- **The suites were tested too.** In the first dispatch of stage 4
  (`docs/history/run-1-room-4.json`) the gate planted 15 defects in throwaway
  copies of the product. Earlier suites missed three of them (an accepted-but-overdue row,
  an imported known floor, an imported scan floor). The verifier added cases until the
  final suite `5d1dd75` caught 15 of 15 with 76 of 76 tests passing. The submitted stage-4
  acceptance repeated the exercise on `075a173` with 14 planted faults and 81 tests (below). Every amendment is a
  SUITE AMENDED message with its cause, and the FINAL REPORT lists each suite's result on
  the accepted sha.
- **Restart and replay.** The gate killed the stage-4 service with `kill -9` and restarted
  it three times. It replayed earlier idempotency keys and made about 600 historical
  reads, with 0 differences. An export/import round trip also gave 0 differences.
- **The simulator's own player decides (rooms 3 and 4).** The stage-4 gate rejected three
  candidates (`42a6301`, `ecef91e`, `9214a2e`), each with a reproduction. Its ACCEPTED on
  `075a173` lists: the kit's harness in isolated mode with stages 1 to 4 passing, 81
  independent tests passing, the measurer's public bench from 150 to 0 and holdout from 140
  to 0 with 0 rule breaks, the simulator's player on every profile with a clean audit, and
  14 planted faults (12 caught by the suites, 2 found invalid as probes).
- **Audits that are ruled on, not just filed.** The auditor's stage-4 findings were each
  ruled on with code citations. One late HIGH finding was carried as a named, accepted
  risk with a fix-forward, not hidden: a test-only import racing an in-flight write,
  inherited from stage 3.

## 5. Design choices and what they cost

| Choice | Why | What it cost |
|---|---|---|
| The gate runs on a different model family from the writer it judges (Claude against open-weight models) for every acceptance up to stage 3 | A builder's blind spots are not shared by the seat that judges it | Claude Pro session limits allow only one Claude seat for long stretches; in a rehearsal with four Claude seats, all four hit the 5-hour limit within 34 minutes. On the last day, with the free Kimi endpoint down, builder-2 and the gate both ran on Claude, so the final stage-4 acceptance paired two Claude seats |
| The verifier seals its suite before reading product files | The suite tests the specification, not the implementation | Ambiguities found later force amendments. We made them visible (SUITE AMENDED, original-suite results in the FINAL REPORT) rather than pretending the first suite was final |
| Exact-sha verdicts from a clean `git archive` | A verdict on "the branch" or on uncommitted files proves nothing | Every change means a new candidate and a full re-run of every check |
| One room per stage | Each stage's evidence stands alone, every seat starts the stage with fresh context, and the wait between stages is not counted | The roster is rebuilt each stage, and the coordinator re-sends the ledger |
| Roster decided per task (bench seats) | Fewer seats per stage means fewer requests against the free tier's rate limit | In the submitted rooms the coordinator seated no measurer in stage 2. |
| Free open-weight models on NVIDIA's developer tier | $0 for seven of the eight seats through stage 3, and six of eight on the last day | Endpoints are shared and queue-limited (about 40 requests a minute, 503s after 15 s in the queue), and speeds differ (Nemotron about 26 tokens/s, Kimi about 10). This is what made the watchdog necessary |
| A watchdog process with its own Band identity | A seat whose model call fails ends its turn, and only a mention wakes it again, so one dropped request stalls the band | 1,381 RESUME posts across the four rooms (117, 104, 265 and 895). They carry no task content, but they are traffic in the room |
| A host on GitHub Actions in 5.5-hour shifts | The judged run must not depend on a laptop or on codespace hours | Each shift change cuts every turn, so state has to be saved and restored, and two shift deaths had to be diagnosed (section 7) |
| Generic mandates, linted against every track's vocabulary | The same factory must work on a different problem | Mandates cannot carry track tips. Everything specific has to come from the specification, through the ledger and RULINGs |

## 6. Measured time and model spend

**Time.** The delivery time across the four submitted rooms is 126 h 41 m (seat spans,
table above). Room 4 alone is 94 h 30 m: its seats made the three rejected candidates in
the first 16 hours, then the NVIDIA endpoint for Kimi K3.1 Pro stopped answering, and the
stage waited until the seats moved to Qwen4 and Claude on 21 Dec (section 2). The first
dispatch of all four stages, now in `docs/history/` for stages 3 and 4, took 45 h 22 m.

**Money.** $0 billed for the run:
- The gate ran Claude Code on the operator's existing Claude Pro plan, so there was no
  per-token bill. On 21 Dec builder-2 joined it on the same plan.
- The other seats ran on NVIDIA's free developer tier.
- The host ran on GitHub Actions minutes: the account's included minutes while the
  repository was private, then free minutes once it was made public on 17 Dec at 03:04
  UTC.

**Tokens.** The tables below cover the first dispatch of the four stages (15 to 17 Dec).
The token use of rooms 3 and 4 stayed on the factory host and is not in these tables.

The Claude Code gate (`usage.json`, from the kit's `harness usage`, limited to
the four gate sessions of the judged run, 15 Dec 07:36 to 17 Dec 03:30 UTC; rehearsal and
setup sessions left out with `--exclude`):

| Model | Sessions | Input | Cache write | Cache read | Output |
|---|---:|---:|---:|---:|---:|
| `claude-sonnet-5-5` | 4 | 1,984 | 2,427,116 | 211,465,675 | 384,583 |

`harness usage` does not read OpenCode, so the open-weight seats were counted from
OpenCode's own message store with `tools/export/opencode_usage.py`. It covers every
assistant message between the first dispatch (15 Dec 07:27:56) and ten minutes after the
last stage closed (17 Dec 03:41:15), across 144 sessions:

| Model (provider id) | Assistant messages | Input | Output | Reasoning | Cache read |
|---|---:|---:|---:|---:|---:|
| `nvidia/nvidia/nemotron-3-ultra-550b-a55b` | 4,242 | 15,618,466 | 543,565 | 0 | 992,695,424 |
| `nvidia/minimaxai/minimax-m3.1-flash` | 2,404 | 22,654,569 | 473,790 | 145,540 | 167,869,638 |
| `nvidia/moonshotai/kimi-k3.1-pro` | 2,241 | 5,628,620 | 161,403 | 398,854 | 121,574,399 |
| `nvidia/z-ai/glm-5.3-flash` | 91 | 301,651 | 32,624 | 44,134 | 5,636,736 |
| **Total** | **8,978** | **44,203,306** | **1,211,382** | **588,528** | **1,287,776,197** |

Provider: NVIDIA API Catalog (build.nvidia.com), free developer tier, hosted inference.

**Work per seat**, from the four submitted room downloads (text posts / tool calls):

| Seat | Text posts | Tool calls | Text posts by room (1 / 2 / 3 / 4) |
|---|---:|---:|---|
| coordinator | 238 | 1,399 | 64 / 74 / 31 / 69 |
| gate | 75 | 1,066 | 18 / 24 / 10 / 23 |
| auditor | 72 | 1,587 | 42 / 19 / 2 / 9 |
| verifier | 69 | 1,574 | 16 / 27 / 11 / 15 |
| builder-2 | 61 | 1,283 | 14 / 29 / 8 / 10 |
| builder | 45 | 523 | 45 / – / – / – |
| measurer | 26 | 930 | 8 / – / 5 / 13 |
| customer | 14 | 686 | – / 4 / 4 / 6 |
| watchdog | 1,381 | 0 | 117 / 104 / 265 / 895 |

In all, 9,048 tool calls and 5,220 reasoning messages by seats across the four rooms.

## 7. What failed and how the factory recovered

| What happened | How it was caught | Recovery |
|---|---|---|
| Model provider rejected requests (queue full, 503) and seats' turns ended with nobody to wake them | The watchdog reads the Band daemon log for failed turns | Automatic RESUME after a backoff (20 s, 45, 90, 180, then every 5 minutes) until a turn ends cleanly |
| A seat ran a server or a test in the foreground and held its turn open (builder-2 once sat 53 minutes in one call) | The stuck guard: a tool call running longer than 10 minutes | Interrupt that turn, then RESUME |
| A seat repeated one thought over and over | The loop guard: the same thought 3 times in a row | Interrupt, then RESUME |
| A seat spun on its inbox (the coordinator, for 45 minutes after a gate ACCEPTED on 16 Dec) | The wedge guard: its last 10 tool calls, within 5 minutes, were one tool with no arguments | Stop that seat's runtime for this room only, start a fresh conversation (the room keeps its history), RESUME |
| A seat that owed the next step went quiet | The progress guard: nothing that moves the stage for 10 minutes | RESUME to the seat that owes the step |
| The coordinator looped on Nemotron in stage 3 | Operator, from the status branch | Moved to Kimi (mandate change, then `setmodel`); interrupts and two fresh conversations (section 8) |
| The first builder announced commits that did not exist (stage 1) | The coordinator checked each SHA with `git cat-file` | Competing builder-2 added; the first builder stopped |
| Shifts on the host died twice (16 Dec 09:36 and 21:13, exit 143) | The guardian workflow found no shift running | The guardian restarted the chain. Cause found: the daemon restored runtime PIDs from the previous machine and signalled whatever process held those numbers on the new runner. Fixed by starting each run's PIDs in their own range, saving seats only once they were stopped, and only ever killing a PID whose command line is a seat runtime |
| The GitHub account's included Actions minutes ran out on 17 Dec, so new jobs were refused | The shift did not start | Repository made public with the owner's approval (03:04 UTC); the shift was restarted and the band closed stage 4 |
| The gate's permission prompt for a cleanup command (`rm -rf` of its own scratch export) | The coordinator saw the pending prompt | The coordinator denied it by itself; nothing waited on a human |
| In room 1 (15 Dec 20:56) a verifier search over the kit folder returned single lines from the stage-2, stage-3 and stage-4 specifications | `tools/vitro` (`stage_order`), when it was run on this repository after the run. Because those lines entered the record at 20:56, the checker flags every later change to stages 1, 2 and 3 (last changes 15 Dec 23:05, 16 Dec 07:17, 17 Dec 11:01) | Each folder was still final before its own next stage was dispatched (00:19, 07:22, 12:10). The lines stayed in that one tool result; no seat cited them |
| Room 4 waited almost three days (18 Dec 04:30 to 21 Dec 04:15) | The status branch: no seat progress, provider timeouts on every Kimi call | Seats moved to Qwen4, builder-2 and gate to Claude (mandate commits); builder-2's next candidate was accepted |
| A late HIGH audit finding in stage 4 (a test-only import racing an in-flight write, inherited from stage 3) | Auditor, reproduced with a script | The gate ruled it non-blocking as a named accepted risk with a fix-forward; it is in the FINAL REPORT |

## 8. Operator actions during the judged run

The rubric says the dispatch should be the only human input. This is everything else the
operator did between the first dispatch and the last FINAL REPORT, so it can be weighed.

**In the rooms.** Each room has exactly one human message: its dispatch (`room-N.json`,
`senderType` User, besides Band's "joined the conversation" notice). The operator asked no
questions and gave no hints, approvals or reviews in any room.

**Stages 3 and 4 were dispatched a second time.** The first dispatch of all four stages
ended on 17 Dec 03:31 with four acceptances. Run against the simulator's own player, the
first stage-3 and stage-4 services did not play clean: stage 4 answered `POST /plans` after
the 1-second limit. The factory then gained one generic rule in the gate, builder and
measurer mandates: when the task ships a simulator or end-to-end player, run it at its
default size on every profile, and treat a rule break, a late answer or a misreport as a
blocking defect. `tools/ops/redo.sh` reset the result repository to `56d6bbc`, the last
commit of the first stage 3, and dispatched stage 3 in a new room at 05:36 (a first room
opened at 05:12 was abandoned after 24 minutes and is kept as
`docs/history/stage-3-first-redo-attempt-room.json`). Stage 4 followed in its own room once
stage 3 was accepted, starting from the first dispatch's opening stage-4 work: five seat
commits (builder-2's baseline copy and the verifier's sealed suite with its four
amendments), re-applied by the script with their seat authors and original dates, and the
operator as committer. Run
1's rooms 3 and 4 are `docs/history/run-1-room-3.json` and `run-1-room-4.json`, and both
lines of commits are in the history (`git log --graph`).

**Outside the rooms, through the control branch.** Every command and its commit time is in
the history of the `factory-control` branch, and every action on a seat is in that
stage's wake log.

| Stage | Action | Count | What it does |
|---|---|---:|---|
| 2 | `resume` verifier | 1 | Posts the watchdog's fixed RESUME text (it names no task) from the watchdog identity |
| 3 | `resume` coordinator, builder-2, verifier | 7 + 7 + 6 | As above |
| 3 | `interrupt` coordinator | 2 | Ends the coordinator's current turn |
| 3 | `newconv` coordinator | 2 | Fresh model conversation for that room's session; the room history stays |
| 3 | `killrt` coordinator | 1 | Stops the coordinator's runtime for that room; Band starts it again on the next message |
| 3 | `compact` verifier | 1 | Compacts the verifier's context |
| 3 | `setmodel` coordinator | 1 | Applies the coordinator's mandate model (Kimi) at once |
| 4 | `resume` verifier, builder-2, auditor | 1 + 1 + 1 | Fixed RESUME, as above |
| 4 | `setmodel` coordinator, builder, auditor | 3 | Applies the mandate's model at once |

The table above covers the first dispatch, whose rooms 1 and 2 are submitted; its stage-3
and stage-4 rows belong to the rooms now in `docs/history/`. The operator RESUMEs carry the
same fixed text as the automatic ones. That text says "automatic, from the factory
watchdog", but these were started by hand. In the four submitted rooms the watchdog posted
1,381 times; 15 of those were started by hand (1 in room 2, 14 in room 4) and the other
1,366 were automatic. Model changes to mandates
during the run are listed in section 2. All other control commands only read state: logs,
sessions, message windows, PIDs and help text.

Rooms 3 and 4, from the `factory-control` branch:

| Room | Action | Count | What it does |
|---|---|---:|---|
| 3 | none on any seat | 0 | only read-only status commands |
| 4 | `resume` builder-2, coordinator, gate, verifier, measurer, auditor | 14 | the watchdog's fixed RESUME text, as above |
| 4 | `killrt` builder-2, coordinator | 2 | stops that seat's runtime for the room |
| 4 | `newconv` coordinator | 1 | fresh model conversation, room history kept |
| 4 | `update`, `seats` | 13 | pull the factory's code and re-apply the mandates' models (section 2) |

**The host.** Shift restarts, the two shift deaths, and making the repository public to
get more Actions minutes are in section 7.

## 9. What we tried before the judged run

These are the rehearsal notes in `docs/`:

- **Rehearsal 1 (four Claude seats):** every Claude seat hit the Claude Pro 5-hour limit
  within 34 minutes. Band does not redeliver a message whose turn ended on a limit
  error, so nothing resumed. One write outside the workspace also waited 14 minutes for
  a human to approve it. Changes: the gate stays the only Claude seat; every file stays
  inside the result repository (P7.2).
- **Rehearsal 2 (OpenCode's free models):** the free allowance is one shared, unpublished
  quota per machine, and it ran out after 11 commits. Other free providers were too
  small or needed a card. Change: the models moved to NVIDIA's free developer tier.
- **Rehearsal 3 (NVIDIA tier):** one provider error stalled the whole band, which led to
  the watchdog. Nemotron 3 Ultra ignored its role: as coordinator it built the product
  alone. The verifier changed its sealed suite five times after seeing candidates, with
  no protocol message to name the cause, which led to SUITE AMENDED. And a stopped room can be revived by a stray operator message
  and spend the shared allowance, which led to one fresh room per stage.
- Nemotron returned to the band for its speed (26 against 10 tokens/s) in the
  non-coordinating seats. It moved off the coordinator again when it looped in stage 3.

## 10. Files

| Path | What it is |
|---|---|
| `mandates/` | one file per seat, named after it, starting with its harness and model |
| `PROTOCOL.md` | the rules every seat receives after its mandate |
| `DISPATCH.md` | the one message the human sends per stage, with its fields |
| `room-1.json` … `room-4.json` | the Band console's full room transcript for each submitted stage. In `room-4.json` one test-world token (a seeded random value the kit's simulator gives a local test service, inside a traceback) is replaced with `[REDACTED]`, as the kit's guide asks when its scan flags a value. Nothing else is changed |
| `docs/history/` | the first dispatch's rooms for stages 3 and 4 (the same redaction applies to `run-1-room-4.json`), and the abandoned first re-dispatch of stage 3 |
| `tools/vitro/`, `specs/verifier/`, `.vitro/` | the checker, the specification it implements, its scope file and the four seals |
| `usage.json` | Claude Code tokens for the judged gate sessions |
| `stage-1/` … `stage-4/` | the band's accepted service for each stage, each with its Dockerfile and RUN.md |
| `tools/seats.sh`, `tools/watchdog.py`, `tools/acp_noop.py`, `tools/ops/` | stand-up, watchdog, guards, autopilot, control channel |
| `tools/export/` | the read-only export of the finished run (usage, OpenCode tokens, room cross-check) |
| `tools/submission/play_quarters.py`, `.github/workflows/submission-check.yml` | the judges' steps on a fresh clone of this repository |
| `.github/workflows/factory-*.yml` | the GitHub Actions host, guardian, keepalive and export |
| `docs/` | rehearsal notes and setup findings |

## 11. The checker: `tools/vitro`

`specs/verifier/stage-1.md` … `stage-4.md` specify a reader for what a band leaves behind:
the room downloads and the git history. `tools/vitro/vitro.py` implements them (Python
standard library, plus `cryptography` for seals):

| Command | What it reports |
|---|---|
| `room <path>` | seats, human messages and whom they address, who mentions whom, reciprocal pairs, delivery time, handoff delivery and latency |
| `repo <repo>` | each commit's seat, each seat's share of messages and lines, when each stage's spec first reached the room against when the folder before it last changed, and human messages after the work started |
| `seal` / `seals [--online]` | a fingerprint of the room up to a message plus a commit's tree, signed with a project key and logged in Rekor; every check re-run, online against the log |
| `duties <repo>` | every ACCEPTED and REJECTED, the seats who wrote the commit it names, self-approval, and whether rejected work changed afterwards |
| `attest <repo> <dir>` | an in-toto review attestation per accepted commit |
| `page <repo> <out.html>` | one self-contained page: verdict, who did the work, a timeline lane per seat, approvals, seals, problems with a filter, handoffs |
| `verify <repo>` | everything, then CLEAN, CHECK or SERIOUS |

Where the specification leaves a choice, the code marks it `READING:`. Three such readings
apply here: Band's "joined the conversation" events are not human messages; a delivery
Band marked delivered whose turn end it never recorded is counted as open, not failed; and
`.vitro/scope.json` limits commits to the stage folders, because this repository also
holds the factory's own tooling.

**On this repository** (`python tools/vitro/vitro.py verify .`): 9 seats including the
watchdog, 26,080 messages, 4 dispatches, 99 seat commits in the stage folders (verifier 59,
builder-2 20, builder 15, measurer 4, coordinator 1), no unattributed commit, no self-approved acceptance,
four seals that pass every check online. Its verdict is SERIOUS, from 13 problems:
- three `stage_order`, all from the room-1 search described in section 7;
- seven `reject_ignored`: rejections (four relayed by the coordinator) after which the
  checker found no commit by the rejected commit's authors before the next verdict;
- three `unsealed_accept`: coordinator and auditor messages in room 2 that name a next step
  ("issue ACCEPTED 3998b72 … after the audit"). They are not verdicts, and the gate never
  accepted those commits.

Its header counts every verdict message: 14 ACCEPTED and 23 REJECTED, including the
coordinator's relays. The distinct gate outcomes are the 4 acceptances and 14 rejected
candidates above. Its 8 human messages are the 4 dispatches and Band's 4 "joined the
conversation" notices.

**On three past winning repositories** of the WeAreDevelopers edition (same kit format),
read as published:

| Repository | Seats | Messages | Human messages | Delivery | Handoffs delivered | Verdicts accepted / rejected |
|---|---:|---:|---:|---:|---:|---:|
| Coord | 4 | 3,776 | 1 | 5 h 34 m | 314 / 315 | 15 / 7 |
| Tablekeeper (Midnight Workshop) | 5 | 2,062 | 1 | 2 h 01 m | 242 / 242 | 8 / 0 |
| Pocketful (The Felt Five) | 6 | 6,783 | 1 | 5 h 08 m | 602 / 606 | 0 / 0 |

Each read takes seconds on a laptop. The seals of this run were made at submission time
(21 Dec 11:10 UTC), after the four acceptances: they fix the rooms and commits from that
moment on. A factory that runs `vitro seal` from its gate at each acceptance fixes them as
the work happens.

