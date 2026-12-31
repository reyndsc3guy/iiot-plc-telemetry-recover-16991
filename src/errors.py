"""Stable diagnostic errors for the PLC telemetry gateway.

Fault isolation depends on every failure carrying a machine readable
code that survives logging, dead letter storage and HTTP responses
without changing shape. A frame that cannot be trusted is quarantined
with its code; a store that cannot be reached is reported with its
own code; neither failure mode is allowed to masquerade as the other,
because recovery treats poison data and broken infrastructure very
differently. Poison data is skipped forever. Broken infrastructure is
retried. Keeping those two families apart at the type level is the
cheapest boundary invariant in the whole pipeline."""


class TelemetryError(Exception):
    """Base error carrying a stable code plus a human detail string."""

    default_code = "TELEMETRY_ERROR"

    def __init__(self, detail, code=None):
        super().__init__(detail)
        self.detail = str(detail)
        self.code = code or self.default_code

    def to_dict(self):
        """Return the wire form used by HTTP and dead letter records."""
        return {"code": self.code, "detail": self.detail}

    def __repr__(self):
        return "%s(code=%r, detail=%r)" % (
            type(self).__name__, self.code, self.detail)


class FrameError(TelemetryError):
    """A malformed telemetry frame with one diagnostic code.

    The parser raises this and never returns a partially valid frame,
    so callers can quarantine the raw payload and continue the batch
    knowing exactly which invariant the frame violated."""

    default_code = "FRAME_ERROR"

    def __init__(self, code, detail):
        super().__init__(detail, code=code)


class ConfigError(TelemetryError):
    """Invalid gateway configuration detected before any frame flows."""

    default_code = "CONFIG_ERROR"


class StoreError(TelemetryError):
    """A durable store or cache operation failed after its retries."""

    default_code = "STORE_ERROR"


class PipelineError(TelemetryError):
    """The pipeline received a request shape it cannot process."""

    default_code = "PIPELINE_ERROR"


class CheckpointError(KeyError):
    """Unknown checkpoint name.

    Subclassing KeyError keeps the long standing contract that rolling
    back an unknown checkpoint raises KeyError, while still giving
    operators a distinct type to catch in new code."""

    def __init__(self, name):
        super().__init__("unknown checkpoint: %s" % name)
        self.checkpoint_name = name
        self.code = "UNKNOWN_CHECKPOINT"
        self.detail = "unknown checkpoint: %s" % name


def error_payload(exc):
    """Normalize any exception into a code and detail mapping."""
    if isinstance(exc, TelemetryError):
        return exc.to_dict()
    if isinstance(exc, CheckpointError):
        return {"code": exc.code, "detail": exc.detail}
    return {"code": type(exc).__name__.upper(), "detail": str(exc)}


def is_poison_error(exc):
    """True when the failure belongs to the data, not the plumbing."""
    return isinstance(exc, FrameError)


def is_infrastructure_error(exc):
    """True when a retry against healthy infrastructure may succeed."""
    return isinstance(exc, StoreError)
