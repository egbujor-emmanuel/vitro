# Exposure — stage 1

Build and run:

```sh
docker build -t exposure-stage1 stage-1
docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage1
```

The service then serves HTTP on port 8080 (any port works: pass `-e PORT=<port>`
and map it). No manual setup, no outbound network at run time.

Run it without Docker (Node 22+):

```sh
node stage-1/server.js        # PORT and DATA_DIR may be set via environment
```

State is persisted to `$DATA_DIR/state.json` (default `/data` inside the
container, `./data` outside) with an fsync before every response is sent, so
state — including replayable `Idempotency-Key` responses — survives an abrupt
restart of the container.

Health: `GET /health` returns 200 once the service is ready.
