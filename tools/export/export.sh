#!/usr/bin/env bash
# Read-only export of the finished judged run from the restored factory state.
# Never starts the BAND daemon: with it running, queued messages could wake seats, and they
# would post into the judged rooms after the final report.
set -u
OUT=${1:?out dir}; mkdir -p "$OUT"
WORK=/workspaces/band-work; OPS=$WORK/ops; KIT=/workspaces/starfield-buildathon-2026
JUDGED_FROM=2026-12-15T07:27:56Z; JUDGED_TO=2026-12-17T03:31:15Z
since=$(( $(date -u -d "$JUDGED_FROM" +%s) * 1000 )); until=$(( $(date -u -d "$JUDGED_TO" +%s) * 1000 + 600000 ))

echo "== judged repository"
git -C "$WORK/judged" log --all --format='%h %ad %an <%ae> %s' --date=iso-strict > "$OUT/judged-log.txt"
git -C "$WORK/judged" status --short > "$OUT/judged-status.txt"
git -C "$WORK/judged" bundle create "$OUT/judged.bundle" --all
wc -l "$OUT/judged-log.txt"; cut -d' ' -f3- "$OUT/judged-log.txt" | sed -E 's/ <.*//' | sort | uniq -c | sort -rn | head

echo "== stages, rooms and dispatches"
grep -h "named 'VITRO JUDGED" "$OPS"/autopilot.log "$OPS"/*.out 2>/dev/null | sort -u | tee "$OUT/rooms.txt"
cp "$OPS"/dispatch-s*.txt "$OUT/" 2>/dev/null; ls "$OUT"/dispatch-s*.txt
cp "$OPS/autopilot.log" "$OUT/" 2>/dev/null
mkdir -p "$OUT/wakes"; cp "$WORK"/watchdog/wakes-judged-s*.log "$OUT/wakes/" 2>/dev/null; wc -l "$OUT"/wakes/* 2>/dev/null
cp "$OPS/stuckguard.out" "$OPS/stuckguard.done" "$OPS/control.done" "$OUT/" 2>/dev/null
ls "$WORK/checks" > "$OUT/checks-dirs.txt" 2>/dev/null

echo "== usage.json (Claude Code and Codex logs, per the kit)"
(cd "$KIT" && .venv/bin/python -m harness usage /workspaces --out "$OUT/usage.json") 2>&1 | tail -40 | tee "$OUT/usage.txt"

echo "== OpenCode token use in the judged window"
python3 /workspaces/vitro/tools/export/opencode_usage.py /home/vscode/.local/share/opencode "$since" "$until" "$OUT/opencode-usage.json" 2>&1 | tee "$OUT/opencode-usage.txt"

echo "== room messages via the CLI, only if it works without the daemon"
band daemon status 2>&1 | head -2
for r in $(grep -oE "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" "$OUT/rooms.txt" | sort -u); do
  timeout 60 band room messages "$r" --json > "$OUT/room-$r.page1.json" 2> "$OUT/room-$r.err" \
    && echo "$r page1 $(wc -c < "$OUT/room-$r.page1.json") bytes" || { echo "$r: $(head -c 200 "$OUT/room-$r.err")"; break; }
done
echo "== secret scan of everything exported"
grep -rlE "gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|nvapi-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-ant-|-----BEGIN [A-Z ]*PRIVATE KEY" "$OUT" --exclude=judged.bundle \
  && { echo "SECRET-LIKE VALUE FOUND: files above are removed"; grep -rlE "gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|nvapi-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-ant-|-----BEGIN [A-Z ]*PRIVATE KEY" "$OUT" --exclude=judged.bundle | xargs rm -f; } || echo "no secret shapes"
ls -la "$OUT"
