"""The watchdog identity's runtime: speaks just enough ACP for the Band daemon to keep its
worker running, and never calls a model.

The watchdog (tools/watchdog.py, PROTOCOL P11) posts fixed RESUME messages as
egbujore73/watchdog. Band needs that identity's worker to be running before it can post.
It was first given `/bin/false`, which worked until the machine restarted: the daemon then
tried to restore the identity's room session, `/bin/false` failed the handshake, and every
send was refused with "peer watchdog has no running worker". This stub answers the handshake
and ends any prompt at once with no output, so the identity can post and still does no work.
"""

from __future__ import annotations

import json
import sys
import uuid

PROTOCOL_VERSION = 1


def reply(message_id: object, result: object) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message_id, "result": result}) + "\n")
    sys.stdout.flush()


def result_for(method: str, params: dict) -> object:
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
            "agentCapabilities": {"loadSession": True},
            "authMethods": [],
        }
    if method == "session/new":
        return {"sessionId": f"watchdog-{uuid.uuid4()}"}
    if method == "session/prompt":
        return {"stopReason": "end_turn"}
    return None


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in message or "method" not in message:
            continue  # notifications and responses need no answer
        reply(message["id"], result_for(message["method"], message.get("params") or {}))


if __name__ == "__main__":
    main()
