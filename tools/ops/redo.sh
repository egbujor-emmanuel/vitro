#!/usr/bin/env bash
# Redo the judged run from stage <N>, fixing what is wrong instead of starting over: the result
# repository goes back to <base> (the commit where an earlier attempt's stage N closed, or where
# stage N-1 closed), and stage N opens in a new room with its own dispatch. When stage-N/ already
# exists at <base>, the dispatch tells the band to correct it, not rebuild it. Stages before N keep
# their rooms and commits.
# Optional seeds, one per later stage: <stage>:<from>..<to> replays the band's own commits of an
# earlier attempt (seat authorship kept) when that stage opens, so it too starts from the earlier
# work. The earlier attempt stays in the archive (/home/vscode/archive-r1), outside the seats'
# workspace.
# Usage (factory machine): bash tools/ops/redo.sh <stage> <base commit> [<stage>:<from>..<to> ...]
# Does nothing when this redo is already live, so a restarted shift cannot repeat it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
N=${1:?usage: redo.sh <stage> <base commit> [seeds]}
BASE=${2:?usage: redo.sh <stage> <base commit> [seeds]}
shift 2
case "$N" in [2-9]) ;; *) echo "stage must be a number from 2 to 9"; exit 1 ;; esac
[[ "$BASE" =~ ^[0-9a-f]{7,40}$ ]] || { echo "base must be a commit id"; exit 1; }
TAG=redo$N-${BASE:0:7}
RUN_TAG=r1
[ -f "$OPS/run.env" ] && . "$OPS/run.env"
if [ "$RUN_TAG" = "$TAG" ]; then echo "redo $TAG is already live"; exit 0; fi
ARCH=/home/vscode/archive-r1
SRC=$ARCH/judged
[ -d "$SRC/.git" ] || { echo "no archived result repository at $SRC"; exit 1; }
# A later redo's commits live in the live repository: bring them into the archive (read-only for it).
if [ -d "$WORK/judged/.git" ]; then
  live=refs/live/$(date -u +%Y%m%dT%H%M%S)
  git -C "$SRC" fetch -q "$WORK/judged" "+refs/heads/*:$live/heads/*" "+HEAD:$live/HEAD" || true
fi
git -C "$SRC" cat-file -e "$BASE^{commit}" || { echo "base $BASE not found"; exit 1; }
seeds=()
for s in "$@"; do
  [[ "$s" =~ ^([2-9]):([0-9a-f]{7,40})\.\.([0-9a-f]{7,40})$ ]] || { echo "bad seed $s"; exit 1; }
  st=${BASH_REMATCH[1]}
  from=$(git -C "$SRC" rev-parse "${BASH_REMATCH[2]}^{commit}")
  to=$(git -C "$SRC" rev-parse "${BASH_REMATCH[3]}^{commit}")
  git -C "$SRC" branch -f "seed-s$st" "$to"
  seeds+=("SEED_$st=$from..$to")
done
pkill -f tools/ops/autopilot.sh || true
pkill -f tools/watchdog.py || true
# Seats still working in the live room must stop before their repository is replaced.
if [ -n "$ROOM" ]; then
  for s in $SEATS; do timeout 60 band runtime interrupt --as "$OWNER/$s" --host-session "default-$ROOM" > /dev/null 2>&1 || true; done
  echo "$(date -u +%FT%TZ) redo: seats in room $ROOM interrupted" >> "$OPS/autopilot.log"
fi
# Anything a previous attempt left in the live paths joins the archive, never deleted.
stamp=$(date -u +%Y%m%dT%H%M%S)
mkdir -p "$ARCH/ops"
for d in judged checks; do
  if [ -e "$WORK/$d" ]; then mv "$WORK/$d" "$ARCH/$d-before-$TAG-$stamp"; fi
done
for f in current.env autopilot.state stuckguard.done stuckguard.out seed.env; do
  if [ -e "$OPS/$f" ]; then mv "$OPS/$f" "$ARCH/ops/$f-before-$TAG-$stamp"; fi
done
# A clone holding only the history up to BASE: the later attempt's commits stay in the archive.
git -C "$SRC" branch -f "redo-base" "$BASE"
git clone -q --single-branch --branch redo-base "$SRC" "$WORK/judged"
git -C "$WORK/judged" branch -q -m main
git -C "$WORK/judged" remote remove origin
mkdir -p "$WORK/checks"
{ echo "SEED_SRC=$SRC"; for s in "${seeds[@]}"; do echo "$s"; done; } > "$OPS/seed.env"
printf 'RUN_TAG=%s\nRUN_LABEL=%s\n' "$TAG" "JUDGED" > "$OPS/run.env"
echo "$(date -u +%FT%TZ) redo from stage $N on $BASE ($(git -C "$WORK/judged" log -1 --format=%s)); seeds: ${seeds[*]:-none}" >> "$OPS/autopilot.log"
bash "$here/stage.sh" "$N" --post
echo "running, stage $N" > "$OPS/autopilot.state"
setsid nohup bash -lc "bash $here/autopilot.sh" > /dev/null 2>&1 < /dev/null &
echo "redo started: stage $N dispatched on $BASE, autopilot running"
