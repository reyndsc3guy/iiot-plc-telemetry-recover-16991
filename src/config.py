"""Gateway configuration resolved once at process start.

Every tunable that changes recovery behavior lives here so the HTTP
service, the replay path and the container definition all read the
same values. Database and cache endpoints come from the environment:
when PGHOST is present the pipeline talks to real Postgres through
pg8000, and when REDIS_HOST is present it talks to real Redis through
the redis client. Absent endpoints mean the in-process stores carry
the run, which is the mode offline unit tests exercise. The summary
form never includes credential material, so it is safe to log."""

import os
from dataclasses import dataclass

from errors import ConfigError


def _env_float(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return float(default)
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError("%s must be a number, got %r" % (name, raw)) from exc


def _env_int(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return int(default)
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError("%s must be an integer, got %r" % (name, raw)) from exc


@dataclass
class GatewayConfig:
    """Resolved settings for one gateway process."""

    watermark_seconds: float = 5.0
    alarm_threshold: float = 90.0
    cache_ttl_seconds: int = 300
    shard_count: int = 8
    retry_attempts: int = 3
    retry_base_delay: float = 0.05
    db_host: str = ""
    db_port: int = 5432
    db_user: str = "telemetry"
    db_password: str = "telemetry"
    db_name: str = "telemetry"
    db_timeout: float = 5.0
    redis_host: str = ""
    redis_port: int = 6379
    redis_timeout: float = 3.0
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    require_live_infra: bool = False

    @classmethod
    def from_env(cls, env=None):
        """Build a config from an environment mapping, validating ranges."""
        source = os.environ if env is None else env
        config = cls(
            watermark_seconds=_env_float(source, "WATERMARK_SECONDS", 5.0),
            alarm_threshold=_env_float(source, "ALARM_THRESHOLD", 90.0),
            cache_ttl_seconds=_env_int(source, "CACHE_TTL_SECONDS", 300),
            shard_count=_env_int(source, "SHARD_COUNT", 8),
            retry_attempts=_env_int(source, "RETRY_ATTEMPTS", 3),
            db_host=source.get("PGHOST", "") or "",
            db_port=_env_int(source, "PGPORT", 5432),
            db_user=source.get("PGUSER", "telemetry") or "telemetry",
            db_password=source.get("PGPASSWORD", "telemetry") or "telemetry",
            db_name=source.get("PGDATABASE", "telemetry") or "telemetry",
            redis_host=source.get("REDIS_HOST", "") or "",
            redis_port=_env_int(source, "REDIS_PORT", 6379),
            api_host=source.get("API_HOST", "0.0.0.0") or "0.0.0.0",
            api_port=_env_int(source, "API_PORT", 8080),
            require_live_infra=source.get("REQUIRE_LIVE_INFRA") == "1",
        )
        config.validate()
        return config

    def validate(self):
        """Reject settings that would break conservation or liveness."""
        if self.watermark_seconds < 0:
            raise ConfigError("watermark_seconds must be >= 0")
        if self.cache_ttl_seconds <= 0:
            raise ConfigError("cache_ttl_seconds must be > 0")
        if self.shard_count <= 0:
            raise ConfigError("shard_count must be > 0")
        if self.retry_attempts <= 0:
            raise ConfigError("retry_attempts must be > 0")
        if not 0 < self.api_port < 65536:
            raise ConfigError("api_port outside the TCP port range")
        if self.require_live_infra and not self.db_host:
            raise ConfigError("REQUIRE_LIVE_INFRA=1 needs PGHOST configured")
        if self.require_live_infra and not self.redis_host:
            raise ConfigError("REQUIRE_LIVE_INFRA=1 needs REDIS_HOST configured")
        return self

    @property
    def db_enabled(self):
        """True when a real Postgres endpoint is configured."""
        return bool(self.db_host)

    @property
    def cache_enabled(self):
        """True when a real Redis endpoint is configured."""
        return bool(self.redis_host)

    def summary(self):
        """Log safe snapshot with hosts and knobs but no credentials."""
        return {
            "watermark_seconds": self.watermark_seconds,
            "alarm_threshold": self.alarm_threshold,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "shard_count": self.shard_count,
            "retry_attempts": self.retry_attempts,
            "db_enabled": self.db_enabled,
            "db_host": self.db_host or None,
            "db_name": self.db_name,
            "cache_enabled": self.cache_enabled,
            "redis_host": self.redis_host or None,
            "api_host": self.api_host,
            "api_port": self.api_port,
            "require_live_infra": self.require_live_infra,
        }
