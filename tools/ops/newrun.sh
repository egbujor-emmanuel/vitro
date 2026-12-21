#!/usr/bin/env bash
# Start a fresh judged run of every stage. The previous run's result repository, check
# outputs, wake logs and stage files move to /home/vscode/archive-<previous tag>, outside
# the seats' workspace, so the new run cannot read the old run's code. Nothing is deleted:
# the archive is part of the saved factory state.
# Usage (on the factory machine): bash tools/ops/newrun.sh <tag>      e.g. r2
# Does nothing when <tag> is already the live run, so a restarted shift cannot repeat it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
TAG=${1:?usage: newrun.sh <tag>}
RUN_TAG=r1
[ -f "$OPS/run.env" ] && . "$OPS/run.env"
if [ "$RUN_TAG" = "$TAG" ]; then echo "run $TAG is already live"; exit 0; fi
ARCH=/home/vscode/archive-$RUN_TAG
mkdir -p "$ARCH/ops" "$ARCH/watchdog"
pkill -f tools/ops/autopilot.sh || true
pkill -f tools/watchdog.py || true
for d in judged checks; do
  if [ -e "$WORK/$d" ]; then mv "$WORK/$d" "$ARCH/$d"; fi
done
for f in current.env autopilot.state autopilot.log stuckguard.done stuckguard.out; do
  if [ -e "$OPS/$f" ]; then mv "$OPS/$f" "$ARCH/ops/"; fi
done
for f in "$OPS"/dispatch-s*.txt "$OPS"/seats-s*.log "$OPS"/snap-s*.out "$WORK"/watchdog/wakes-*.log; do
  if [ -e "$f" ]; then mv "$f" "$ARCH/$(basename "$(dirname "$f")")/"; fi
done
printf 'RUN_TAG=%s\nRUN_LABEL=%s\n' "$TAG" "$(echo "$TAG" | tr '[:lower:]' '[:upper:]')" > "$OPS/run.env"
echo "$(date -u +%FT%TZ) new run $TAG; previous run archived in $ARCH" >> "$OPS/autopilot.log"
bash "$here/stage.sh" 1 --post
echo "running, stage 1" > "$OPS/autopilot.state"
setsid nohup bash -lc "bash $here/autopilot.sh" > /dev/null 2>&1 < /dev/null &
echo "run $TAG started: stage 1 dispatched, autopilot running"
