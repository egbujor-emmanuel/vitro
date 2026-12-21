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
# Interrupt the seat's turn in this room; the bare form only reaches its parked default session.
room_interrupt() { timeout 60 band runtime interrupt --as "$OWNER/$1" --host-session "default-$ROOM" > /dev/null 2>&1 \
  || timeout 60 band runtime interrupt --as "$OWNER/$1" > /dev/null 2>&1; }
to_epoch() { local t=${1%%Z*}; date -u -d "${t%.*}Z" +%s 2>/dev/null; }
inroom=""; busy=""
for s in $SEATS; do
  log=$(timeout 30 band logs --as "$OWNER/$s" 2>/dev/null)
  grep -q " in $ROOM" <<< "$log" && inroom="$inroom $s"
  lastown=$(echo "$log" | grep -E "(local thought preview|activity tool_call|activity turn_|room message .* in $ROOM)" | tail -1)
  ownat=$(to_epoch "${lastown%% *}"); [ -n "$ownat" ] && [ $(( now - ownat )) -lt "${PROGRESS_SECONDS:-600}" ] && busy="$busy $s"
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
    # Frozen runtime: still nothing of its own FROZEN_SECONDS after that message, so the RESUME
    # did not reach a live turn (2026-12-17: builder-2's runtime ignored restarts for 2 h). Stop the
    # seat's OpenCode runtime for this room (the daemon starts a fresh one) and post the RESUME again.
    if [ -n "$ti" ] && [ "$ti" -gt "$to" ] && [ $(( now - ti )) -ge "${FROZEN_SECONDS:-900}" ] && ! grep -qxF "frozen $s ${inb%% *}" "$DONE"; then
      echo "frozen $s ${inb%% *}" >> "$DONE"
      pid=$(timeout 60 band sessions --as "$OWNER/$s" 2>/dev/null | grep "^default-$ROOM " | grep -oE " pid=[0-9]+" | cut -d= -f2)
      case "$(tr '\0' ' ' < /proc/${pid:-0}/cmdline 2>/dev/null)" in *opencode*) kill "$pid" 2>/dev/null; sleep 3; kill -9 "$pid" 2>/dev/null ;; esac
      text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
      out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
      echo "$(date -u +%FT%TZ) frozen-guard $s: no turn $(( (now - ti) / 60 )) min after a message, runtime ${pid:-none} stopped; $out" >> "$WAKES"
      echo "frozen-guard: $s runtime ${pid:-none} stopped"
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
  room_interrupt "$s"
  text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
  out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
  echo "$(date -u +%FT%TZ) stuck-guard $s: tool call open $((age / 60)) min, interrupted; $out" >> "$WAKES"
  echo "stuck-guard: $s interrupted after $((age / 60)) min in one tool call"
done
# Loop guard: a seat whose last LOOP_REPEATS thoughts in this room are word-for-word the same is
# going round in circles (on 2026-12-16 the coordinator repeated one thought 5 times over 18 min).
# Interrupt it and post the fixed RESUME, at most once per run of repeats.
LOOP_REPEATS=${LOOP_REPEATS:-3}
allmsgs=$(timeout 60 band room messages "$ROOM" 2>/dev/null | grep "^20")
for s in $SEATS; do
  th=$(echo "$allmsgs" | grep -F "[thought] $s (Agent): " | sort | tail -"$LOOP_REPEATS")
  [ "$(echo "$th" | grep -c .)" -ge "$LOOP_REPEATS" ] || continue
  [ "$(echo "$th" | sed 's/^[^ ]* //' | sort -u | wc -l)" -eq 1 ] || continue
  first=$(to_epoch "$(echo "$th" | head -1 | cut -d' ' -f1)"); newest=$(to_epoch "$(echo "$th" | tail -1 | cut -d' ' -f1)")
  [ -n "$first" ] && [ -n "$newest" ] || continue
  [ $(( now - newest )) -le 900 ] || continue
  lastloop=$(grep "^loop $s " "$DONE" | tail -1 | cut -d' ' -f3); lastloop=${lastloop:-0}
  [ "$first" -gt "$lastloop" ] || continue
  echo "loop $s $now" >> "$DONE"
  room_interrupt "$s"
  text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
  out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
  echo "$(date -u +%FT%TZ) loop-guard $s: same thought $LOOP_REPEATS times in a row, interrupted; $out" >> "$WAKES"
  echo "loop-guard: $s interrupted after repeating one thought $LOOP_REPEATS times"
done
# Wedge guard: a seat whose last WEDGE_CALLS tool calls in this room are one argument-less tool within
# 5 min is spinning on its inbox (on 2026-12-16 the coordinator did this for 45 min after the
# gate's ACCEPTED, and interrupts did not stop it). Stop its runtime for this room, start a fresh
# conversation for that session (the room keeps its history), and post the fixed RESUME.
WEDGE_CALLS=${WEDGE_CALLS:-10}
for s in $inroom; do
  calls=$(echo "$allmsgs" | grep -F "[tool_call] $s (Agent): " | sort | tail -"$WEDGE_CALLS")
  [ "$(echo "$calls" | grep -c .)" -ge "$WEDGE_CALLS" ] || continue
  # the same tool, called with no arguments, every time (no_reply, ProgressRead, ...)
  [ "$(echo "$calls" | grep -c '{"args":{},"name":')" -eq "$WEDGE_CALLS" ] || continue
  [ "$(echo "$calls" | grep -oE '"name":"[^"]+"' | sort -u | wc -l)" -eq 1 ] || continue
  first=$(to_epoch "$(echo "$calls" | head -1 | cut -d' ' -f1)"); newest=$(to_epoch "$(echo "$calls" | tail -1 | cut -d' ' -f1)")
  [ -n "$first" ] && [ -n "$newest" ] && [ $(( newest - first )) -le 300 ] && [ $(( now - newest )) -le 300 ] || continue
  lastw=$(grep "^wedge $s " "$DONE" | tail -1 | cut -d' ' -f3); lastw=${lastw:-0}
  [ "$first" -gt "$lastw" ] || continue
  echo "wedge $s $now" >> "$DONE"
  line=$(timeout 60 band sessions --as "$OWNER/$s" 2>/dev/null | grep "^default-$ROOM ")
  pid=$(echo "$line" | grep -oE " pid=[0-9]+" | cut -d= -f2); rs=$(echo "$line" | grep -oE "runtime_session=[0-9a-f-]+" | cut -d= -f2)
  # only ever an OpenCode runtime: a pid restored from another machine's state may now be anything
  case "$(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null)" in *opencode*) ;; *) pid="" ;; esac
  [ -n "$pid" ] && { kill "$pid" 2>/dev/null; sleep 3; kill -9 "$pid" 2>/dev/null; }
  [ -n "$rs" ] && timeout 240 band runtime new-conversation --as "$OWNER/$s" --runtime-session "$rs" --confirm-new-conversation > /dev/null 2>&1
  text="@$OWNER/$s RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
  out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
  echo "$(date -u +%FT%TZ) wedge-guard $s: $WEDGE_CALLS identical argument-less tool calls in a row, runtime $pid stopped, fresh conversation; $out" >> "$WAKES"
  echo "wedge-guard: $s reset"
done
# Progress guard: no stage-moving post (suite, candidate, ruling, verdict, report) for
# PROGRESS_SECONDS while the stage is open, so wake the coordinator, whose mandate is to rule on
# disputes (PROTOCOL P1), then every seat in the room if the stall continues. At most once per PROGRESS_SECONDS; fixed RESUME text only.
PROGRESS_SECONDS=${PROGRESS_SECONDS:-600}
texts=$(timeout 60 band room messages "$ROOM" --type text 2>/dev/null | grep "^20")
moves=$(echo "$texts" \
  | grep -E "\(Agent\): (@\[\[[^]]*\]\] )*(ROSTER|LEDGER|TASK|SUITE SEALED|SUITE AMENDED|CANDIDATE|RULING|RESULTS|ACCEPTED|REJECTED|STAGE CLOSED|FINAL REPORT|GATE INCOMPLETE)" | sort | tail -1)
# Before the first such post the clock runs from the stage's dispatch (the human's post), so a
# coordinator that stalls before it posts anything is still woken.
[ -n "$moves" ] || moves=$(echo "$texts" | grep -E "\(User\): " | sort | tail -1)
if [ -n "$moves" ]; then
  tm=$(to_epoch "${moves%% *}")
  lastwake=$(grep "^progress " "$DONE" | tail -1 | cut -d' ' -f2); lastwake=${lastwake:-0}
  if [ -n "$tm" ] && [ $(( now - tm )) -ge "$PROGRESS_SECONDS" ] && [ $(( now - lastwake )) -ge "$PROGRESS_SECONDS" ] \
     && [ -n "$(for t in ${inroom:-coordinator}; do case " $busy " in *" $t "*) ;; *) echo x;; esac; done)" ]; then
    # Wake every seat working in this room: the seat that owes the next move is often one that
    # missed a request (on 2026-12-16 builder-2 and the verifier each sat on gate requests that
    # mentioned them). An idle seat declines in seconds; the coordinator is always included.
    # Seats that acted in the last PROGRESS_SECONDS are working: leave them be, since every wake
    # is one more call into a shared, congested model queue.
    targets=""; for t in ${inroom:-coordinator}; do case " $busy " in *" $t "*) ;; *) targets="$targets $t";; esac; done
    targets=$(echo $targets)
    echo "progress $now" >> "$DONE"
    mentions=""; for t in $targets; do mentions="$mentions@$OWNER/$t "; done
    text="${mentions}RESUME (automatic, from the factory watchdog): your previous turn was cut off. Continue from the room's current state."
    out=$(timeout 60 band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ' | cut -c1-120)
    echo "$(date -u +%FT%TZ) progress-guard $targets: no stage-moving post for $(( (now - tm) / 60 )) min, woken; $out" >> "$WAKES"
    echo "progress-guard: $targets woken after $(( (now - tm) / 60 )) min without a stage-moving post"
  fi
fi
exit 0
