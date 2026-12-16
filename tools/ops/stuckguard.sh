#!/usr/bin/env bash
# Stuck-command guard, run every tick. A seat whose tool call has been running longer than
# STUCK_SECONDS (a server or test left running in the foreground) holds its whole turn open,
# and every message to it queues behind that call: on 2026-12-16 builder-2 sat 53 minutes in
# one call. The guard interrupts that seat and posts the watchdog's fixed RESUME, which carries
# no task content (PROTOCOL P11). Every action is logged to the stage's wake log.
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
[ -n "$ROOM" ] || exit 0
STUCK_SECONDS=${STUCK_SECONDS:-600}
DONE="$OPS/stuckguard.done"; touch "$DONE"
now=$(date -u +%s)
IDLE_SECONDS=${IDLE_SECONDS:-300}
to_epoch() { local t=${1%%Z*}; date -u -d "${t%.*}Z" +%s 2>/dev/null; }
for s in $SEATS; do
  log=$(timeout 30 band logs --as "$OWNER/$s" 2>/dev/null)
  # Idle guard: a message reached the seat in this room, and for IDLE_SECONDS the seat has done
  # nothing of its own (no thought, tool call, post or turn). Wake it once per such message.
  inb=$(echo "$log" | grep -E " inbound .* in $ROOM" | grep -v "from $OWNER/watchdog" | tail -1)
  own=$(echo "$log" | grep -E "(local thought preview|activity tool_call|activity turn_|room message .* in $ROOM)" | tail -1)
  if [ -n "$inb" ]; then
    ti=$(to_epoch "${inb%% *}"); to=$(to_epoch "${own%% *}"); to=${to:-0}
    if [ -n "$ti" ] && [ "$ti" -gt "$to" ] && [ $(( now - ti )) -ge "$IDLE_SECONDS" ] && ! grep -qxF "idle $s ${inb%% *}" "$DONE"; then
      echo "idle $s ${inb%% *}" >> "$DONE"
      text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
      out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
      echo "$(date -u +%FT%TZ) idle-guard $s: message unanswered $(( (now - ti) / 60 )) min, woken; $out" >> "$WAKES"
      echo "idle-guard: $s woken after $(( (now - ti) / 60 )) min with an unanswered message"
    fi
  fi
  last=$(echo "$log" | grep -E "activity tool_call_(started|ended) session default-$ROOM" | tail -1)
  case "$last" in *tool_call_started*) ;; *) continue ;; esac
  stamp=${last%% *}
  started=$(date -u -d "${stamp%.*}Z" +%s 2>/dev/null) || continue
  age=$(( now - started ))
  [ "$age" -ge "$STUCK_SECONDS" ] || continue
  grep -qxF "$s $stamp" "$DONE" && continue
  echo "$s $stamp" >> "$DONE"
  timeout 60 band runtime interrupt --as "$OWNER/$s" > /dev/null 2>&1
  text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
  out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
  echo "$(date -u +%FT%TZ) stuck-guard $s: tool call open $((age / 60)) min, interrupted; $out" >> "$WAKES"
  echo "stuck-guard: $s interrupted after $((age / 60)) min in one tool call"
done
exit 0
