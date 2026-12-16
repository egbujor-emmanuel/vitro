#!/usr/bin/env bash
# Runs on the factory machine for the whole judged run, so nobody has to be awake:
# every two minutes it keeps the daemon and the watchdog alive (snap.sh), and when the live
# stage is closed (the gate's ACCEPTED, then the coordinator's FINAL REPORT) it opens the next
# stage with its prepared dispatch (stage.sh N --post). After stage 4 it writes DONE.
# State, one line: /workspaces/band-work/ops/autopilot.state
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
STATE="$OPS/autopilot.state"
LOG="$OPS/autopilot.log"
LAST=${LAST_STAGE:-4}
note() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; echo "$*" > "$STATE"; }
note "running, stage ${STAGE:-?}"
while true; do
  timeout 60 bash "$here/snap.sh" > /dev/null 2>&1
  . "$OPS/current.env"
  final=""; [ "${STAGE:-0}" -ge "$LAST" ] && final="--final"
  if [ -n "${ROOM:-}" ] && timeout 60 python3 "$here/closed.py" "$ROOM" $final > /dev/null 2>&1; then
    if [ "$STAGE" -ge "$LAST" ]; then
      note "DONE stage $STAGE closed"
      exit 0
    fi
    note "stage $STAGE closed; opening stage $((STAGE + 1))"
    if ! bash "$here/stage.sh" $((STAGE + 1)) --post >> "$LOG" 2>&1; then
      note "FAILED to open stage $((STAGE + 1)); see autopilot.log"
      exit 1
    fi
    . "$OPS/current.env"
    note "running, stage $STAGE"
  fi
  sleep 120
done
