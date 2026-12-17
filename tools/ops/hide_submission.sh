#!/usr/bin/env bash
# The factory checkout is inside the seats' workspace (/workspaces/vitro). This repository is
# also the submission, so its root holds an earlier run's stage folders, room downloads and
# reports. Remove them from this machine's checkout (never from the repository), so a new
# run cannot read an earlier run's code or transcript.
cd "$(dirname "$0")/../.." || exit 1
rm -rf stage-1 stage-2 stage-3 stage-4
rm -f room.json room-1.json room-2.json room-3.json room-4.json usage.json FACTORY.md
git update-index --assume-unchanged $(git ls-files -d) 2>/dev/null || true
echo "submission files hidden from the seats: $(ls -d stage-* room*.json 2>/dev/null | wc -l) left"
