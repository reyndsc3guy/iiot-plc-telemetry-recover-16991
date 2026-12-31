"""Liveness probing across the gateway infrastructure.

The health endpoint must tell the truth about the two external
systems the pipeline depends on. Postgres is probed with a real
SELECT 1 through pg8000 and Redis with a real PING through the redis
client, each on a fresh connection that is closed afterwards. A
disabled store is reported as disabled rather than healthy, so an
operator reading the payload can tell an offline rehearsal apart
from a fully wired deployment. The aggregate status is ok only when
every configured dependency answers."""

import time


def probe_stores(db_store, cache_store):
    """Probe both stores and return per dependency detail."""
    started = time.perf_counter()
    db_enabled = bool(db_store and db_store.enabled)
    cache_enabled = bool(cache_store and cache_store.enabled)
    db_ok = db_store.ping() if db_enabled else None
    cache_ok = cache_store.ping() if cache_enabled else None
    return {
        "db_enabled": db_enabled,
        "db_ok": db_ok,
        "cache_enabled": cache_enabled,
        "cache_ok": cache_ok,
        "probe_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }


def health_status(db_store, cache_store, stored=0, alarms=0):
    """Full health payload for the HTTP endpoint and CLI checks."""
    probe = probe_stores(db_store, cache_store)
    configured_ok = True
    if probe["db_enabled"] and not probe["db_ok"]:
        configured_ok = False
    if probe["cache_enabled"] and not probe["cache_ok"]:
        configured_ok = False
    return {
        "status": "ok" if configured_ok else "degraded",
        "db": probe["db_ok"],
        "cache": probe["cache_ok"],
        "db_enabled": probe["db_enabled"],
        "cache_enabled": probe["cache_enabled"],
        "stored": stored,
        "alarms": alarms,
        "probe_ms": probe["probe_ms"],
    }


def is_healthy(payload):
    """True when a health payload reports every dependency answering."""
    return payload.get("status") == "ok"
