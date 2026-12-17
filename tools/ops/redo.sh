#!/usr/bin/env bash
# Redo the judged run from stage <N>: the result repository goes back to the commit where
# stage N-1 closed, and stage N opens in a new room with its own dispatch. Stages before N
# keep their rooms and commits. The earlier attempt at stages N.. stays in the archive
# (/home/vscode/archive-<tag>), outside the seats' workspace, so the band cannot read it.
# Usage (factory machine): bash tools/ops/redo.sh <stage> <commit where stage N-1 closed>
# Does nothing when this redo is already live, so a restarted shift cannot repeat it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
N=${1:?usage: redo.sh <stage> <base commit>}
BASE=${2:?usage: redo.sh <stage> <base commit>}
TAG=redo$N
case "$N" in [2-9]) ;; *) echo "stage must be a number from 2 to 9"; exit 1 ;; esac
[[ "$BASE" =~ ^[0-9a-f]{7,40}$ ]] || { echo "base must be a commit id"; exit 1; }
RUN_TAG=r1
[ -f "$OPS/run.env" ] && . "$OPS/run.env"
if [ "$RUN_TAG" = "$TAG" ]; then echo "redo from stage $N is already live"; exit 0; fi
ARCH=/home/vscode/archive-r1
SRC=$ARCH/judged
[ -d "$SRC/.git" ] || { echo "no archived result repository at $SRC"; exit 1; }
git -C "$SRC" cat-file -e "$BASE^{commit}" || { echo "base $BASE not found"; exit 1; }
pkill -f tools/ops/autopilot.sh || true
pkill -f tools/watchdog.py || true
# Anything a previous attempt left in the live paths joins the archive, never deleted.
stamp=$(date -u +%Y%m%dT%H%M%S)
for d in judged checks; do
  if [ -e "$WORK/$d" ]; then mv "$WORK/$d" "$ARCH/$d-before-$TAG-$stamp"; fi
done
for f in current.env autopilot.state stuckguard.done stuckguard.out; do
  if [ -e "$OPS/$f" ]; then mv "$OPS/$f" "$ARCH/ops/$f-before-$TAG-$stamp"; fi
done
# A clone holding only the history up to BASE: the later attempt's commits stay in the archive.
git -C "$SRC" branch -f "stage$((N - 1))-closed" "$BASE"
git clone -q --single-branch --branch "stage$((N - 1))-closed" "$SRC" "$WORK/judged"
git -C "$WORK/judged" branch -q -m main
git -C "$WORK/judged" remote remove origin
mkdir -p "$WORK/checks"
printf 'RUN_TAG=%s\nRUN_LABEL=%s\n' "$TAG" "JUDGED" > "$OPS/run.env"
echo "$(date -u +%FT%TZ) redo from stage $N on $BASE ($(git -C "$WORK/judged" log -1 --format=%s))" >> "$OPS/autopilot.log"
bash "$here/stage.sh" "$N" --post
echo "running, stage $N" > "$OPS/autopilot.state"
setsid nohup bash -lc "bash $here/autopilot.sh" > /dev/null 2>&1 < /dev/null &
echo "redo started: stage $N dispatched on $BASE, autopilot running"
