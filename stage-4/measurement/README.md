# Exposure stage 4 measurement

Independent bench for S4-MEASURE. It does not import or reuse product code. The baseline is
the inherited starting policy with simultaneous dependency checks, ecosystem slot/version
rules, and accepted exposures omitted from plans and assigned zero weight.

## Fixed inputs and bound

`scenarios/public.json` is the public set and `.scratch/measurer/holdout.json` is the private
holdout. They were frozen before candidate scoring. The 12 public and 13 holdout inputs cover
90-day defaults and small quarters, single/multiple deployments, teams, packages, advisories
and ranges, maintenance windows, exploited/severity weights, ties, competing releases,
requirements and closing sets, all four ecosystems, yanks, and full/partial accepted risk.
Every input has a full-knowledge day-zero plan with zero loss; accepted exposures already
have zero weight. The achievable bound is therefore **0 loss on every input**.

Loss is the sum of open-exposure weights after each day's upgrades; accepted exposures weigh
zero. Candidate upgrades are applied through scanner reports. Plans are checked for status,
shape, slots, windows, freezes, running packages, released/non-yanked newer versions,
requirements, duplicates and inherited rule 4 underfilling, excluding accepted exposures.
An API failure, rule break or late response makes that repetition a total loss scored as its
no-plan loss. Requests have a 1 s limit, except reset (10 s).

## Commands

Run from `/workspaces/band-work/judged`:

```sh
python3 stage-4/measurement/exposure_bench.py baseline \
  --inputs stage-4/measurement/scenarios/public.json --repeat 3
python3 stage-4/measurement/exposure_bench.py baseline \
  --inputs .scratch/measurer/holdout.json --repeat 3
python3 stage-4/measurement/exposure_bench.py score --base-url http://127.0.0.1:18080 \
  --inputs stage-4/measurement/scenarios/public.json --repeat 3
python3 stage-4/measurement/exposure_bench.py score --base-url http://127.0.0.1:18080 \
  --inputs .scratch/measurer/holdout.json --repeat 3
```

The supplied default-size simulator covers standard, shared, staggered and interrupted
profiles, each with 200 deployments, 400 advisories and 90 days:

```sh
/workspaces/starfield-buildathon-2026/.venv/bin/python \
  stage-4/measurement/simulator_audit.py --base-url http://127.0.0.1:18080 --seed 7
```

## Baseline and candidate evidence

Repeat-3 static-set results; spread is min–max per input and population SD:

| Set | Inputs | Baseline total | Baseline mean | Baseline spread | Bound |
|---|---:|---:|---:|---:|---:|
| Public | 12 | 150 | 12.5 | 0–150; SD 41.4578098794 | 0 each |
| Holdout (aggregate only) | 13 | 140 | 10.7692307692 | 0–140; SD 37.3057097015 | 0 each |

Public baseline loss comes only from `narrow-high-wide-low`: the starting policy chooses the
oldest release closing the high-weight narrow advisory, leaving the lower-weight wide
advisory open for day 0 (loss 150), then closes it the next day.

Frozen candidate `42a63018327959d534ccd60ac05195dc8ead4faf` scored exactly the same static
loss on both sets (public 150, holdout 140; gap closed 0%), with no static rule breaks and
slowest calls 0.019917158 s public and 0.017242691 s holdout. In the default-size simulator,
all four public-seed profiles and all four holdout-seed profiles failed the time limit and
count as total losses. Public failures were `POST /plans` over 1 s. This candidate therefore
has neither holdout improvement nor the required zero rule breaks/timely responses.

Frozen replacement `ecef91e4f2badece2b7ef8e9c522889969a04642` was scored on the same
inputs. Static loss remained public 150 and holdout 140 (0% gap closed), with zero static
breaks and slowest calls 0.017788348 s public and 0.043803026 s holdout. All eight
default-size generated quarters again timed out (four plan timeouts per public/private seed,
with two subsequent private-seed reset timeouts). It therefore did not repair the latency
failure and also failed P9.

Frozen round-3 candidate `9214a2e158ce4d6ac34fab8368136e140df4d7b3` was exported to
`.scratch/measurer/candidate-9214a2e`; both that export and its Docker `/app/lib/service.js`
matched SHA-256 `282f043aa585541a764cb3a992191456ad54208b3538aefc973db5e6c7daa8b8`.
Docker image was `sha256:d2017c0d6e86e8a493dbc8faa10cd6243ef193f16e0a5d8d4c192b5fa0ae1c4b`.
Static repeat-3 loss was 0 on both sets: public baseline/candidate 150/0 and holdout
140/0, candidate mean/min/max/population SD all 0, and 100% of the achievable gap closed.
There were zero static rule breaks or late responses; slowest calls were 0.055961554 s
public and 0.022942841 s holdout. The public `narrow-high-wide-low` day-zero loss is gone.

The same candidate passed `world_4.audit` for all eight default-size quarters, each completing
90 days with zero rule breaks or late responses. Public seed 7 losses were 142990262
(standard), 143710912 (shared), 144045499 (staggered), and 166974263 (interrupted):
total 597720936, mean 149430234, spread 142990262–166974263, SD 10136224.741903836.
Their slowest calls were 0.631747161, 0.519841644, 0.921960418, and 0.650863351 s.
Private seed 19 aggregate loss was 1835376342, mean 458844085.5, spread
428234829–516153273, SD 34767291.890905745; its slowest call was 0.754580224 s.
Per-profile holdout figures remain private. Generated quarters were run in profile batches
to avoid the command runner's 600-second limit; the raw outputs are retained under
`.scratch/measurer/simulator-9214a2e-*.json`. Static raw outputs are
`.scratch/measurer/score-9214a2e-{public,holdout}.json`. The measurement container was
stopped and removed after these runs. On these frozen bench inputs, the candidate met the
measured P9 requirements. A subsequent independent AUDIT nevertheless found an L13
underfill outside these inputs: the bounded 64-state search can return an empty plan despite
a valid compatible two-upgrade closing bundle. Scoring on this sha is stopped; its SCORE
remains measurement evidence only and does not establish stage acceptance.
