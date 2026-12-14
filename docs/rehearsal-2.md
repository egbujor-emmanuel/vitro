# Rehearsal 2: stage 1, mixed-model band

Room `3bdb4c9a-49ff-495c-b832-bd64343f1355`, result repository `/workspaces/band-work/r2-result`.
Seats: gate on Claude Code (Sonnet 5.5, high); the other seven on OpenCode 1.19.5 with OpenCode Zen free models
(coordinator and builder on DeepSeek V4.1 Flash Free, builder-2 and customer on MiMo V2.6 Flash Free,
verifier, auditor and measurer on Big Pickle).

## Timeline (UTC, 14 Dec 2026)

| Time | Event |
|---|---|
| 17:31:55 | Dispatch arrives (the only human input). |
| 17:32 to 17:44 | 11 commits from three seats: gate harness and oracle, builder CLI with RULINGs R1/R3/R7/R14/R18, verifier's spec-derived suite sealed before the product, gate runner for that suite. |
| 17:41 | Verifier asks to write `/tmp/suite_sealed.txt`, outside the result repository, despite P7.2. The request waits for a human. |
| 17:44 | Last commit (`4352c01`). Coordinator and builder turns go silent. |
| ~18:00 | Human intervention 1: the waiting request is declined (`deny_once`). |
| 18:10 | Probe from the same machine: every OpenCode free model answers `Free usage limit reached`. |

## Finding: the free allowance is shared and small

All seven OpenCode seats run on one machine with no OpenCode account, so they draw on one free allowance.
The band spent it in about 13 minutes of parallel work. After that, every free model (DeepSeek V4.1 Flash Free,
MiMo V2.6 Flash Free, Big Pickle, Nemotron 3.5 Super VL Free) refused with:

```
Free usage limit reached. Free models work in OpenCode (https://opencode.ai); subscribe to OpenCode Go to keep going
```

OpenCode does not publish the size of the free allowance or its reset time. Its pinned issue
(anomalyco/opencode#59387) says v1 (`1.19.5` is named) "no longer supports free models"; BAND's OpenCode transport
is documented against v1 (`npm install -g opencode-ai`, `opencode serve`).

Consequence: OpenCode's free tier cannot carry a seven-seat band through a stage, let alone four. Rehearsal 2 is
stopped by the model supply, not by the band.

## Free sources checked (14 Dec 2026)

| Source | Free terms | Fit for a coding seat |
|---|---|---|
| OpenCode Zen free models | unpublished; spent in ~13 min by 7 seats | no |
| Mistral (Studio free mode) | no API use: requests fail with HTTP 402 | no |
| Groq free | e.g. gpt-oss-120b: 10 RPM, 100 RPD, 8K TPM | no (one agent request is larger than 8K tokens) |
| Cerebras | $5 trial credits, needs a payment method, expire in 30 days | no |
| OpenRouter `:free` | 20 RPM, 50 requests per day without a top-up | no |
| NVIDIA build.nvidia.com | free account, 40 RPM, open-weight DeepSeek, Kimi, Qwen, GLM; forum posts cite 1,000 credits | possible, size to be measured |
| Google AI Studio (Gemini) free tier | per-project limits shown in AI Studio, daily reset at midnight Pacific | possible, not open-weight |
| OpenCode Go | $10 per month, open coding models, monthly limits | paid |

## Other notes

- OpenCode deny rule for writes outside the workspace: v1 takes `"permission": {"external_directory": "deny"}`
  (the v2 `"permissions"` array is rejected by 1.19.5). It is installed on the machine but not yet proven,
  because the probe could not reach a model.
- A second OpenCode run on the same machine hangs at `init` while the seats' servers run; a separate
  `XDG_DATA_HOME` gets past it.
