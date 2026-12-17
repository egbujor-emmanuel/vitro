#!/usr/bin/env bash
# Stand up the factory's seats in Band from mandates/.
#
#   tools/seats.sh <workspace-root> [seat ...]
#
# Creates one Band-owned seat per mandate (or per seat named). Each seat's workspace is
# <workspace-root>, the folder that holds both the task's specifications and the result
# repository, so a seat can read the task without asking anyone for access.
# Each seat's owner instructions are its mandate, a line `---`, then PROTOCOL.md,
# verbatim. Harness, model and effort come from the mandate's header lines, so the
# mandate is the single source of truth. A seat that already exists gets its
# instructions refreshed and is otherwise left alone.
#
# Needs: a running Band daemon (`band daemon run`), a signed-in account
# (`band init --device`), and the harness each mandate names installed and signed in.
set -euo pipefail

factory="$(cd "$(dirname "$0")/.." && pwd)"
repo="${1:?usage: tools/seats.sh <workspace-root> [seat ...]}"
shift
repo="$(cd "$repo" && pwd)"
owner="$(band whoami | sed -nE 's/.*@([A-Za-z0-9_.-]+) <.*/\1/p')"
[ -n "$owner" ] || { echo "not signed in to Band" >&2; exit 1; }

if [ "$#" -gt 0 ]; then
  seats=("$@")
else
  seats=()
  for f in "$factory"/mandates/*.md; do seats+=("$(basename "$f" .md)"); done
fi

header() { sed -nE "s/^$2: *(.+)$/\1/p" "$1" | head -1; }

# A daemon that has just started can answer "The request took too long"; try again.
retry() {
  local i
  for i in 1 2 3 4 5; do "$@" && return 0; echo "retry $i: $1 ${2:-}" >&2; sleep 10; done
  return 1
}

transport_for() {
  case "$1" in
    "Claude Code") echo claude-code-cli ;;
    OpenCode) echo opencode ;;
    *) echo "unsupported harness: $1" >&2; return 1 ;;
  esac
}

instructions_dir="$(mktemp -d)"
trap 'rm -rf "$instructions_dir"' EXIT

for seat in "${seats[@]}"; do
  mandate="$factory/mandates/$seat.md"
  [ -f "$mandate" ] || { echo "no mandate for $seat" >&2; exit 1; }
  harness="$(header "$mandate" Harness)"
  # A machine seat (the watchdog) is a process, not a Band agent: nothing to stand up.
  case "$harness" in none*) echo "$seat: machine seat, skipped"; continue ;; esac
  model="$(header "$mandate" Model)"
  effort="$(header "$mandate" Effort)"
  transport="$(transport_for "$harness")"

  text="$instructions_dir/$seat.md"
  { cat "$mandate"; printf '\n---\n\n'; cat "$factory/PROTOCOL.md"; } > "$text"

  runtime=(--transport "$transport" --runtime-model "$model" --runtime-effort "$effort")
  if [ "$transport" = claude-code-cli ]; then
    runtime+=(--runtime-auth subscription --claude-context-mode local_config
              --claude-permission-mode bypassPermissions)
  fi

  if ! band list | grep -q "^$owner/$seat "; then
    retry band agent create --session "$seat" --name "$seat" --handle "$seat" \
      --description "factory seat: $seat" --cwd "$repo" "${runtime[@]}" | tail -1
  fi
  # Create and update both end here, so a changed mandate header or a new result
  # repository reaches an existing seat too. Commits carry the seat's own identity.
  retry band runtime template set --as "$owner/$seat" "${runtime[@]}" --spawn-cwd "$repo" \
    --git-author-name "$seat" --git-author-email "$seat@seats.invalid" \
    --apply-and-restart | tail -1
  # A stored copy, not a link: a linked file that later disappears leaves the seat
  # running with no instructions at all.
  # Each attempt reopens the file: a failed attempt has already read stdin.
  retry sh -c 'band agent instructions set --as "$1" --instructions-stdin < "$2"' _ "$owner/$seat" "$text" | tail -1
  echo "$seat: $harness / $model${effort:+ / $effort}"
done

band list | grep -E "^$owner/($(IFS='|'; echo "${seats[*]}")) " || true
