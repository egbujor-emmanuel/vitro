# VITRO verifier — stage 1: reading a room

VITRO reads the record a team of coding agents leaves behind and reports what really
happened. Stage 1 reads one room download and reports who took part, who spoke to whom,
whether every message reached its addressees, and how long the work took.

## 1. Rules for every stage

1. VITRO is a command-line program, `vitro`, run inside a container built from the
   stage folder's `Dockerfile`. `RUN.md` in the stage folder says how to build the image
   and run a command against a folder on the host.
2. It needs no network at run time. Every dependency is installed when the image is
   built and pinned to an exact version.
3. Output goes to standard output as one JSON document, UTF-8, keys in the order this
   specification lists them. Diagnostics go to standard error.
4. Exit codes:
   - 0: the input was read and no problem was found;
   - 1: the input was read and at least one problem was found;
   - 2: the input could not be read.
5. Times are ISO 8601 in UTC with millisecond precision and a `Z` suffix. Durations are
   seconds, rounded to one decimal.
6. Lists are sorted as each section says. Ties are broken by `id`, ascending.
7. A room of 10,000 messages must be read and reported within 5 seconds on 2 CPUs.

## 2. The room download

A room download is a JSON object with at least these keys: `exportedAt`, `filters`,
`messages`, `room`, `scope`. `room` holds `id` and `title`. `messages` is a list of
message objects, each with at least:
- `id`, `insertedAt`, `messageType`, `content`;
- `threadId`, `metadata`;
- `senderId`, `senderType` (`Agent` or `User`), `senderName`.

Downloads may carry more keys. They must be ignored.

A typed mention of a participant is stored in `content` as `@[[<participant id>]]`. That
is the only form a mention takes.

`metadata.deliveryStatus`, when present on a message, maps each addressee's participant
id to an object holding `attempts`: a list of objects with `startedAt`, `completedAt`,
`status` (`success` or anything else) and `error`.

## 3. Input

`vitro room <path>`

- If `<path>` is a file, it is the room download.
- If `<path>` is a folder holding `room.json`, that file is the download.
- Otherwise the folder's `room-1.json` … `room-4.json` that exist are read, and their
  messages merged in file order then by `insertedAt`. A message id that appears in two
  files is counted once.
- If both `room.json` and any `room-N.json` exist, that is a problem
  (`both_room_forms`) and `room.json` is used.

Input that is not valid JSON, or has no `messages` list, exits 2 with one line on
standard error naming the file and the reason.

## 4. Definitions

- A **seat** is a distinct `senderId` with `senderType` `Agent`.
- A **human** is a distinct `senderId` with `senderType` `User`.
- A seat **speaks** in a message whose `messageType` is `text`.
- **Activity** is any message from a seat except `messageType` `participant`.
- The **delivery time** is the time from a seat's first activity to the last activity
  of any seat.

## 5. Output

```
{
  "room": {"id": ..., "title": ...},
  "exported_at": ...,
  "scope": ...,
  "messages": <total>,
  "by_type": {<messageType>: <count>, ...},          sorted by type
  "seats": [ {"id", "name", "messages", "spoke", "first_activity", "last_activity"} ],
                                                       sorted by name
  "humans": [ {"id", "name", "messages"} ],            sorted by name
  "human_messages": [ {"id", "at", "length", "to": [seat names]} ],  sorted by at
  "delivery_seconds": ...,
  "mentions": [ {"from", "to", "count"} ],             sorted by from, then to
  "reciprocal_pairs": [ [a, b] ],                      a < b, sorted
  "deliveries": {
     "addressed": <count of (message, addressee) pairs with a deliveryStatus>,
     "succeeded": ..., "failed": ...,
     "median_seconds": ..., "max_seconds": ...,
     "failures": [ {"message_id", "to", "error"} ]     sorted by message_id
  },
  "problems": [ {"code", "detail"} ]                   sorted by code, then detail
}
```

- `messages` and `by_type` count every message.
- `seats[].messages` counts every message by that seat, and `spoke` counts its `text`
  messages.
- `human_messages[].length` is the number of characters in `content`, and `to` names
  the seats it mentions.
- `mentions` counts, for each pair of different seats, the `text` messages from the
  first that mention the second. Mentions inside other message types never count.
- A **reciprocal pair** is two seats that each mention the other at least once.
- For `deliveries`:
  - a pair **succeeded** when its last attempt has `status` `success`;
  - its **latency** is that attempt's `completedAt` minus the message's `insertedAt`;
  - `median_seconds` and `max_seconds` cover succeeded pairs only;
  - a pair whose last attempt is not `success` is a failure, and `error` is that
    attempt's `error`.
- When nothing is counted, `median_seconds` and `max_seconds` are `null`.

## 6. Problems

| Code | When |
|---|---|
| `not_a_download` | a required top-level key, or a required message key, is missing; the detail names which |
| `filtered` | `scope` is present and is not `full` |
| `too_few_seats` | fewer than 3 seats |
| `no_reciprocal_pair` | no reciprocal pair |
| `both_room_forms` | see section 3 |
| `delivery_failed` | one problem per failed delivery; the detail names the message id and the seat |
