# Sourced by the operator scripts: which stage, room, result repository and wake log are live.
# tools/ops/stage.sh writes /workspaces/band-work/ops/current.env when it opens a stage.
OWNER=egbujore73
WORK=/workspaces/band-work
OPS=$WORK/ops
[ -f "$OPS/current.env" ] && . "$OPS/current.env"
ROOM=${ROOM:-}; REPO=${REPO:-$WORK/judged}; WAKES=${WAKES:-$WORK/watchdog/wakes.log}; SINCE_MS=${SINCE_MS:-0}
SEATS="coordinator builder builder-2 verifier auditor measurer customer gate"
