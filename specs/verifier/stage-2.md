# VITRO verifier — stage 2: the room and the code together

Stage 1's `vitro room` is unchanged. Stage 2 reads a submission repository, ties its git
history to its room, and shows the result as a page a judge can read.

## 7. `vitro repo <repository>`

`<repository>` is a git working tree whose root holds the room download or downloads
(section 3). VITRO runs `git` inside the container; the repository is mounted read-only.

The output is stage 1's report for the room, followed by these keys:

```
  "commits": [ {"sha", "at", "author", "email", "seat", "files", "added", "deleted"} ],
                                                       sorted by at
  "share": [ {"seat", "spoke", "commits", "lines"} ],  sorted by seat
  "stages": [ {"stage", "material_at", "last_change", "changed_after_next"} ],
                                                       sorted by stage
```

- `at` is the committer date.
- `files`, `added` and `deleted` come from the commit's numstat. Binary files count as 0
  lines.
- `lines` is `added` + `deleted`.

### 7.1 Which seat made a commit

1. If `.vitro/identities.json` exists, it maps author emails or author names to seat
   names, and it wins.
2. Otherwise a commit belongs to the seat whose name equals the author name, once both
   are lower-cased with everything except letters and digits removed.
3. A commit that matches no seat has `seat` `null`.

### 7.2 Stages

A stage folder is a top-level folder named `stage-1` … `stage-4`. For each one:

- **material_at** is the `insertedAt` of the first message, from anyone, whose `content`
  contains `stage-<N>.md`. It is `null` if none does.
- **last_change** is the `at` of the last commit that changed a file in the folder.
- **changed_after_next** is `true` when stage N+1's `material_at` is not `null` and is
  earlier than stage N's `last_change`.

## 8. Problems added in stage 2

| Code | When |
|---|---|
| `unattributed_commit` | a commit has `seat` `null`; one problem per commit, detail = sha and author |
| `outside_activity` | a commit's `at` is more than 10 minutes before its seat's first activity or after its last activity |
| `one_seat_carries` | one seat holds 90% or more of all spoken messages, or of all lines |
| `stage_order` | a stage has `changed_after_next` `true` |
| `human_after_start` | a human message is later than the first seat activity and does not contain `stage-<N>.md` for some N. Only a message that dispatches a stage counts as a dispatch |

## 9. `vitro page <repository> <output.html>`

This writes one self-contained HTML file: no network requests, no external files, no
scripts loaded from elsewhere. It shows the `vitro repo` report to a judge who has never
seen the tool.

1. **Verdict at the top.** The page opens with one of:
   - **Clean**: no problems;
   - **Check these**: problems, none of them `unattributed_commit`, `stage_order` or
     `human_after_start`;
   - **Serious**: any of those three.

   The verdict also gives the count of problems and the delivery time.
2. **Who did the work.** A table of seats: spoken messages, commits, lines, and each
   seat's share as a bar.
3. **Timeline.** One horizontal lane per seat across the delivery time. A mark for each
   spoken message and each commit, human messages on their own lane, and stage material
   arrivals as vertical lines.
4. **Problems.** Each problem with its code in plain words and its detail. A judge can
   filter the list by code.
5. **Handoffs.** Delivered, failed, median and slowest delivery.

**States the page must show clearly:**
- a room with no problems;
- a room with problems;
- a repository with no commits;
- a room with no human message.

**Presentation:**
- It reads well at 390, 768 and 1440 pixels wide, with no horizontal scrolling of the
  page itself (the timeline may scroll inside its own frame).
- Text contrast is at least 4.5:1.
- Every control is reachable by keyboard and has an accessible name.

Elements carry these `data-testid` values: `verdict`, `seat-row`, `timeline`, `problem`,
`problem-filter`, `handoffs`.

`vitro page` exits as `vitro repo` would for the same repository.
