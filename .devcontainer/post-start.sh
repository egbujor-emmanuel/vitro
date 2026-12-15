#!/usr/bin/env bash
# Runs on every machine start. Starts the BAND daemon if it is not running, from a
# login shell so the Codespaces secrets (model API keys) reach every seat it spawns.
# Before sign-in (`band init --device`) the daemon has nothing to serve; that is fine.
# The log lives on /workspaces, which survives a machine restart; /tmp does not.
# /tmp/jamd.log links to it, which is where tools/watchdog.py reads.
LOG_DIR=/workspaces/.factory-logs
mkdir -p "$LOG_DIR"
ln -sf "$LOG_DIR/jamd.log" /tmp/jamd.log
if ! band daemon status 2>/dev/null | grep -q "^daemon running"; then
  echo "=== daemon start $(date -u +%FT%TZ) ===" >> "$LOG_DIR/jamd.log"
  setsid nohup bash -lc 'band daemon run' >> "$LOG_DIR/jamd.log" 2>&1 < /dev/null &
fi
