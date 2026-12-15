#!/usr/bin/env bash
# After a machine restart: post one fixed RESUME to the coordinator as the watchdog identity.
# The daemon needs a minute or two after boot before the identity can post, so retry for ~10 min.
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
[ -n "$ROOM" ] || exit 0
boot=$(uptime -s 2>/dev/null)
text="@$OWNER/coordinator RESUME (automatic, from the factory watchdog): the factory machine restarted (booted $boot UTC), so every turn in progress was cut off. Continue from the room's current state."
for _ in $(seq 1 60); do
  out=$(band send "$ROOM" "$text" --as "$OWNER/watchdog" 2>&1 | tr '\n' ' ')
  case "$out" in
    *error*) sleep 10 ;;
    *) echo "$(date -u +%FT%TZ) restart-resume coordinator: $out" >> "$WAKES"; exit 0 ;;
  esac
done
echo "$(date -u +%FT%TZ) restart-resume coordinator FAILED: $out" >> "$WAKES"
exit 1
