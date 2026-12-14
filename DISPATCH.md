# Dispatch

The one message the human sends to start a run. It is the run's only human input: after
it, nobody outside the band writes in the room until the coordinator's FINAL REPORT.

Fill the `<…>` fields, send it to the coordinator, and send nothing else. It names the
specification files rather than pasting them, so the coordinator opens each one only when
its stage starts.

It must not choose a design, judge a candidate, or carry anything from a later stage.

```text
@<coordinator handle>

You are the coordinator. Build every stage below, one at a time, with the band in this
room. Your mandate and PROTOCOL.md tell you how the band works; this message is the task.

Workspace root: <WORKSPACE>
Result repository: <WORKSPACE>/band-work/<result folder>   (absolute path; every seat
  commits here under its own Git name and email)
Specifications: <absolute path>/stage-1.md … stage-<N>.md
Checks that come with the task: <command, or "none">   (evidence, never requirements)
Folder layout in the result repository: stage-1/ … stage-<N>/. Each folder is a complete,
  buildable service with its own Dockerfile, RUN.md and source. stage-<k+1>/ starts as a
  copy of the accepted stage-<k>/ (without any .git directory) and is widened to the next
  specification. Earlier folders never change after their stage closes.
Seal command (gate runs it on every ACCEPTED, P8): <command, or "none">

Read each specification only when its stage starts. Do not open a later specification
until STAGE CLOSED for the stage before it.

Run independent work in parallel. Run one heavy check at a time on this machine.
Nobody outside the band will answer questions: resolve them with RULINGs, and record
anything you cannot resolve as BLOCKED in the stage outcome.

Finish with the FINAL REPORT.
```

## Fields

| Field | Rehearsal 1 (verifier) | Judged run |
|---|---|---|
| Specifications | `vitro/specs/verifier/stage-1.md` … `stage-4.md` | the track's `spec/stage-1.md` … `stage-4.md` |
| Checks | none | the track's harness command, as the participant guide gives it |
| Seal command | `none` (the tool is being built) | the `vitro seal` built in rehearsal 1 |
