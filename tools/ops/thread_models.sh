#!/usr/bin/env bash
# Give each OpenCode seat its mandate's model on the live room's thread too: a thread's saved
# model overrides the seat's runtime template, so a template change alone does not reach a room
# the seat has already spoken in.
here="$(cd "$(dirname "$0")" && pwd)"
. "$here/current.sh"
# An unanswered question holds a seat's turn open forever by default: close it after 120 s.
for s in $SEATS; do band runtime question-timeout --as "$OWNER/$s" 120 > /dev/null 2>&1; done
[ -n "$ROOM" ] || exit 0
for f in "$here"/../../mandates/*.md; do
  seat=$(basename "$f" .md)
  h=$(sed -nE 's/^Harness: *(.+)$/\1/p' "$f" | head -1); m=$(sed -nE 's/^Model: *(.+)$/\1/p' "$f" | head -1)
  [ "$h" = OpenCode ] || continue
  band runtime settings --as "$OWNER/$seat" --host-session "default-$ROOM" --model "$m" > /dev/null 2>&1 \
    && echo "room thread model $seat = $m" || echo "room thread model $seat FAILED"
done
