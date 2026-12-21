# VITRO

**Team:** Attrito · **Track:** Exposure · **Event:** Dark Factory hackathon (Starfield Labs × BAND), December 2026

VITRO is an eight-seat band in Band Desktop that turns one specification into an accepted
service, with no human in the room after each stage's single dispatch message. One seat
writes the product. Another writes an independent test suite and seals it before it reads
any product file. A third seat, on a different model family from every writer, accepts or
rejects an exact commit using only evidence it reproduces itself.

The band took Exposure through **all four stages**: four rooms, four ACCEPTED commits, 11
rejected candidates on the way, 45 h 22 m of seat time in total.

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
ready. Without Docker: `node stage-4/server.js`.

Every stage folder builds and runs on its own the same way. Each `stage-N/RUN.md` gives the
exact commands for that stage.

## The run

| Stage | Room | Dispatch (UTC) | Gate ACCEPTED | Seat span | Candidates rejected | Accepted commit |
|---|---|---|---|---|---|---|
| 1 | [`room-1.json`](room-1.json) | 15 Dec 07:27:56 | 15 Dec 23:39:47 | 16 h 53 m | 4 | `435dcd5` |
| 2 | [`room-2.json`](room-2.json) | 16 Dec 00:19:04 | 16 Dec 06:58:56 | 7 h 22 m | 5 | `c571ffd` |
| 3 | [`room-3.json`](room-3.json) | 16 Dec 07:22:49 | 16 Dec 17:56:57 | 13 h 19 m | 2 | `494214c` |
| 4 | [`room-4.json`](room-4.json) | 16 Dec 19:41:30 | 17 Dec 02:30:07 | 7 h 49 m | 0 | `13958c2` |

Each room holds exactly one human message: the stage's dispatch. Everything after it is
the seats talking to each other through `@handle` mentions.

## Where to look

| To see | Open |
|---|---|
| How the factory works, what it cost, what failed and how it recovered | [`FACTORY.md`](FACTORY.md) |
| Each seat's instructions, harness and model | [`mandates/`](mandates/) |
| The rules every seat follows (CANDIDATE, ACCEPTED, RULING, STAGE CLOSED) | [`PROTOCOL.md`](PROTOCOL.md) |
| The one message a human sent per stage | [`DISPATCH.md`](DISPATCH.md) |
| The full conversation of each stage | `room-1.json` … `room-4.json` |
| The built service, one complete folder per stage | `stage-1/` … `stage-4/` |
| Token use per model, from the kit's `harness usage` | [`usage.json`](usage.json) |
| The machine that runs the band on GitHub Actions, and its watchdog | [`tools/`](tools/), [`.github/workflows/`](.github/workflows/) |

## What makes the work provable

- **The suite comes before the product.** The verifier writes and seals its tests from the
  specification alone, then runs them on exact commit SHAs.
- **Acceptance is reproduced, not reported.** The gate exports the candidate commit into a
  clean directory, rebuilds it, reruns every suite and plays the stage end to end before it
  says ACCEPTED.
- **The tests are tested.** On the stage-4 acceptance the gate planted 15 defects in
  throwaway copies of the product; the final suite caught all 15.
- **No silent hand-offs.** Every CANDIDATE, SUITE AMENDED, AUDIT, RULING, ACCEPTED and
  REJECTED is a room message with the exact commit it refers to.
