# VITRO

**Team:** Attrito · **Track:** Exposure · **Event:** Dark Factory hackathon (Starfield Labs × BAND), December 2026

VITRO is an eight-seat band in Band Desktop that turns one specification into an accepted
service, with no human in the room after each stage's single dispatch message. One seat
writes the product. Another writes an independent test suite and seals it before it reads
any product file. A gate accepts or rejects an exact commit using only evidence it
reproduces itself, including the simulator's own player run against the service.

VITRO also ships the tool that checks all of this: [`tools/vitro`](tools/vitro), a reader for
any Band room download plus its git history. It reports who did the work, whether a human
spoke after a dispatch, whether a later spec reached the room early, who approved what, and
whether a seat approved its own work. It seals each acceptance in Sigstore's public Rekor log.

The band took Exposure through **all four stages**, with four rooms and four ACCEPTED commits.

| | |
|---|---|
| Room replay and checker report | **<https://egbujor-emmanuel.github.io/vitro/>** |
| Seals of the four acceptances (Rekor) | [4526823872](https://search.sigstore.dev/?logIndex=4526823872) · [4526824567](https://search.sigstore.dev/?logIndex=4526824567) · [4526825415](https://search.sigstore.dev/?logIndex=4526825415) · [4526826282](https://search.sigstore.dev/?logIndex=4526826282) |
| Demo video (2 min 9 s) | [`docs/submission/VITRO-demo.mp4`](docs/submission/VITRO-demo.mp4) |
| Presentation | [`docs/submission/VITRO-deck.pdf`](docs/submission/VITRO-deck.pdf) |

The replay page shows the checker's own verdict on this repository, SERIOUS, read literally
from its specification: every commit is tied to a seat and every seal verifies, and
the 13 problems it lists are explained one by one in [FACTORY.md §11](FACTORY.md#11-the-checker-toolsvitro).
Its header counts every verdict message, relays included; the gate's own outcomes are the
4 acceptances and 14 rejected candidates below.

## How to test

You need Python 3.12+, Git and Docker. Node 22+ runs a stage without Docker.

**1. Run the kit's checks on a fresh clone**

```sh
git clone https://github.com/egbujor-emmanuel/vitro.git
git clone https://github.com/band-ai/starfield-buildathon-2026.git kit
cd kit
python -m harness check ../vitro --track exposure
python -m harness run --track exposure --repo ../vitro --all --mode isolated
```

**2. Run the final service and open its dashboard**

```sh
cd ../vitro
docker build -t vitro-stage4 stage-4
docker run --rm -e PORT=8080 -p 8080:8080 vitro-stage4
```

Then open <http://localhost:8080/dashboard>. `GET /health` returns 200 once the service is
ready. Without Docker: `node stage-4/server.js`. Each `stage-N/RUN.md` gives the exact
commands for that stage, and every stage folder builds and runs on its own.

**3. Check the room and the history with VITRO** (Python 3.12+, `pip install cryptography`)

```sh
python tools/vitro/vitro.py verify .              # one line per section, then CLEAN / CHECK / SERIOUS
python tools/vitro/vitro.py seals . --online      # re-checks the four seals against Rekor
python tools/vitro/vitro.py page . report.html    # the page published at the link above
python tools/vitro/vitro.py verify <any other submission>
```

## The submitted run

| Stage | Room | Dispatch (UTC) | Gate ACCEPTED | Candidates rejected | Accepted commit |
|---|---|---|---|---|---|
| 1 | [`room-1.json`](room-1.json) | 15 Dec 07:27:56 | 15 Dec 23:39:47 | 4 | `435dcd5` |
| 2 | [`room-2.json`](room-2.json) | 16 Dec 00:19:04 | 16 Dec 06:58:56 | 5 | `c571ffd` |
| 3 | [`room-3.json`](room-3.json) | 17 Dec 05:36:26 | 17 Dec 11:53:34 | 2 | `400cb3b` |
| 4 | [`room-4.json`](room-4.json) | 17 Dec 12:10:59 | 21 Dec 07:07:37 | 3 | `075a173` |

Each room holds exactly one human message, the stage's dispatch, plus Band's "joined the
conversation" notice. Stages 3 and 4 are the band's second dispatch of those stages. The
first run's stage-3 and stage-4 services passed the shipped checks but not the simulator's
own player (its stage-4 service answered after the 1-second limit), so the factory gained an
end-to-end play rule (FACTORY.md §8) and both stages were dispatched again in fresh rooms. The first dispatches' rooms are kept in [`docs/history/`](docs/history/), and the git
history holds both lines.

On the stage-4 acceptance the gate ran the kit's harness in isolated mode (stages 1–4 pass),
81 independent tests, the simulator's own player on every profile, and 14 planted faults.

## Where to look

| To see | Open |
|---|---|
| How the factory works, what it cost, what failed and how it recovered | [`FACTORY.md`](FACTORY.md) |
| Each seat's instructions, harness and model | [`mandates/`](mandates/) |
| The rules every seat follows (CANDIDATE, ACCEPTED, RULING, STAGE CLOSED) | [`PROTOCOL.md`](PROTOCOL.md) |
| The one message a human sent per stage | [`DISPATCH.md`](DISPATCH.md) |
| The full conversation of each stage | `room-1.json` … `room-4.json` |
| The built service, one complete folder per stage | `stage-1/` … `stage-4/` |
| The checker, its specification, and the seals | [`tools/vitro/`](tools/vitro/), [`specs/verifier/`](specs/verifier/), [`.vitro/seals.jsonl`](.vitro/seals.jsonl) |
| Token use per model, from the kit's `harness usage` | [`usage.json`](usage.json) |
| The machine that runs the band on GitHub Actions, and its watchdog | [`tools/`](tools/), [`.github/workflows/`](.github/workflows/) |

## What makes the work provable

- **The suite comes before the product.** The verifier writes and seals its tests from the
  specification alone, then runs them on exact commit SHAs.
- **Acceptance is reproduced, not reported.** The gate exports the candidate commit into a
  clean directory, rebuilds it, reruns every suite and plays the simulator end to end before
  it says ACCEPTED.
- **The tests are tested.** The gate plants defects in throwaway copies of the product and
  checks that the suites catch them.
- **The roster is decided at runtime.** The coordinator adds only the seats a stage needs and
  says why in its ROSTER message: no customer seat in stage 1, which has no interface.
- **The record is checkable by anyone.** `tools/vitro` ties every commit to a seat, every
  verdict to the commit it names, and every stage folder's last change to the moment the next
  spec reached the room. The seals fix the four acceptances in a public log.
