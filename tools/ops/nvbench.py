"""Time each NVIDIA free-tier chat model on one fixed coding prompt (operator tool, no task content).

Prints: model, HTTP status, seconds to the full answer, completion tokens, tokens per second.
The API key is read from NVIDIA_API_KEY and only sent in the request header.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

PROMPT = ("Write a Python function merge_intervals(intervals) that merges overlapping closed "
          "intervals and returns them sorted. Include three unittest cases. Code only.")
URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def bench(model: str) -> str:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": PROMPT}],
                       "max_tokens": 600, "temperature": 0.2}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + os.environ.get("NVIDIA_API_KEY", ""),
        "Content-Type": "application/json"})
    start = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.load(resp)
            code = resp.status
    except urllib.error.HTTPError as err:
        return f"{model} HTTP {err.code} after {time.time() - start:.1f}s"
    except Exception as err:  # timeout or network
        return f"{model} {type(err).__name__} after {time.time() - start:.1f}s"
    secs = time.time() - start
    toks = (data.get("usage") or {}).get("completion_tokens", 0)
    return f"{model} HTTP {code} {secs:.1f}s {toks} tok {toks / secs if secs else 0:.0f} tok/s"


if __name__ == "__main__":
    for m in sys.argv[1:]:
        print(bench(m), flush=True)
