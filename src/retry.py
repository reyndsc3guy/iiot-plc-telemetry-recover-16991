"""Bounded retry with exponential backoff for store operations.

A database restart during crash recovery is routine, so persistence
calls retry a small number of times with growing delays instead of
failing the batch. The bound matters as much as the retry: unbounded
retry turns a dead store into a stalled gateway and hides the outage
from health checks. Poison data never reaches this layer, so every
failure retried here is infrastructure shaped by construction."""

import time

from errors import StoreError


def backoff_delays(attempts, base_delay=0.05, factor=2.0, cap=1.0):
    """Delay before each retry, capped so recovery stays responsive."""
    delays = []
    delay = float(base_delay)
    for _ in range(max(0, attempts - 1)):
        delays.append(min(delay, cap))
        delay *= factor
    return delays


def retry_call(operation, attempts=3, base_delay=0.05, sleep=time.sleep,
               retryable=(Exception,)):
    """Run operation until it succeeds or the attempt budget ends.

    Returns the operation result. When every attempt fails, raises
    StoreError chaining the last failure so callers see one stable
    infrastructure error type regardless of the driver involved."""
    if attempts <= 0:
        raise ValueError("attempts must be > 0")
    delays = backoff_delays(attempts, base_delay)
    last_error = None
    for attempt in range(attempts):
        try:
            return operation()
        except retryable as exc:
            last_error = exc
            if attempt < len(delays):
                sleep(delays[attempt])
    raise StoreError(
        "store operation failed after %d attempts: %s" % (attempts, last_error)
    ) from last_error


class RetryPolicy:
    """Reusable retry settings bound to one store client."""

    def __init__(self, attempts=3, base_delay=0.05):
        if attempts <= 0:
            raise ValueError("attempts must be > 0")
        self.attempts = int(attempts)
        self.base_delay = float(base_delay)
        self.calls = 0
        self.failures = 0

    def run(self, operation):
        """Execute operation under this policy, counting outcomes."""
        self.calls += 1
        try:
            return retry_call(operation, self.attempts, self.base_delay)
        except StoreError:
            self.failures += 1
            raise

    def summary(self):
        """Policy settings plus observed call and failure counts."""
        return {
            "attempts": self.attempts,
            "base_delay": self.base_delay,
            "calls": self.calls,
            "failures": self.failures,
        }
