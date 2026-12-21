#!/usr/bin/env bash
# Open one judged stage, so the machine spends minutes, not hours, on setup:
#   1. refresh the kit, the daemon and every seat's instructions (mandate + PROTOCOL.md);
#   2. create the stage's own room (coordinator, the human, the watchdog) and name it;
#   3. point the watchdog and the operator scripts at that room;
#   4. write the dispatch, filled in from DISPATCH.md, and with --post send it as the human.
# Never put <...> in the dispatch: Band drops it as markup, and the rest of that line with it
# (judged stage 1 lost its --out and --mode isolated notes this way).
# Usage (on the factory machine): bash tools/ops/stage.sh <stage number> [--post]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
RUN_LABEL=JUDGED
[ -f "$OPS/run.env" ] && . "$OPS/run.env"
N=${1:?usage: stage.sh <stage number> [--post]}
POST=${2:-}
KIT=/workspaces/starfield-buildathon-2026
REPO=$WORK/judged
CHECKS=$WORK/checks

git -C "$KIT" pull -q --ff-only 2>/dev/null || echo "kit: no update fetched"
echo "kit at $(git -C "$KIT" log -1 --format='%h %ad' --date=short)"
mkdir -p "$OPS" "$CHECKS" "$WORK/watchdog"
timeout 60 bash "$here/snap.sh" > /dev/null 2>&1 || true   # starts the daemon if it is down
for i in $(seq 1 30); do band daemon status 2>/dev/null | grep -q "^daemon running" && break; sleep 2; done
(cd /workspaces/vitro && bash tools/seats.sh /workspaces > "$OPS/seats-s$N.log" 2>&1) || { tail -5 "$OPS/seats-s$N.log"; exit 1; }
echo "seats refreshed"
[ -d "$REPO/.git" ] || git -C "$(mkdir -p "$REPO" && echo "$REPO")" init -q -b main
# A redo can seed this stage with the band's own commits from an earlier attempt (tools/ops/redo.sh),
# replayed with their seat authors, so the stage starts from that work instead of from nothing.
SEED_SRC=; [ -f "$OPS/seed.env" ] && . "$OPS/seed.env"
seed_var="SEED_$N"; seed="${!seed_var:-}"
if [ -n "$seed" ] && [ ! -d "$REPO/stage-$N" ]; then
  git -C "$REPO" fetch -q "$SEED_SRC" "seed-s$N"
  GIT_COMMITTER_NAME=operator GIT_COMMITTER_EMAIL=operator@seats.invalid \
    git -C "$REPO" cherry-pick --allow-empty "$seed" > /dev/null
  echo "$(date -u +%FT%TZ) stage $N seeded with the earlier attempt's commits $seed" >> "$OPS/autopilot.log"
fi

pid=$(ps -eo pid,args | awk '$2=="python3" && $3=="tools/watchdog.py" {print $1}')
[ -n "$pid" ] && kill $pid
out=$(band chat new --as "$OWNER/coordinator" --with "$OWNER" --with "$OWNER/watchdog" 2>&1)
ROOM=$(echo "$out" | grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -1)
[ -n "$ROOM" ] || { echo "room not created: $out"; exit 1; }
band room rename "$ROOM" "VITRO $RUN_LABEL stage $N" > /dev/null
cat > "$OPS/current.env" <<ENV
STAGE=$N
ROOM=$ROOM
REPO=$REPO
WAKES=$WORK/watchdog/wakes-judged-s$N.log
SINCE_MS=$(( $(date +%s) * 1000 ))
ENV
timeout 60 bash "$here/snap.sh" > "$OPS/snap-s$N.out" 2>&1 || true   # starts the watchdog; never wait on it

if [ -d "$REPO/stage-$N" ]; then
  previous="stage-$((N-1))/ in the result repository, accepted and final"
  [ "$N" = 1 ] && previous='none'
  folder="stage-$N/. It already exists: the band's earlier attempt at this stage, with its history in the repository. Keep it and correct it: change only what this stage's checks, tests or simulator show is wrong; do not rebuild it."
  [ "$N" = 1 ] || folder="$folder Never change stage-$((N-1))/."
elif [ "$N" = 1 ]; then
  previous='none'
  folder='stage-1/. Create it.'
else
  previous="stage-$((N-1))/ in the result repository, accepted and final"
  folder="stage-$N/. Start it as a copy of stage-$((N-1))/ (without any .git directory) and widen the copy to this specification. Never change stage-$((N-1))/."
fi
dispatch="$OPS/dispatch-s$N.txt"
cat > "$dispatch" <<TXT
@$OWNER/coordinator

You are the coordinator. Build stage $N with the band in this room. Your mandate and
PROTOCOL.md tell you how the band works; this message is the task.

Result repository: $REPO   (every seat commits here under its own Git identity)
Specification for this stage: $KIT/challenges/exposure/spec/stage-$N.md
Previous stage: $previous
Stage folder: $folder
  The folder is a complete, buildable service with its own Dockerfile, RUN.md and source.
Checks that come with the task: cd $KIT && .venv/bin/python -m harness run --track exposure --repo $REPO --stage $N --out $CHECKS/s$N-RUNNAME   (RUNNAME is new for every run, because the harness refuses an existing --out folder; the stage's final run adds --mode isolated, which is how it is graded) (evidence, never requirements)
Seal command (gate runs it on every ACCEPTED, P8): none

Open no specification other than the one named here.
Run independent work in parallel. Run one heavy check at a time on this machine.
Nobody outside the band will answer questions: resolve them with RULINGs, and record
anything you cannot resolve as BLOCKED in the stage outcome.

Finish with the FINAL REPORT for this stage.
TXT
echo "room $ROOM named 'VITRO $RUN_LABEL stage $N'"
if [ "$POST" = --post ]; then
  cid=$(band room participants "$ROOM" 2>&1 | grep -i "coordinator" | grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' | head -1)
  [ -n "$cid" ] || { echo "coordinator id not found:"; band room participants "$ROOM"; exit 1; }
  band room send "$ROOM" "$(cat "$dispatch")" --mention "$cid"
  echo "dispatch posted $(date -u +%T)"
else
  cat "$dispatch"
fi
