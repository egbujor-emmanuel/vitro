#!/usr/bin/env bash
# Stand up the factory's seats in Band from mandates/.
#
#   tools/seats.sh <result-repo> [seat ...]
#
# Creates one Band-owned seat per mandate (or per seat named), working in <result-repo>.
# Each seat's owner instructions are its mandate, a line `---`, then PROTOCOL.md,
# verbatim. Harness, model and effort come from the mandate's header lines, so the
# mandate is the single source of truth. A seat that already exists gets its
# instructions refreshed and is otherwise left alone.
#
# Needs: a running Band daemon (`band daemon run`), a signed-in account
# (`band init --device`), and the harness each mandate names installed and signed in.
set -euo pipefail

factory="$(cd "$(dirname "$0")/.." && pwd)"
repo="${1:?usage: tools/seats.sh <result-repo> [seat ...]}"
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
  model="$(header "$mandate" Model)"
  effort="$(header "$mandate" Effort)"
  transport="$(transport_for "$harness")"

  text="$instructions_dir/$seat.md"
  { cat "$mandate"; printf '\n---\n\n'; cat "$factory/PROTOCOL.md"; } > "$text"

  if band list | grep -q "^$owner/$seat "; then
    echo "$seat: exists, refreshing instructions"
  else
    args=(--session "$seat" --name "$seat" --handle "$seat"
          --description "factory seat: $seat" --cwd "$repo"
          --transport "$transport" --runtime-model "$model")
    if [ "$transport" = claude-code-cli ]; then
      args+=(--runtime-auth subscription --claude-context-mode local_config
             --claude-permission-mode bypassPermissions)
    fi
    [ -n "$effort" ] && args+=(--runtime-effort "$effort")
    band agent create "${args[@]}" | tail -1
  fi
  band agent instructions set --as "$owner/$seat" --instructions-file "$text" | tail -1
done

band list | grep -E "^$owner/($(IFS='|'; echo "${seats[*]}")) "
