"""Thin HTTP shell over the telemetry recovery core.

FastAPI is imported lazily inside create_app so the core modules stay
importable with the standard library alone. The shell owns no business
rules: ingestion, quarantine, checkpointing and alarm queries all live
in the core modules and are exercised directly by the verifier.
"""

from alarm_engine import AlarmEngine
from checkpoint_repo import CheckpointRepo
from ingestor import Ingestor


def create_app():
    try:
        from fastapi import FastAPI
    except ImportError as exc:
        raise RuntimeError(
            "fastapi is not installed; install requirements.txt to serve HTTP"
        ) from exc

    app = FastAPI(title="plc telemetry recovery")
    ingestor = Ingestor()
    repo = CheckpointRepo()
    alarms = AlarmEngine()

    @app.get("/health")
    def health():
        return {"status": "ok", "stored": repo.total_count()}

    @app.post("/ingest")
    def ingest(payload: dict):
        frames = payload.get("frames", [])
        result = ingestor.ingest_batch(frames)
        inserted, duplicates = repo.upsert_frames(result.accepted)
        return {
            "accepted": len(result.accepted),
            "dead_lettered": len(result.dead_letter),
            "duplicates": result.duplicates + duplicates,
            "inserted": inserted,
            "total_stored": repo.total_count(),
        }

    @app.get("/alarms/{plc_id}")
    def alarm_history(plc_id: str, start: float, end: float):
        return {"alarms": alarms.query(plc_id, start, end)}

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=8000)
