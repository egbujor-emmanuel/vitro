#!/usr/bin/env bash
# Operator control channel for a factory host the operator cannot log in to (an Actions runner).
# The hold loop calls this every tick with a file of lines "<id> <command> [seat]". Each id runs
# once. Only the commands below exist; none of them writes task content into the room: the one
# message it can post is the watchdog's fixed RESUME (PROTOCOL P11), logged to $WAKES.
#
#   control.sh <commands-file> <done-file>      prints what it ran, for the status page
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
cmds="${1:?commands file}"; done_ids="${2:?done file}"
touch "$done_ids"
seat_ok() { case " $SEATS " in *" $1 "*) return 0;; esac; echo "unknown seat '$1'"; return 1; }

while read -r id cmd seat _; do
  [ -n "$id" ] && [ "${id#\#}" = "$id" ] || continue
  grep -qxF "$id" "$done_ids" && continue
  echo "$id" >> "$done_ids"
  echo "== control $id: $cmd ${seat:-} ($(date -u +%T))"
  case "$cmd" in
    resume)
      seat_ok "$seat" || continue
      text="@$OWNER/$seat RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
      out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-200)
      echo "$(date -u +%FT%TZ) control-resume $seat: $out" >> "$WAKES"; echo "$out" ;;
    interrupt)
      seat_ok "$seat" || continue
      timeout 60 band runtime interrupt --as "$OWNER/$seat" 2>&1 | tail -3 ;;
    update)
      git -C "$here/../.." pull -q --ff-only origin main 2>&1 | tail -2; git -C "$here/../.." log --oneline -1 ;;
    seats)
      (cd "$here/../.." && timeout 600 bash tools/seats.sh /workspaces 2>&1 | grep -E "^[a-z0-9-]+: ")
      bash "$here/thread_models.sh" ;;
    restart-watchdog)
      # snap.sh (run by the next tick) starts a fresh watchdog from the current checkout
      pkill -f "tools/watchdog.py" && echo "watchdog stopped; the next tick restarts it" || echo "no watchdog was running" ;;
    diag)
      for s in $SEATS; do
        echo "-- $s"; timeout 30 band logs --as "$OWNER/$s" 2>/dev/null | grep "${ROOM:-none}" | tail -3 | cut -c1-250
      done
      echo "-- errors (newest first)"
      timeout 60 band room messages "$ROOM" --type error 2>/dev/null | grep "^20" | head -10 | cut -c1-220
      echo "-- pending permissions"
      for s in $SEATS; do band permissions list --as "$OWNER/$s" 2>/dev/null | grep "\[pending\]" | sed "s/^/$s /" | cut -c1-200; done ;;
    *) echo "unknown command '$cmd'" ;;
  esac
done < "$cmds"
exit 0
