"""Loading operator supplied frame logs and rehearsal config.

Buffered logs arrive as JSON lines, one raw frame per line, written
by the edge gateway before a crash. The loader is strict about shape
but tolerant about blank lines, and it reports the offending line
number when a record cannot be parsed, because a recovery operator
staring at a corrupt buffer needs a location, not a stack trace.
Nothing here interprets frame contents; validation stays with the
parser so loading and judging remain separate steps."""

import json
import os

from errors import PipelineError


def load_jsonl_frames(path):
    """Read raw frame mappings from a JSON lines file."""
    frames = []
    with open(path, "r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                record = json.loads(text)
            except ValueError as exc:
                raise PipelineError(
                    "invalid JSON on line %d of %s" % (number, path)) from exc
            if not isinstance(record, dict):
                raise PipelineError(
                    "line %d of %s is not a frame object" % (number, path))
            frames.append(record)
    return frames


def load_json_document(path):
    """Read one JSON document, used for rehearsal configuration."""
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict):
        raise PipelineError("document in %s is not an object" % path)
    return document


def find_fixture(name, candidates=None):
    """First existing path for a named fixture among candidate roots."""
    roots = candidates or (
        os.path.join(os.getcwd(), "fixtures"),
        "/app/fixtures",
        "fixtures",
    )
    for root in roots:
        path = os.path.join(root, name)
        if os.path.isfile(path):
            return path
    return None


def describe_log(frames):
    """Shape summary of a loaded log before it enters the pipeline."""
    plc_ids = sorted({frame.get("plc_id") for frame in frames
                      if isinstance(frame, dict) and frame.get("plc_id")})
    return {"frames": len(frames), "plc_ids": plc_ids}
