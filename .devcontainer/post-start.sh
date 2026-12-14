#!/usr/bin/env bash
# Runs on every machine start. Starts the BAND daemon if it is not running, from a
# login shell so the Codespaces secrets (model API keys) reach every seat it spawns.
# Before sign-in (`band init --device`) the daemon has nothing to serve; that is fine.
if ! band daemon status 2>/dev/null | grep -q "^daemon running"; then
  setsid nohup bash -lc 'band daemon run' > /tmp/jamd.log 2>&1 < /dev/null &
fi
