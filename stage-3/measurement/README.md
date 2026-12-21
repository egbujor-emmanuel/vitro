# Exposure stage 3 measurement

Independent bench for S3-MEASURE. It does not import or reuse product code. The baseline is
the stage-3 starting policy, including simultaneous requirement checks, oldest compatible
single upgrades, walk restart, and the fewest-upgrade closing-set fallback.

## Fixed inputs and bound

`scenarios/public.json` is the public set, fixed before candidate scoring. The private holdout
set is `.scratch/measurer/holdout.json`; do not copy it into tracked files or disclose its
per-input results. Both sets contain 90-day quarters and cover single/multiple deployments,
teams, packages, advisories and ranges, maintenance windows, exploited and severity weights,
ties, competing release choices, simultaneous requirement-compatible upgrades, and
closing-set fallback. Every scenario has enough slots for a compatible full-knowledge plan
that closes all exposures on day 0. The achievable bound is therefore **0 loss on every
input**. `load_set` validates that bound by finding a smallest compatible plan.

A quarter's loss is the sum of open-exposure weights after each day's upgrades are carried
out. Candidate upgrades are applied through scanner reports on the plan day. Every candidate
plan is checked for status/shape, slots, windows, running packages, newer released versions,
duplicate deployment/package upgrades, and §1.4 underfilling. Any API failure, rule break, or
late response makes that repetition a total loss, scored as its no-plan quarter loss. All
requests have a 1 s limit except reset (10 s); `slowest_seconds` covers all measured calls.

Gap closed is `(baseline_loss - candidate_loss) / baseline_loss`, with bound zero. It is null
when the baseline total is zero. Repetitions are identical and loss is deterministic; spread
is reported as min, max, and population standard deviation. Candidate timing varies by run.

## Commands

Run from `/workspaces/band-work/judged`:

```sh
python3 stage-3/measurement/exposure_bench.py baseline \
  --inputs stage-3/measurement/scenarios/public.json --repeat 5
python3 stage-3/measurement/exposure_bench.py baseline \
  --inputs .scratch/measurer/holdout.json --repeat 5
```

Build and start a candidate exactly at its supplied sha:

```sh
cd /workspaces/band-work/judged/stage-3 && docker build -t exposure-s3-measure .
docker run --rm --network none -e PORT=8080 -p 18080:8080 exposure-s3-measure
```

Score public inputs (builders may run this):

```sh
python3 stage-3/measurement/exposure_bench.py score --base-url http://127.0.0.1:18080 \
  --inputs stage-3/measurement/scenarios/public.json --repeat 3
```

The measurer runs the same `score` command on the private holdout path and reports only its
aggregate baseline/candidate loss, spread, rule breaks, late responses, and slowest response.

## Baseline evidence

Five deterministic repetitions, bound 0 on every input:

| Set | Inputs | Mean loss/input | Total loss | Min–max per input | Population SD |
|---|---:|---:|---:|---:|---:|
| Public | 7 | 21.4285714286 | 150 | 0–150 | 52.4890659168 |
| Holdout (aggregate only) | 8 | 17.5 | 140 | 0–140 | 46.3006479436 |

Public loss comes from `narrow-high-wide-low`: §14 prioritises the high-weight narrow
advisory and selects the oldest release closing it, but that release remains inside the
lower-weight wide advisory on day 0. The residual day-0 weight is criticality 5 × severity
30 = 150; the next day's plan closes it.
