"""Zero-token checks that run before any LLM call."""
import re
import time
from collections import defaultdict, deque
from fastapi import HTTPException

INJECTION = re.compile(
    r"(ignore|forget|disregard) (all |your |the |previous |above )*(instructions|rules|prompt)|system prompt|"
    r"developer mode|jailbreak|api[_ ]?key|drop table", re.I)
# Button clicks are already exact, so they never need the LLM
BUTTON = re.compile(r"doctor #\d+|\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}\s*(am|pm)?", re.I)
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(key: str, limit: int = 20, window: int = 60):
    """Sliding window, per process."""
    now, hits = time.monotonic(), _hits[key]
    while hits and now - hits[0] > window:
        hits.popleft()
    if len(hits) >= limit:
        raise HTTPException(429, "Too many messages. Please wait a minute")
    hits.append(now)
