"""Real HTTP service over the telemetry pipeline.

The service is a ThreadingHTTPServer listening on a TCP port. It owns
no business rules: every endpoint delegates to the injected pipeline,
so ingestion accounting, checkpoint idempotency and alarm windows
behave identically over HTTP, from the command line and in tests.
Health reflects live probes of Postgres and Redis when those
endpoints are configured. Request bodies are bounded, malformed JSON
is a 400 with a stable code, and unknown routes are a JSON 404, so
clients never have to parse an HTML error page during an incident."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from errors import PipelineError, TelemetryError, error_payload
from serialization import canonical_dumps

MAX_BODY_BYTES = 8 * 1024 * 1024


def make_handler(pipeline):
    """Build a request handler class bound to one pipeline instance."""

    class TelemetryHandler(BaseHTTPRequestHandler):
        server_version = "TelemetryGateway/3.0.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pipeline.audit.record("http", {"message": format % args})

        def _send_json(self, status, payload):
            body = canonical_dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > MAX_BODY_BYTES:
                raise PipelineError("request body exceeds the size bound")
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise PipelineError("request body is not valid JSON") from exc
            if not isinstance(payload, dict):
                raise PipelineError("request body must be a JSON object")
            return payload

        def _dispatch(self, method):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = {key: values[0] for key, values in
                     parse_qs(parsed.query).items()}
            try:
                if method == "GET" and path == "/health":
                    payload = pipeline.health()
                    status = 200 if payload["status"] == "ok" else 503
                    self._send_json(status, payload)
                elif method == "GET" and path == "/metrics":
                    self._send_json(200, pipeline.snapshot_state())
                elif method == "GET" and path == "/alarms":
                    self._send_json(200, pipeline.query_alarms(
                        query["plc_id"], float(query.get("start", 0)),
                        float(query.get("end", 0))))
                elif method == "GET" and path == "/aggregate":
                    self._send_json(200, pipeline.aggregate(query["plc_id"]))
                elif method == "POST" and path == "/ingest":
                    body = self._read_json()
                    self._send_json(200, pipeline.ingest_and_store(
                        body.get("frames", [])))
                elif method == "POST" and path == "/replay":
                    body = self._read_json()
                    self._send_json(200, pipeline.replay(body.get("frames", [])))
                elif method == "POST" and path == "/alarms":
                    body = self._read_json()
                    self._send_json(200, pipeline.add_alarm(
                        body["plc_id"], body["ts"], body["code"],
                        body.get("severity", "high")))
                elif method == "POST" and path == "/alarms/breach":
                    body = self._read_json()
                    self._send_json(200, pipeline.raise_if_breach(
                        body["plc_id"], body["ts"], body["value"],
                        body.get("threshold"), body.get("code", "THRESHOLD")))
                elif method == "POST" and path == "/checkpoint":
                    body = self._read_json()
                    self._send_json(200, pipeline.commit_checkpoint(body["name"]))
                elif method == "POST" and path == "/rollback":
                    body = self._read_json()
                    self._send_json(200, pipeline.rollback_checkpoint(body["name"]))
                elif method == "POST" and path == "/validate":
                    body = self._read_json()
                    self._send_json(200, pipeline.validate_frame(body.get("frame")))
                else:
                    self._send_json(404, {"code": "NOT_FOUND",
                                          "detail": "unknown route %s %s"
                                                    % (method, path)})
            except KeyError as exc:
                self._send_json(400, {"code": "MISSING_FIELD",
                                      "detail": "missing field %s" % exc})
            except (TelemetryError, ValueError) as exc:
                self._send_json(400, error_payload(exc))
            except Exception as exc:
                self._send_json(500, error_payload(exc))

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return TelemetryHandler


def make_server(pipeline, host="127.0.0.1", port=0):
    """Create a bound server; port 0 picks a free ephemeral port."""
    server = ThreadingHTTPServer((host, port), make_handler(pipeline))
    server.daemon_threads = True
    return server


def serve(pipeline, host="0.0.0.0", port=8080):
    """Serve forever on the given TCP address until interrupted."""
    server = make_server(pipeline, host, port)
    pipeline.audit.record("serve_start", {"host": host, "port": port})
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
