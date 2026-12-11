"""Gateway reliability policy — THIS is the file you edit (Parts B and C).

The frozen gateway (vlab/gateway.py) imports this module and calls the hooks
below on every request. Every value here was chosen from a measurement in
results/ (see submission/REPORT.md).

Rules: standard library only; do not import from vlab/; keep hook signatures.
"""
from __future__ import annotations

import random
import threading
import time

# --------------------------------------------------------------------------
# Tunables. The lab reads these; justify each value in REPORT.md.
# --------------------------------------------------------------------------
CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",  # 12 decode slots, ~4x faster: capacity reserve
    "max_attempts": 3,                   # p(all 3 tries fail at 20% errors) = 0.8%
    "request_timeout_s": 10.0,           # per provider call
    "max_inflight": 10,                  # ~capacity of main-large: 6 slots / 0.37 s
    "tenant_rate_per_s": 10.0,           # < measured 13.5 req/s capacity, > the 8 req/s chaos stream
    "tenant_burst": 9,                   # ~1 s of rate; > 10 would flood max_inflight at t=0
    "breaker_failure_threshold": 5,      # consecutive 5xx before opening the model
    "breaker_reset_s": 2.0,              # re-probe a dead model every 2 s
}

# Retry budget. TTFT is measured from the gateway's receive time, so every
# second slept here is a second added to the user's TTFT. One retry may add at
# most RETRY_BUDGET_S; the rest of the 800 ms SLO is left for the provider.
RETRY_BUDGET_S = 0.45
BACKOFF_BASE_S = 0.05
BACKOFF_CAP_S = 0.40
SHED_TTFT_MS = 650.0  # shed before the 800 ms p95 SLO, not after


# --------------------------------------------------------------------------
# B1 · Retry with backoff
# --------------------------------------------------------------------------
def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Seconds to wait before retry number `attempt` (1 = first retry).

    Exponential ceiling with full jitter: sleep = U(0, min(cap, base·2^attempt)).
    When the provider sent `retry-after`, wait at least that long but never past
    RETRY_BUDGET_S: a retry that waits 1 s cannot meet an 800 ms TTFT budget.
    """
    ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2.0 ** max(0, attempt)))
    delay = rng.uniform(0.0, ceiling)
    if retry_after_s is not None:
        delay = min(max(delay, float(retry_after_s)), RETRY_BUDGET_S)
    return delay


def is_retryable(status: int) -> bool:
    """Only transient failures: 429 (capacity), 500/502/503/504 (provider health).

    Retrying 400/401/403/404 is pointless (the request or the credential is
    wrong) and burns another provider call against a shared quota.
    """
    return status in (429, 500, 502, 503, 504)


# --------------------------------------------------------------------------
# B2 · Circuit breaker (one instance per model)
# --------------------------------------------------------------------------
class CircuitBreaker:
    """closed -> open after N consecutive failures -> half-open after `reset_s`
    (exactly one probe in flight) -> closed on success / open on failure."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = max(1, int(failure_threshold))
        self.reset_s = float(reset_s)
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.probing = False
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True
            if self.state == "open":
                if now() - self.opened_at < self.reset_s:
                    return False
                self.state = "half_open"
                self.probing = True
                return True
            if self.probing:  # half-open: let one probe through, block the rest
                return False
            self.probing = True
            return True

    def record(self, success: bool) -> None:
        with self.lock:
            if success:
                self.state = "closed"
                self.failures = 0
                self.probing = False
                return
            self.failures += 1
            self.probing = False
            if self.state == "half_open" or self.failures >= self.failure_threshold:
                self.state = "open"
                self.opened_at = now()


# --------------------------------------------------------------------------
# C1 · Per-tenant token bucket
# --------------------------------------------------------------------------
class TokenBucket:
    """Requests-per-second limit for one tenant: refill `rate_per_s` tokens per
    second up to `burst`, take one per request, thread-safe."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = float(rate_per_s)
        self.burst = max(1.0, float(burst))
        self.tokens = self.burst
        self.ts = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            t = now()
            self.tokens = min(self.burst, self.tokens + (t - self.ts) * self.rate_per_s)
            self.ts = t
            if self.tokens < 1.0:
                return False
            self.tokens -= 1.0
            return True


# --------------------------------------------------------------------------
# C2 · Admission control / load shedding
# --------------------------------------------------------------------------
def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Answer 503 now instead of queueing a request that will miss the SLO.

    Two signals: concurrency above the provider's measured capacity (6 decode
    slots / ~0.37 s service time), and the p95 TTFT of the last ~50 requests
    already close to the 800 ms target (queueing is starting to hurt).
    """
    if inflight >= int(CONFIG["max_inflight"]):
        return True
    if recent_p95_ttft_ms is not None and recent_p95_ttft_ms > SHED_TTFT_MS:
        return True
    return False


def now() -> float:
    return time.monotonic()
