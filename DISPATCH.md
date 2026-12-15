# Dispatch

The message the human sends to start one stage. Each stage runs in a room of its own
(`room-1.json` … `room-4.json` in the submission), and its dispatch is that room's only
human input: after it, nobody outside the band writes in the room until the
coordinator's FINAL REPORT for the stage.

One room per stage keeps each stage's evidence separate and lets a stage start on a
fresh model allowance; the delivery time is the sum of the rooms' spans, so the wait
between stages does not count.

Fill the `<…>` fields, send it to the coordinator, and send nothing else. It names the
specification file rather than pasting it. It must not choose a design, judge a
candidate, or carry anything from a later stage.

```text
@<coordinator handle>

You are the coordinator. Build stage <N> with the band in this room. Your mandate and
PROTOCOL.md tell you how the band works; this message is the task.

Result repository: <absolute path>   (every seat commits here under its own Git identity)
Specification for this stage: <absolute path>/stage-<N>.md
Previous stage: <"none" | "stage-<N-1>/ in the result repository, accepted and final">
Stage folder: stage-<N>/. <For N = 1: "Create it."  For N > 1: "Start it as a copy of
  stage-<N-1>/ (without any .git directory) and widen the copy to this specification.
  Never change stage-<N-1>/.">
  The folder is a complete, buildable service with its own Dockerfile, RUN.md and source.
Checks that come with the task: <command, or "none">   (evidence, never requirements)
Seal command (gate runs it on every ACCEPTED, P8): <command, or "none">

Open no specification other than the one named here.
Run independent work in parallel. Run one heavy check at a time on this machine.
Nobody outside the band will answer questions: resolve them with RULINGs, and record
anything you cannot resolve as BLOCKED in the stage outcome.

Finish with the FINAL REPORT for this stage.
```

## Fields

| Field | Rehearsals (verifier) | Judged run |
|---|---|---|
| Specification | `vitro/specs/verifier/stage-<N>.md` | the track's `spec/stage-<N>.md` |
| Checks | none | the track's harness command, as the participant guide gives it |
| Seal command | `none` until the band has built `vitro seal` | `none`: the band's VITRO reached stage 1 only (`vitro report`, `vitro problems`) |

On the factory machine, `bash tools/ops/stage.sh <N> [--post]` opens a judged stage: it refreshes the kit
and every seat's instructions, creates the stage's own room named `VITRO JUDGED stage <N>`, points the
watchdog at it, and writes this dispatch filled in (`/workspaces/band-work/ops/dispatch-s<N>.txt`). With
`--post` it sends the dispatch as the human, so the message cannot land in the wrong room.

