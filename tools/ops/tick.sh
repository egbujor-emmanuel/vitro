#!/usr/bin/env bash
# Called from the keepalive GitHub workflow every ten minutes. The SSH connection itself keeps the
# codespace from its idle shutdown; this also restarts the autopilot after a machine restart and
# prints one state line (DONE ... once the last stage is closed).
# A machine restart cuts off every seat's turn and nothing in the room wakes them again, so when
# the autopilot has to be restarted the watchdog identity also posts one fixed restart RESUME to
# the coordinator (logged in the stage's wake log, like every other wake).
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
state=$(cat "$OPS/autopilot.state" 2>/dev/null)
case "$state" in DONE*|FAILED*) echo "$state"; exit 0 ;; esac
if ! ps -eo args | awk '$1=="bash" && $2 ~ /autopilot\.sh$/ {f=1} END {exit !f}'; then
  setsid nohup bash -lc "bash $here/autopilot.sh" > /dev/null 2>&1 < /dev/null &
  echo "restarted autopilot"
  if [ -n "$ROOM" ]; then
    setsid nohup bash -lc "bash $here/restart_resume.sh" > /dev/null 2>&1 < /dev/null &
    echo "restart RESUME queued for the coordinator"
  fi
fi
# The guards run detached, one at a time, so a slow pass is never cut off by this tick's own
# time limit and never delays the status page. Their wakes go to the stage's wake log.
setsid nohup bash -c 'flock -n 8 || exit 0; timeout 300 bash "$1/stuckguard.sh"' _ "$here" \
  8> "$OPS/stuckguard.lock" 9>&- >> "$OPS/stuckguard.out" 2>&1 < /dev/null &
echo "${state:-starting} | last seat activity $(timeout 60 bash "$here/snap.sh" 2>/dev/null | sed -n 's/^LASTACT //p')"
