#!/usr/bin/env bash
# Provisions the factory machine. Each step logs to $LOG and reports failure
# instead of stopping, so one broken download doesn't hide the others.
set -uo pipefail

LOG=/tmp/post-create.log
WORKSPACES=/workspaces
KIT_REPO=https://github.com/band-ai/starfield-buildathon-2026
KIT_DIR="$WORKSPACES/starfield-buildathon-2026"
CLAUDE_CODE_VERSION=2.1.247
OPENCODE_VERSION=1.19.5
BAND_DEB_BASE=https://downloads.band.ai/desktop/latest/linux

step() { echo "== $*" | tee -a "$LOG"; }
fail() { echo "FAILED: $*" | tee -a "$LOG"; }

step "Claude Code $CLAUDE_CODE_VERSION"
npm install -g "@anthropic-ai/claude-code@$CLAUDE_CODE_VERSION" >>"$LOG" 2>&1 \
  || fail "claude-code install"

step "OpenCode $OPENCODE_VERSION"
npm install -g "opencode-ai@$OPENCODE_VERSION" >>"$LOG" 2>&1 \
  || fail "opencode install"
mkdir -p "$HOME/.config/opencode" \
  && cp "$(dirname "$0")/opencode.jsonc" "$HOME/.config/opencode/opencode.jsonc" \
  || fail "opencode config"

step "BAND CLI, daemon and desktop app"
(
  cd /tmp \
    && curl -fsSLO "$BAND_DEB_BASE/band-amd64.deb" \
    && curl -fsSLO "$BAND_DEB_BASE/jam-amd64.deb" \
    && sudo apt-get update -qq \
    && sudo apt-get install -y -qq ./band-amd64.deb ./jam-amd64.deb
) >>"$LOG" 2>&1 || fail "band install"

step "Challenge kit and harness venv"
if [ ! -d "$KIT_DIR" ]; then
  git clone --depth 1 "$KIT_REPO" "$KIT_DIR" >>"$LOG" 2>&1 || fail "kit clone"
fi
if [ -d "$KIT_DIR" ]; then
  (
    cd "$KIT_DIR" \
      && python3.12 -m venv .venv \
      && .venv/bin/python -m pip install -q -r harness/requirements.txt \
      && sudo "$KIT_DIR/.venv/bin/python" -m playwright install-deps chromium \
      && .venv/bin/python -m playwright install chromium
  ) >>"$LOG" 2>&1 || fail "harness venv"
fi

step "Versions"
{
  claude --version
  opencode --version
  band --version
  docker --version
  python3.12 --version
} 2>&1 | tee -a "$LOG"

step "Done. Full log: $LOG"
