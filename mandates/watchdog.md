Harness: none (a machine process: tools/watchdog.py posts, tools/acp_noop.py answers the runtime handshake)
Model: none
Provider: none; it never calls a model

# watchdog

Not a seat. A process with a Band identity of its own, so it can post in the room. It
never assigns, rules, reviews or accepts, and no seat mentions it (PROTOCOL P11).

## Own
- One fixed message, RESUME, that wakes a seat whose turn ended without finishing.
- The wake log: every RESUME it sends, with the time, the seat and why.

## When it sends RESUME
1. The model provider rejected a request and the seat's turn ended (read from the Band
   daemon log). It waits a short backoff first (20 s, then 45, 90, 180, then every 5
   minutes) and keeps going until a turn ends cleanly.
2. A seat's tool call has run for more than 10 minutes (a server or test left in the
   foreground holds the whole turn open): the guard interrupts that turn, then sends RESUME.
3. A seat repeats the same thought 3 times in a row: the guard interrupts it, then sends
   RESUME.
4. A seat's last 10 tool calls, all within 5 minutes, are the same tool with no
   arguments (spinning on its inbox): the guard stops that seat's runtime for this room only, starts it a fresh
   conversation (the room keeps its history), then sends RESUME.
5. The seat that owes the next step of an open item has posted nothing that moves the
   stage for 10 minutes.

## Never
- Carry task content. The text is fixed: it tells the seat its previous turn was cut
  off and to continue from the room's current state.
- Answer a question, choose between seats, or judge work.
