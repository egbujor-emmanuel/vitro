# VITRO verifier — stage 3: seals

A room download and a git history can both be edited after the fact. A **seal** fixes,
at a moment during the work, a fingerprint of the room so far and of the code. It is
signed and recorded in a public log, so anyone can later check that neither was changed
or backdated. Stage 3 adds writing seals and checking them.

## 10. The room fingerprint

The fingerprint of a room up to a message M is computed as follows.

1. Take the messages in download order (section 3) up to and including M.
2. For each message, build a JSON object of exactly these fields:
   - `id`, `insertedAt`, `messageType`, `content`;
   - `senderId`, `senderType`, `threadId`.

   Serialize it with keys sorted, no whitespace, and non-ASCII characters kept as they
   are.
3. Join the serializations with a single `\n`, encode as UTF-8, and take SHA-256 in
   lowercase hex.

`metadata` is left out, because delivery details are still written after a message is
sent.

## 11. `vitro seal`

`vitro seal --room-id <id> --message <message id> --room <download> --repo <repository> --commit <sha> --key <private key PEM> [--log <url>]`

1. Compute the room fingerprint up to `--message`.
2. Resolve `--commit` to its full sha and its tree sha.
3. Build the seal body:

   ```
   {"room_id", "message_id", "room_fingerprint", "commit", "tree", "sealed_at"}
   ```

   `sealed_at` is the current time.
4. Sign the SHA-256 of the body's canonical serialization (keys sorted, no whitespace)
   with the ECDSA P-256 key. Add `signature` (base64 DER) and `public_key` (PEM).
5. Unless `--log` is `none`, submit the signature, public key and digest to the
   transparency log at `--log`. The default is Sigstore's public Rekor,
   `https://rekor.sigstore.dev`, through its v1 API as a `hashedrekord` entry
   (`POST /api/v1/log/entries`). Add `log`:

   ```
   {"url", "entry", "index", "integrated_at"}
   ```
6. Append the seal as one line to `.vitro/seals.jsonl` in the repository, and print it.

Exits 2 when the message or commit does not exist, or the log refuses the entry. The
reason goes on standard error, and nothing is appended.

`vitro keygen <directory>` writes `seal.key` (private, file mode 600) and `seal.pub`.

## 12. `vitro seals <repository> [--online]`

Checks every line of `.vitro/seals.jsonl` against the repository and its room download.
The output is stage 2's `vitro repo` report followed by:

```
  "seals": [ {"line", "message_id", "commit", "sealed_at", "checks": {...}, "ok"} ]
```

`checks` holds a boolean for each of:
- `message`: the message exists in the room;
- `fingerprint`: recomputing the fingerprint gives the same value;
- `commit`: the commit exists and has the same tree;
- `signature`: the signature verifies against `public_key`;
- `order`: `sealed_at` is not earlier than the previous line's, and not earlier than the
  message's `insertedAt`;
- `log`: only with `--online`; the log holds an entry for this signature and digest, and
  its integration time is within 10 minutes after `sealed_at`.

Without `--online`, `log` is `null`.

`ok` is true when every check that is not `null` is true.

### 12.1 Problems added in stage 3

| Code | When |
|---|---|
| `seal_broken` | a seal with `ok` false; the detail names the failed checks |
| `same_key_required` | seals in one file use more than one public key |
| `unsealed_tail` | stage folders changed in commits after the last sealed commit |

## 13. The page

`vitro page` adds a **Seals** section:
- each seal with its time, its commit, and a mark for each check;
- the verdict counts `seal_broken` as serious.

The section has the `data-testid` `seals`.
