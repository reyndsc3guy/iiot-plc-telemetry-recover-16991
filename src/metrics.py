"""In-process counters and latency buckets for the gateway.

Recovery work needs numbers that survive scrutiny: how many batches
landed, how many frames were quarantined under each code, how long
replay took. This registry keeps monotonic counters plus a small
fixed bucket histogram, with no labels invented at runtime, so a
snapshot is a plain JSON mapping that tests can assert on exactly
and operators can diff between two runs."""

import threading

LATENCY_BUCKETS = (0.001, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0)


class MetricsRegistry:
    """Thread safe counters with a fixed bucket latency histogram."""

    def __init__(self):
        self._lock = threading.Lock()
        self._counters = {}
        self._latency_counts = [0] * (len(LATENCY_BUCKETS) + 1)
        self._latency_total = 0.0
        self._latency_samples = 0

    def increment(self, name, amount=1):
        """Add to one counter and return its new value."""
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + amount
            return self._counters[name]

    def record_ingest(self, result_summary, inserted=0):
        """Fold one batch summary into the lifetime counters."""
        self.increment("batches")
        self.increment("frames_accepted", result_summary.get("accepted", 0))
        self.increment("frames_dead_lettered",
                       result_summary.get("dead_lettered", 0))
        self.increment("frames_duplicates", result_summary.get("duplicates", 0))
        self.increment("frames_late", result_summary.get("late_accepted", 0))
        self.increment("frames_inserted", inserted)
        for code, count in result_summary.get("dead_letter_by_code", {}).items():
            self.increment("dead_letter_" + code.lower(), count)

    def observe_latency(self, seconds):
        """Record one operation duration in the bucket histogram."""
        value = max(0.0, float(seconds))
        with self._lock:
            for index, bound in enumerate(LATENCY_BUCKETS):
                if value <= bound:
                    self._latency_counts[index] += 1
                    break
            else:
                self._latency_counts[-1] += 1
            self._latency_total += value
            self._latency_samples += 1

    def counter(self, name):
        """Current value of one counter, zero when never incremented."""
        with self._lock:
            return self._counters.get(name, 0)

    def snapshot(self):
        """JSON ready copy of counters and latency summary."""
        with self._lock:
            average = 0.0
            if self._latency_samples:
                average = self._latency_total / self._latency_samples
            return {
                "counters": dict(sorted(self._counters.items())),
                "latency": {
                    "buckets": list(LATENCY_BUCKETS),
                    "counts": list(self._latency_counts),
                    "samples": self._latency_samples,
                    "average_s": round(average, 6),
                },
            }

    def reset(self):
        """Zero every counter and the histogram."""
        with self._lock:
            self._counters = {}
            self._latency_counts = [0] * (len(LATENCY_BUCKETS) + 1)
            self._latency_total = 0.0
            self._latency_samples = 0
