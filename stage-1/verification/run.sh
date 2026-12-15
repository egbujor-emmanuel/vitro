#!/usr/bin/env bash
set -euo pipefail
ROOT=$(git rev-parse --show-toplevel)
STAGE="$ROOT/stage-1"
SCRATCH="$ROOT/.scratch/verifier"
NAME="exposure-s1-verifier-$$"
mkdir -p "$SCRATCH/data"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cd "$STAGE"
docker build -t exposure-s1-verify .
docker run -d --name "$NAME" --network none --cpus 2 --memory 3g \
  -e PORT=8080 -p 127.0.0.1::8080 \
  -v "$SCRATCH/data:/data" exposure-s1-verify >/dev/null
PORT=$(docker port "$NAME" 8080/tcp | python3 -c 'import sys; print(sys.stdin.read().strip().rsplit(":", 1)[1])')
export EXPOSURE_BASE_URL="http://127.0.0.1:$PORT"
export EXPOSURE_CONTAINER="$NAME"
export PYTHONDONTWRITEBYTECODE=1
python3 - "$EXPOSURE_BASE_URL" <<'PY'
import sys, time, urllib.request
url = sys.argv[1] + "/health"
deadline = time.monotonic() + 60
while True:
    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            if response.status == 200:
                break
    except Exception:
        pass
    if time.monotonic() >= deadline:
        raise SystemExit("service was not healthy within 60 seconds")
    time.sleep(0.1)
PY
python3 -m unittest discover -s verification -p 'test_*.py' -v
