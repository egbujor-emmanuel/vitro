#!/usr/bin/env bash
# After a machine restart: post one fixed RESUME, as the watchdog identity, to the coordinator and
# every other seat that works in this room (a shift handover cuts off every seat's turn, not only
# the coordinator's: on 2026-12-16 21:10 builder-2 and the verifier sat idle after one).
# The daemon needs a minute or two after boot before the identity can post, so retry for ~10 min.
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
[ -n "$ROOM" ] || exit 0
boot=$(uptime -s 2>/dev/null)
targets="coordinator"
for _ in $(seq 1 12); do band daemon status 2>/dev/null | grep -q "^daemon running" && break; sleep 10; done
for s in $SEATS; do
  [ "$s" = coordinator ] && continue
  timeout 30 band logs --as "$OWNER/$s" 2>/dev/null | grep -q " in $ROOM" && targets="$targets $s"
done
mentions=""; for t in $targets; do mentions="$mentions@$OWNER/$t "; done
text="${mentions}RESUME (automatic, from the factory watchdog): the factory machine restarted (booted $boot UTC), so every turn in progress was cut off. Continue from the room's current state."
for _ in $(seq 1 60); do
  out=$(band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ')
  case "$out" in
    *error*) sleep 10 ;;
    *) echo "$(date -u +%FT%TZ) restart-resume $targets: $out" >> "$WAKES"; exit 0 ;;
  esac
done
echo "$(date -u +%FT%TZ) restart-resume $targets FAILED: $out" >> "$WAKES"
exit 1
