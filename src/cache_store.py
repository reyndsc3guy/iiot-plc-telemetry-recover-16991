"""Redis backed aggregate cache through the real redis client.

When REDIS_HOST is configured this store speaks TCP to Redis with
redis.Redis: ping for health, setex for aggregate documents with a
bounded TTL, get for reads, delete for invalidation and sadd for PLC
and frame key membership sets. Clients close in finally blocks so
each operation leaves no socket behind. When no host is configured
an in-process dictionary with the same expiry semantics carries
offline runs, and the two modes are indistinguishable to callers
above this layer. Cached aggregates are a read accelerator only;
Postgres and the in-process store stay authoritative, so a flushed
cache costs latency, never correctness."""

import time
from contextlib import contextmanager

from errors import StoreError
from serialization import aggregate_payload, canonical_dumps, canonical_loads

AGGREGATE_PREFIX = "telemetry:aggregate:"
PLC_SET_KEY = "telemetry:plcs"
FRAME_SET_PREFIX = "telemetry:frames:"
ALARM_COUNT_PREFIX = "telemetry:alarm_count:"


class CacheStore:
    """Aggregate documents and membership sets with TTL discipline."""

    def __init__(self, config):
        self.config = config
        self._memory = {}
        self._memory_sets = {}
        self._clients_opened = 0

    @property
    def enabled(self):
        """True when a Redis host is configured for this process."""
        return self.config.cache_enabled

    @contextmanager
    def _session(self):
        """Yield a redis client and close it in the finally block."""
        import redis

        self._clients_opened += 1
        client = redis.Redis(
            host=self.config.redis_host,
            port=self.config.redis_port,
            decode_responses=True,
            socket_connect_timeout=self.config.redis_timeout,
            socket_timeout=self.config.redis_timeout,
        )
        try:
            yield client
        finally:
            client.close()

    def _guarded(self, label, work):
        """Run work(client) translating driver failures to StoreError."""
        try:
            with self._session() as client:
                return work(client)
        except StoreError:
            raise
        except Exception as exc:
            raise StoreError("%s failed: %s" % (label, exc)) from exc

    def ping(self):
        """True when Redis answers PING; False when disabled or down."""
        if not self.enabled:
            return False
        try:
            with self._session() as client:
                return bool(client.ping())
        except Exception:
            return False

    def cache_aggregate(self, plc_id, aggregate):
        """Store one aggregate document with TTL; return its key."""
        key = AGGREGATE_PREFIX + plc_id
        payload = canonical_dumps(aggregate_payload(plc_id, aggregate))
        ttl = self.config.cache_ttl_seconds
        if not self.enabled:
            self._memory[key] = (payload, time.time() + ttl)
            self._memory_sets.setdefault(PLC_SET_KEY, set()).add(plc_id)
            return key

        def work(client):
            client.setex(key, ttl, payload)
            client.sadd(PLC_SET_KEY, plc_id)
            return key

        return self._guarded("cache write", work)

    def get_aggregate(self, plc_id):
        """Cached aggregate document for one PLC, or None on a miss."""
        key = AGGREGATE_PREFIX + plc_id
        if not self.enabled:
            entry = self._memory.get(key)
            if entry is None:
                return None
            payload, expires_at = entry
            if expires_at <= time.time():
                del self._memory[key]
                return None
            return canonical_loads(payload)

        def work(client):
            payload = client.get(key)
            return canonical_loads(payload) if payload else None

        return self._guarded("cache read", work)

    def remember_frames(self, frames):
        """Record accepted sequence numbers in per PLC membership sets."""
        if not frames:
            return 0
        if not self.enabled:
            for frame in frames:
                key = FRAME_SET_PREFIX + frame.plc_id
                self._memory_sets.setdefault(key, set()).add(str(frame.seq_no))
            return len(frames)
        by_plc = {}
        for frame in frames:
            by_plc.setdefault(frame.plc_id, []).append(str(frame.seq_no))

        def work(client):
            for plc_id, seq_numbers in by_plc.items():
                client.sadd(FRAME_SET_PREFIX + plc_id, *seq_numbers)
            return len(frames)

        return self._guarded("cache membership write", work)

    def cache_alarm_count(self, plc_id, count):
        """Store the current alarm count for one PLC with TTL."""
        key = ALARM_COUNT_PREFIX + plc_id
        if not self.enabled:
            self._memory[key] = (str(int(count)),
                                 time.time() + self.config.cache_ttl_seconds)
            return key

        def work(client):
            client.setex(key, self.config.cache_ttl_seconds, str(int(count)))
            return key

        return self._guarded("alarm count cache", work)

    def invalidate(self, plc_id):
        """Delete the cached aggregate for one PLC; return deletions."""
        key = AGGREGATE_PREFIX + plc_id
        if not self.enabled:
            return 1 if self._memory.pop(key, None) is not None else 0
        return self._guarded("cache invalidation",
                             lambda client: int(client.delete(key)))

    def known_plcs(self):
        """PLC identifiers recorded in the membership set."""
        if not self.enabled:
            return sorted(self._memory_sets.get(PLC_SET_KEY, set()))
        return self._guarded(
            "cache membership read",
            lambda client: sorted(client.smembers(PLC_SET_KEY)))

    def ttl_of(self, plc_id):
        """Remaining TTL seconds for one aggregate key, or None."""
        key = AGGREGATE_PREFIX + plc_id
        if not self.enabled:
            entry = self._memory.get(key)
            if entry is None:
                return None
            return max(0, int(entry[1] - time.time()))

        def work(client):
            ttl = client.ttl(key)
            return int(ttl) if ttl is not None and ttl >= 0 else None

        return self._guarded("cache ttl read", work)

    def summary(self):
        """Cache status for health and metrics surfaces."""
        return {
            "enabled": self.enabled,
            "host": self.config.redis_host or None,
            "ttl_seconds": self.config.cache_ttl_seconds,
            "clients_opened": self._clients_opened,
            "memory_keys": len(self._memory),
        }
