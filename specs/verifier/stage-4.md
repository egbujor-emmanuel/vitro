# VITRO verifier — stage 4: who approved what

Teams of agents approve each other's work in the room. Stage 4 finds those approvals,
checks that nobody approved their own work and that every approval names code that
exists, and writes each approval as a standard attestation.

## 14. Verdicts

A **verdict** is a seat's `text` message containing `ACCEPTED <sha>` or
`REJECTED <sha>`, where `<sha>` is 7 to 40 hexadecimal characters. The word must be in
capitals and stand on its own.

`.vitro/verdicts.json`, if present, replaces both words with lists of words for each
kind. For example:

```
{"accept": ["ACCEPTED", "APPROVED"], "reject": ["REJECTED"]}
```

A message may hold several verdicts. Each is counted.

## 15. `vitro duties <repository>`

The output is stage 3's `vitro seals` report followed by:

```
  "verdicts": [ {"message_id", "at", "seat", "kind", "commit", "authors", "self_approved",
                 "changed_after_reject", "sealed"} ]   sorted by at
```

- `commit` is the full sha the short sha resolves to, or `null` if it resolves to none
  or to more than one.
- **`authors`** are the seats of the commits that are ancestors of `commit` (itself
  included) and not ancestors of the commit of the previous `accept` verdict. It is
  sorted.
- **`self_approved`** is true for an `accept` verdict whose `seat` is one of the
  `authors`.
- **`changed_after_reject`**, for a `reject` verdict, is true when a commit by one of its
  `authors` comes after the verdict and before the next verdict on a different commit.
  It is `null` for `accept`.
- **`sealed`**, for an `accept` verdict, is true when a seal line in
  `.vitro/seals.jsonl` names the same commit and passes every offline check. It is
  `null` for `reject`.

### 15.1 Problems added in stage 4

| Code | When |
|---|---|
| `self_approved` | an `accept` verdict with `self_approved` true |
| `unknown_commit` | a verdict whose `commit` is `null` |
| `reject_ignored` | a `reject` verdict with `changed_after_reject` false |
| `unsealed_accept` | an `accept` verdict with `sealed` false, when the repository has a seal file |

`self_approved` is serious on the page.

## 16. `vitro attest <repository> <directory>`

For each `accept` verdict with a non-null `commit`, write
`<directory>/<commit>.intoto.json`. It holds an in-toto Statement v1:

```
{
  "_type": "https://in-toto.io/Statement/v1",
  "subject": [ {"name": "<repository folder name>", "digest": {"gitCommit": "<commit>"}} ],
  "predicateType": "https://in-toto.io/attestation/review/v0.1",
  "predicate": {
    "reviewer": "<seat>",
    "authors": [...],
    "self_approved": ...,
    "room_id": "...",
    "verdict_message_id": "...",
    "verdict_at": "...",
    "room_fingerprint": "<fingerprint up to the verdict message>",
    "seal": <the matching seal line, or null>
  }
}
```

The files are written with keys in the order shown and two-space indentation. Then
print the list of files written, sorted.

## 17. `vitro verify <repository>`

`vitro verify` runs everything and prints one line per section, then the overall
verdict: `CLEAN`, `CHECK` or `SERIOUS`, using the same rules as the page.

Exit codes:
- 0 for `CLEAN`;
- 1 for `CHECK`;
- 3 for `SERIOUS`;
- 2 when the input cannot be read.

## 18. The page

`vitro page` adds an **Approvals** section, with the `data-testid` `approvals`.

- **Each verdict:** who gave it, on what commit, who wrote that commit, and whether it
  was sealed.
- **Each reject:** whether the work changed after it.
