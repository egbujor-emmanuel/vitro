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
ex=(); for s in ${USAGE_EXCLUDE:-}; do ex+=(--exclude "$s"); done
(cd "$KIT" && git log -1 --format='kit %h %ci' && .venv/bin/python -m harness usage /workspaces --out "$OUT/usage.json" "${ex[@]}") 2>&1 | tail -40 | tee "$OUT/usage.txt"

echo "== OpenCode token use in the judged window"
python3 /workspaces/vitro/tools/export/opencode_usage.py /home/vscode/.local/share/opencode "$since" "$until" "$OUT/opencode-usage.json" 2>&1 | tee "$OUT/opencode-usage.txt"

echo "== Claude Code sessions (first and last timestamp), to keep usage.json to the judged run"
for f in /home/vscode/.claude/projects/*/*.jsonl; do
  first=$(grep -o '"timestamp":"[^"]*"' "$f" | head -1 | cut -d'"' -f4); last=$(grep -o '"timestamp":"[^"]*"' "$f" | tail -1 | cut -d'"' -f4)
  echo "$(basename "$f" .jsonl) $first $last $(basename "$(dirname "$f")")"
done | sort -k2 | tee "$OUT/claude-sessions.txt"

if [ "${EXPORT_ROOMS:-0}" = 1 ]; then
  echo "== rooms: daemon up with no seat runtime installed, every worker stopped, then a full export"
  command -v opencode claude || echo "no seat runtime installed (expected)"
  setsid nohup band daemon run > "$OUT/daemon.log" 2>&1 < /dev/null &
  for i in $(seq 1 30); do band daemon status 2>/dev/null | grep -q "^daemon running" && break; sleep 2; done
  band daemon status | head -1
  timeout 60 band stop --all 2>&1 | tail -3
  n=0
  for r in 3fbb80d8-fb6a-45bf-bf07-b39f3e6064dd cd9919e0-b4b8-415b-9e79-38638bb502c5 6ea6b3f7-04ea-4b88-94e3-00e4af360e66 52c487e3-40e1-4661-9697-07726432a395; do
    n=$((n+1)); timeout 900 python3 /workspaces/vitro/tools/export/rooms.py "$r" "$OUT/room-$n.json"
  done
  band daemon stop 2>&1 | tail -1
  grep -iE "post|sent|deliver|spawn|resolved the executable" "$OUT/daemon.log" | grep -viE "key|token|secret|credential|bearer|auth" | tail -15
  rm -f "$OUT/daemon.log"
fi
echo "== secret scan of everything exported"
grep -rlE "gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|nvapi-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-ant-|-----BEGIN [A-Z ]*PRIVATE KEY" "$OUT" --exclude=judged.bundle \
  && { echo "SECRET-LIKE VALUE FOUND: files above are removed"; grep -rlE "gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|nvapi-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-ant-|-----BEGIN [A-Z ]*PRIVATE KEY" "$OUT" --exclude=judged.bundle | xargs rm -f; } || echo "no secret shapes"
ls -la "$OUT"
