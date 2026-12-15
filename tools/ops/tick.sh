#!/usr/bin/env bash
# Called from the scheduled GitHub workflow every 15 minutes. The SSH connection itself keeps the
# codespace from its idle shutdown; this also restarts the autopilot after a machine restart and
# prints one state line (DONE ... once the last stage is closed).
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
state=$(cat "$OPS/autopilot.state" 2>/dev/null)
case "$state" in DONE*|FAILED*) echo "$state"; exit 0 ;; esac
if ! ps -eo args | awk '$1=="bash" && $2 ~ /autopilot\.sh$/ {f=1} END {exit !f}'; then
  setsid nohup bash -lc "bash $here/autopilot.sh" > /dev/null 2>&1 < /dev/null &
  echo "restarted autopilot"
fi
echo "${state:-starting} | last seat activity $(timeout 60 bash "$here/snap.sh" 2>/dev/null | sed -n 's/^LASTACT //p')"
