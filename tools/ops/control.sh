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

while read -r id cmd seat arg rest; do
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
      timeout 60 band runtime interrupt --as "$OWNER/$seat" --host-session "default-$ROOM" 2>&1 | tail -3
      echo "$(date -u +%FT%TZ) control-interrupt $seat" >> "$WAKES" ;;
    compact)
      seat_ok "$seat" || continue
      timeout 300 band runtime compact --as "$OWNER/$seat" --host-session "default-$ROOM" 2>&1 | tail -3
      echo "$(date -u +%FT%TZ) control-compact $seat" >> "$WAKES" ;;
    sessions)
      timeout 60 band sessions ${seat:+--as "$OWNER/$seat"} 2>&1 | grep -v -iE "token|secret|key" | head -40
      timeout 30 band sessions -h 2>&1 | head -20 ;;
    newconv)
      # Fresh provider conversation for the seat's session in this room only (its other rooms
      # keep running). Used when a seat's turn is wedged and interrupts do not clear it.
      seat_ok "$seat" || continue
      rs=$(timeout 60 band sessions --as "$OWNER/$seat" 2>/dev/null | grep "^default-$ROOM " \
        | grep -oE "runtime_session=[0-9a-f-]+" | cut -d= -f2)
      [ -n "$rs" ] || { echo "no runtime session for $seat in this room"; continue; }
      timeout 120 band runtime new-conversation --as "$OWNER/$seat" --runtime-session "$rs" \
        --confirm-new-conversation 2>&1 | tail -3
      echo "$(date -u +%FT%TZ) control-newconv $seat ($rs)" >> "$WAKES" ;;
    killrt)
      # Stop the seat's runtime process for this room only; the daemon starts it again on the
      # next message. Used when a wedged turn ignores interrupts.
      seat_ok "$seat" || continue
      pid=$(timeout 60 band sessions --as "$OWNER/$seat" 2>/dev/null | grep "^default-$ROOM " \
        | grep -oE " pid=[0-9]+" | cut -d= -f2)
      [ -n "$pid" ] || { echo "no runtime pid for $seat in this room"; continue; }
      case "$(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null)" in
        *opencode*) ;; *) echo "pid $pid is not an OpenCode runtime; not stopped"; continue ;; esac
      kill "$pid" 2>/dev/null; sleep 3; kill -9 "$pid" 2>/dev/null
      echo "stopped pid $pid"; echo "$(date -u +%FT%TZ) control-killrt $seat (pid $pid)" >> "$WAKES" ;;
    threadmodels)
      bash "$here/thread_models.sh" 2>&1 | tail -10 ;;
    setmodel)
      seat_ok "$seat" || continue
      m=$(sed -nE 's/^Model: *(.+)$/\1/p' "$here/../../mandates/$seat.md" | head -1)
      echo "mandate model: $m"
      timeout 60 band runtime settings --as "$OWNER/$seat" --host-session "default-$ROOM" --model "$m" 2>&1 | tail -4
      timeout 60 band runtime settings --as "$OWNER/$seat" --model "$m" 2>&1 | tail -2
      echo "$(date -u +%FT%TZ) control-setmodel $seat $m" >> "$WAKES" ;;
    guardlog)
      ls -l --time-style=+%T "$OPS/stuckguard.out" "$OPS/stuckguard.lock" 2>&1 | awk '{print $6, $5, $7}'
      tail -8 "$OPS/stuckguard.out" 2>/dev/null; tail -4 "$OPS/stuckguard.done" 2>/dev/null ;;
    dlog)
      # daemon log lines with one word (e.g. reaper, pid, stopped); secret-looking lines dropped
      case "$seat" in [A-Za-z_]*) ;; *) echo "dlog needs a word"; continue ;; esac
      grep -i -- "$seat" "$OPS/jamd.log" 2>/dev/null | grep -viE "key|token|secret|credential|bearer|auth" | tail -30 | cut -c1-260 ;;
    pids)
      # process ids and names only (no arguments), lowest first: which pids the runner itself holds
      ps -eo pid,etime,comm --sort=pid | awk 'NR==1 || $3 ~ /Runner|bash|jamd|band|opencode|claude|node|python|sleep|timeout/' | head -60 ;;
    lastpost)
      # one seat's newest text post in the room, in full (wrapped), mentions stripped
      seat_ok "$seat" || continue
      timeout 60 band room messages "$ROOM" --type text 2>/dev/null | grep "^20" | grep " $seat (Agent)" | head -1 \
        | sed -E 's/@\[\[[^]]*\]\] //g' | grep -viE "token|secret|bearer" | cut -c1-4000 | fold -w 200 ;;
    tsettings)
      # one seat's saved runtime settings and policy for this room's thread (read-only)
      seat_ok "$seat" || continue
      timeout 60 band runtime settings --as "$OWNER/$seat" --host-session "default-$ROOM" 2>&1 | grep -viE "key|token|secret" | head -25
      timeout 60 band runtime policy --as "$OWNER/$seat" --host-session "default-$ROOM" 2>&1 | grep -viE "key|token|secret" | head -15
      timeout 30 band runtime settings -h 2>&1 | grep -iE "permission|mode" | head -8 ;;
    brt)
      # band runtime <sub> for one seat, e.g. "brt continuity-recovery coordinator" (read-only
      # inspection or recovery of a seat's runtime host; never posts to the room)
      seat_ok "$arg" || continue
      timeout 300 band runtime "$seat" --as "$OWNER/$arg" $rest 2>&1 | grep -v -iE "token|secret|credential" | head -40 ;;
    jamfind)
      # read-only: where Band keeps runtime-preparation state (file names only, no contents)
      d="${JAM_CONFIG_DIR:-$HOME/.jam}"; echo "dir $d"
      find "$d" -maxdepth 6 \( -iname "*prep*" -o -iname "*cleanup*" -o -iname "*${seat:-coordinator}*" \) 2>/dev/null | head -40
      ls -la "$d" 2>&1 | head -30; find "$d/cfg" "$d/locks" -maxdepth 4 2>/dev/null | head -60
      for f in $(find "$d/cfg" -maxdepth 4 -name "*.db" -o -maxdepth 4 -name "*.sqlite*" 2>/dev/null); do
        echo "db $f"; python3 - "$f" "${seat:-coordinator}" <<'PY' 2>&1 | head -40
import sqlite3,sys
c=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True)
for (t,) in c.execute("select name from sqlite_master where type='table'"):
    cols=[r[1] for r in c.execute(f"pragma table_info('{t}')")]
    n=c.execute(f"select count(*) from '{t}'").fetchone()[0]
    print(t,n,cols[:12])
PY
      done ;;
    bhelp)
      # help for any band subcommand, e.g. "bhelp room messages"
      timeout 30 band ${seat:-} ${arg:-} -h 2>&1 | head -40 ;;
    rhelp)
      timeout 30 band runtime "${seat:-interrupt}" -h 2>&1 | head -30 ;;
    update)
      git -C "$here/../.." update-index --no-assume-unchanged $(git -C "$here/../.." ls-files -v | awk '/^h /{print $2}') 2>/dev/null
      git -C "$here/../.." checkout -q -- . 2>/dev/null
      git -C "$here/../.." pull -q --ff-only origin ops 2>&1 | tail -2; git -C "$here/../.." log --oneline -1
      bash "$here/hide_submission.sh" ;;
    seats)
      (cd "$here/../.." && timeout 600 bash tools/seats.sh /workspaces 2>&1 | grep -E "^[a-z0-9-]+: ")
      bash "$here/thread_models.sh" ;;
    restart-watchdog)
      # snap.sh (run by the next tick) starts a fresh watchdog from the current checkout
      pkill -f "tools/watchdog.py" && echo "watchdog stopped; the next tick restarts it" || echo "no watchdog was running" ;;
    logs)
      # one seat's own recent log, without other seats' activity notices
      seat_ok "$seat" || continue
      timeout 60 band logs --as "$OWNER/$seat" 2>/dev/null | grep -v "remote activity changed" | grep -viE "key|token|secret|credential|bearer|auth" | tail -25 | cut -c1-220 ;;
    help)
      # the band CLI's command lists only (no secrets in help text)
      for sub in "runtime"; do
        echo "-- band $sub"; timeout 30 band $sub -h 2>&1 | sed -n '/^Commands:/,/^$/p' | cut -c1-150
      done
      [ -n "${seat:-}" ] && { echo "-- runtime status $seat"; timeout 30 band runtime -h 2>&1 | head -12 | cut -c1-200; } ;;
    qtimeout)
      # Close any question nobody answers within 120 s: an unanswered question otherwise holds a
      # seat's turn open forever (builder-2, 2026-12-16 07:56 to 09:21). Runtime setting only.
      timeout 30 band runtime question-timeout -h 2>&1 | sed -n '/^Usage/,/^$/p;/^Arguments/,/^$/p' | cut -c1-160
      for s in $SEATS; do
        echo "$s: $(timeout 30 band runtime question-timeout --as "$OWNER/$s" 120 2>&1 | tr '\n' ' ' | cut -c1-160)"
      done ;;
    repo)
      # the judged repository's state: recent commits and uncommitted files (names only)
      git -C "$REPO" log --format='%h %ad %an: %s' --date=format:%H:%M -6 2>&1 | cut -c1-150
      echo "-- uncommitted"; git -C "$REPO" status --short 2>&1 | head -15
      echo "-- stage-3 files changed in the last 4 h (time size path)"; find "$REPO/stage-3" -type f -mmin -240 -not -path "*/node_modules/*" -not -path "*/.git/*" -not -name "*.pyc" -printf "%TH:%TM %s %P\n" 2>/dev/null | sort | tail -15 ;;
    models)
      seat_ok "$seat" || continue
      timeout 60 band runtime models --as "$OWNER/$seat" 2>&1 | head -60 | cut -c1-150 ;;
    nvmodels)
      # model ids the NVIDIA free tier serves (ids only; the key never leaves the request header)
      timeout 60 curl -s https://integrate.api.nvidia.com/v1/models -H "Authorization: Bearer ${NVIDIA_API_KEY:-}" \
        | python3 -c "import json,sys; print('\n'.join(sorted(m['id'] for m in json.load(sys.stdin).get('data',[]))))" 2>&1 \
        | grep -iE "kimi|minimax|deepseek|qwen|glm|llama-4|nemotron|gpt-oss|mistral|devstral|codestral" | head -70 ;;
    window)
      # one seat's room activity (commands it ran, posts) in one ten-minute window, e.g. "21:1"
      seat_ok "$seat" || continue
      case "$arg" in [0-2][0-9]:[0-5]) ;; *) echo "window needs HH:M, e.g. 21:1"; continue ;; esac
      timeout 600 python3 "$here/window.py" "$ROOM" "$seat" "$arg" 2>&1 | head -60 | cut -c1-280 ;;
    pushjudged)
      # read-only for the run: copy the judged repository's main to the redo-judged branch, for checks run outside the band
      a="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$STATUS_TOKEN" | base64 -w0)"
      git -C "$REPO" -c http.extraheader="$a" push -q -f "https://github.com/$GITHUB_REPOSITORY" main:refs/heads/redo-judged 2>&1 | grep -viE "token|auth|key" | tail -3
      echo "redo-judged = $(git -C "$REPO" rev-parse --short main)" ;;
    pushsha)
      # read-only for the run: copy one commit of the judged repository (any branch) to redo-judged
      case "$seat" in *[!0-9a-f]*|"") echo "pushsha needs a hex commit id"; continue;; esac
      full=$(git -C "$REPO" rev-parse --verify -q "$seat^{commit}") || { echo "no commit $seat in the judged repo"; git -C "$REPO" branch -a --format='%(refname:short) %(objectname:short)' | head -20; continue; }
      a="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$STATUS_TOKEN" | base64 -w0)"
      git -C "$REPO" -c http.extraheader="$a" push -q -f "https://github.com/$GITHUB_REPOSITORY" "$full:refs/heads/redo-judged" 2>&1 | grep -viE "token|auth|key" | tail -3
      echo "redo-judged = ${full:0:7}; branches holding it:"; git -C "$REPO" branch -a --contains "$full" --format='%(refname:short)' | head -5 ;;
    redo)
      # redo the judged run from stage <seat> on commit <arg>, then optional seeds (tools/ops/redo.sh)
      # shellcheck disable=SC2086
      timeout 900 bash "$here/redo.sh" "$seat" "$arg" $rest 2>&1 | grep -viE "key|token|secret" | tail -20 | cut -c1-220
      . "$OPS/current.env" 2>/dev/null; echo "live room: ${ROOM:-none}" ;;
    openstage)
      # open stage <arg> of the live run, only when no stage room is live yet; prints why it fails
      if [ -n "${ROOM:-}" ]; then echo "a stage room is already live ($ROOM); not opening another"; continue; fi
      echo "-- seats log before"; tail -8 "$OPS/seats-s${seat:-1}.log" 2>/dev/null | grep -viE "key|token|secret" | cut -c1-220
      timeout 900 bash "$here/stage.sh" "${seat:-1}" --post 2>&1 | grep -viE "key|token|secret" | tail -30 | cut -c1-220
      . "$OPS/current.env" 2>/dev/null; echo "live room: ${ROOM:-none}" ;;
    runinfo)
      # which run and stage are live, read-only: run.env, current.env, the autopilot log, the archive
      for f in run.env current.env autopilot.state; do echo "-- $f"; cat "$OPS/$f" 2>/dev/null; done
      echo "-- autopilot.log"; tail -25 "$OPS/autopilot.log" 2>/dev/null | cut -c1-250
      echo "-- band-work"; ls "$WORK"; echo "-- archive"; ls /home/vscode/archive-* 2>/dev/null | head -20
      echo "-- rooms"; timeout 60 band room list 2>/dev/null | grep -i vitro | head -20 | cut -c1-160 ;;
    acts)
      # what one seat has been doing in the room: its latest tool calls and thoughts, newest first
      seat_ok "$seat" || continue
      timeout 60 band room messages "$ROOM" 2>/dev/null | grep "^20" | grep " $seat (Agent)" | grep -viE "key|token|secret|credential|bearer" | tail -14 | cut -c1-260 ;;
    fix-playwright)
      # the kit harness's browser was installed under the runner user's cache; seats use HOME=/home/vscode
      mkdir -p /home/vscode/.cache
      for src in /home/runner/.cache/ms-playwright /root/.cache/ms-playwright; do
        [ -d "$src" ] && { ln -sfn "$src" /home/vscode/.cache/ms-playwright; echo "linked $src"; break; }
      done
      ls /home/vscode/.cache/ms-playwright/ 2>&1 | head -5 ;;
    nvbench)
      timeout 900 python3 "$here/nvbench.py" moonshotai/kimi-k3.1-pro minimaxai/minimax-m3.1-flash \
        z-ai/glm-5.3-flash nvidia/nemotron-3-ultra-550b-a55b qwen/qwen4-35b-a3b nvidia/nemotron-3.5-lightning-30b-a3b 2>&1 ;;
    diag)
      # optional third field: another room id (e.g. the previous stage's room) instead of the live one
      r=$ROOM; case "${seat:-}" in [0-9a-f]*-*-*-*-*) r=$seat ;; esac
      echo "room $r"
      for s in $SEATS; do
        echo "-- $s"; timeout 30 band logs --as "$OWNER/$s" 2>/dev/null | grep "${r:-none}" | tail -3 | cut -c1-250
      done
      echo "-- latest posts"
      timeout 60 band room messages "$r" 2>/dev/null | grep "^20" | head -6 | cut -c1-220
      echo "-- errors (newest first)"
      timeout 60 band room messages "$r" --type error 2>/dev/null | grep "^20" | head -10 | cut -c1-220
      echo "-- watchdog"
      ps -eo pid,etime,args | grep "[t]ools/watchdog.py" | cut -c1-160
      ls -l /tmp/jamd.log 2>&1 | cut -c1-160
      echo "rejections logged for this room: $(grep -c "rejected a prompt.*chat_id=$r" /tmp/jamd.log 2>/dev/null)"
      tail -5 "$OPS/watchdog.out" 2>/dev/null | cut -c1-200
      for s in builder-2 verifier coordinator; do
        echo "turn ends $s: $(timeout 30 band logs --as "$OWNER/$s" 2>/dev/null | grep -c "turn_ended session default-$r")"
      done
      echo "-- pending permissions"
      for s in $SEATS; do band permissions list --as "$OWNER/$s" 2>/dev/null | grep "\[pending\]" | sed "s/^/$s /" | cut -c1-200; done ;;
    *) echo "unknown command '$cmd'" ;;
  esac
done < "$cmds"
exit 0
