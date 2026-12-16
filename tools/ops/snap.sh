#!/usr/bin/env bash
# One snapshot of the live stage, one fact per line, so a watcher can diff them.
# Also keeps the Band daemon and the watchdog alive across a machine restart.
# Logs live on /workspaces, which survives a codespace restart; /tmp does not.
. "$(dirname "$0")/current.sh"
echo ALIVE
mkdir -p "$OPS"
# One keeper at a time: two snapshots started together after a restart once launched two
# watchdogs, and every wake was then sent twice.
# Children must not inherit fd 9: the daemon once kept the lock for a whole shift, so every later
# keeper gave up as "busy" and the watchdog was never started (2026-12-16). keeper-v2 leaves that
# stale lock behind.
exec 9> "$OPS/keeper-v2.lock"
flock -w 30 9 || { echo "KEEPER busy"; exit 0; }
[ -L /tmp/jamd.log ] || ln -sf "$OPS/jamd.log" /tmp/jamd.log
if ! band daemon status 2>/dev/null | grep -q "^daemon running"; then
  # login shell so Codespaces secrets (model keys) reach the seats
  echo "=== daemon start $(date -u +%FT%TZ) ===" >> "$OPS/jamd.log"
  setsid nohup bash -lc 'band daemon run' >> "$OPS/jamd.log" 2>&1 < /dev/null 9>&- &
  echo "KEEPER restarted band daemon $(date -u +%T)"
fi
if [ -n "$ROOM" ] && ! ps -eo args | awk '$1=="python3" && $2=="tools/watchdog.py" {f=1} END {exit !f}'; then
  (cd /workspaces/vitro && setsid nohup bash -lc "python3 tools/watchdog.py $ROOM $OWNER $WAKES $SEATS" \
     >> "$OPS/watchdog.out" 2>&1 < /dev/null 9>&- &)
  echo "KEEPER restarted watchdog $(date -u +%T)"
fi
git -C "$REPO" log --format='COMMIT %h %an: %s' 2>/dev/null
for s in $SEATS; do
  band permissions list --as "$OWNER/$s" 2>/dev/null | grep "\[pending\]" | sed "s/^/PENDING $s /" | cut -c1-160
done
ls -d "$REPO"/stage-* 2>/dev/null | sed 's/^/STAGEDIR /'
python3 "$(dirname "$0")/limits.py" 2>/dev/null
sed "s/^/WAKE /" "$WAKES" 2>/dev/null
last=$(for s in coordinator builder verifier gate customer; do band logs --as "$OWNER/$s" 2>/dev/null | grep "${ROOM:-none}" | tail -1 | cut -c1-19; done | sort | tail -1)
[ -n "$last" ] && echo "LASTACT $last"
exit 0
