"""Command line entry point wiring every gateway module together.

Modes share one wiring path through TelemetryPipeline. The serve
mode starts the real HTTP service on a TCP port with Postgres and
Redis endpoints taken from the environment. The rehearsal mode runs
the deterministic synthetic stream through ingestion, storage, alarm
raising and health probing, then prints canonical JSON counters. The
replay mode reads a buffered JSON lines log and prints the recovery
contract metrics. Because all modes delegate to the same pipeline,
a repair to the core modules changes every surface at once."""

import sys

import alarm_engine
import alarm_index
import aggregates
import audit_log
import cache_store
import checkpoint_repo
import config
import crc_util
import db_store
import dead_letter
import errors
import fixture_loader
import frame_parser
import frame_types
import health
import http_service
import ingestor
import metrics
import pipeline as pipeline_module
import recovery_cli
import retry
import seed_stream
import serialization
import shard_map
import validation
import watermark

MODULES = (
    alarm_engine, alarm_index, aggregates, audit_log, cache_store,
    checkpoint_repo, config, crc_util, db_store, dead_letter, errors,
    fixture_loader, frame_parser, frame_types, health, http_service,
    ingestor, metrics, pipeline_module, recovery_cli, retry,
    seed_stream, serialization, shard_map, validation, watermark,
)

USAGE = "usage: python3 -B -m cli [serve|rehearsal|health|replay <file>]"


def build_pipeline(env=None):
    """Construct the pipeline from environment configuration."""
    gateway_config = config.GatewayConfig.from_env(env)
    return pipeline_module.TelemetryPipeline(gateway_config)


def module_inventory():
    """Names of every gateway module wired into this entry point."""
    return sorted(module.__name__ for module in MODULES)


def run_rehearsal(pipe):
    """Synthetic stream rehearsal with a module inventory attached."""
    report = pipe.run_rehearsal()
    report["modules"] = module_inventory()
    report["bounds"] = validation.bounds_summary()
    report["crc_example"] = crc_util.describe_crc("PLC-00", 0, 100, 10.0)
    return report


def main(argv=None):
    """Dispatch one CLI mode and return its process exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    mode = args[0] if args else "rehearsal"
    try:
        pipe = build_pipeline()
    except errors.ConfigError as exc:
        print(serialization.canonical_dumps(errors.error_payload(exc)),
              file=sys.stderr)
        return 2
    if mode == "serve":
        pipe.ensure_infrastructure()
        return http_service.serve(pipe, pipe.config.api_host,
                                  pipe.config.api_port)
    if mode == "rehearsal":
        print(serialization.canonical_dumps(run_rehearsal(pipe)))
        return 0
    if mode == "health":
        payload = pipe.health()
        print(serialization.canonical_dumps(payload))
        return 0 if health.is_healthy(payload) else 1
    if mode == "replay":
        if len(args) != 2:
            print(USAGE, file=sys.stderr)
            return 2
        frames = fixture_loader.load_jsonl_frames(args[1])
        print(serialization.canonical_dumps(
            fixture_loader.describe_log(frames)))
        print(serialization.canonical_dumps(pipe.replay(frames)))
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
