# Exposure — stage 2

Build and run:

```sh
docker build -t exposure-stage2 stage-2
docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage2
```

The service serves the API and the self-contained dashboard on port 8080. No
manual setup and no outbound network at run time are required.

Run it without Docker (Node 22+):

```sh
node stage-2/server.js        # PORT and DATA_DIR may be set via environment
```

State is persisted to `$DATA_DIR/state.json` (default `/data` inside the
container, `./data` outside) with an fsync before every response is sent, so
state, including replayable `Idempotency-Key` responses, survives an abrupt
restart.

Health: `GET /health` returns 200 once the service is ready.
Dashboard: `GET /dashboard` returns the operations dashboard.
