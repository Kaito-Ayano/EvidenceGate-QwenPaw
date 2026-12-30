#!/usr/bin/env python3
"""Local QwenPaw companion console for EvidenceGate.

Stdlib-only bridge between the companion HTML and the frozen QwenPaw plugin
core. It exposes only a read-only deterministic review endpoint; no model
calls, no network calls and no filesystem writes from the core.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugin"
CONSOLE_DIR = Path(__file__).resolve().parent
INDEX_PATH = CONSOLE_DIR / "index.html"

if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

import core  # noqa: E402

MAX_BODY_BYTES = 64 * 1024


def plugin_meta() -> dict[str, Any]:
    try:
        return json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"name": "EvidenceGate", "version": "0.2.0"}


def public_cases() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in core.cases():
        claim = case.get("claim") if isinstance(case.get("claim"), dict) else {}
        claim_id = str(claim.get("claim_id") or case.get("id") or "")
        rows.append(
            {
                "claim_id": claim_id,
                "title": str(claim.get("title") or "Untitled claim"),
                "category": str(claim.get("category") or ""),
                "case_type": str(case.get("case_type") or "claim"),
                "preview": claim,
            }
        )
    preferred = ["EXP-0001", "EXP-0006", "REQ-0001"]
    order = {cid: idx for idx, cid in enumerate(preferred)}
    rows.sort(key=lambda row: (order.get(row["claim_id"], 99), row["claim_id"]))
    return {"ok": True, "cases": rows, "default": rows[0]["claim_id"] if rows else ""}


def runtime_status() -> dict[str, Any]:
    meta = plugin_meta()
    return {
        "ok": True,
        "edition": "qwenpaw_companion",
        "plugin": {
            "name": meta.get("name", "EvidenceGate"),
            "version": meta.get("version", "0.2.0"),
            "track": "QwenPaw Plugin Track",
        },
        "runtime": {
            "host": "QwenPaw (external)",
            "core": "Python stdlib",
            "network": False,
            "writes": 0,
            "model_called": False,
        },
        "tools": 7,
        "cases": len(core.cases()),
    }


def review_case(payload: dict[str, Any]) -> dict[str, Any]:
    claim_id = payload.get("claim_id")
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise core.CoreError("VALIDATION_ERROR", "claim_id must be a non-empty string.")
    known = {str((case.get("claim") or {}).get("claim_id") or case.get("id") or "") for case in core.cases()}
    if claim_id not in known:
        raise core.CoreError("UNKNOWN_CLAIM", f"Unknown synthetic DemoCo case: {claim_id}")
    started = time.perf_counter()
    packet = core.build_review_packet(claim_id)
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    return {"ok": True, "mode": "qwenpaw_deterministic_preview", "elapsed_ms": elapsed_ms, "packet": packet}


class CompanionHandler(BaseHTTPRequestHandler):
    server_version = "EvidenceGateQwenPawCompanion/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        if str(args[1] if len(args) > 1 else "")[:1] in {"4", "5"}:
            super().log_message(fmt, *args)

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_html(self) -> None:
        if not INDEX_PATH.is_file():
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "NO_INDEX", "message": "Companion page not found."}})
            return
        data = INDEX_PATH.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        if path in {"/", "/index.html", "/console"}:
            self.send_html()
            return
        if path == "/api/status":
            self.send_json(HTTPStatus.OK, runtime_status())
            return
        if path == "/api/cases":
            self.send_json(HTTPStatus.OK, public_cases())
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "NOT_FOUND", "message": "Route not found."}})

    def do_POST(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        if path != "/api/review":
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "NOT_FOUND", "message": "Route not found."}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": {"code": "BAD_REQUEST", "message": "Invalid request body size."}})
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": {"code": "INVALID_JSON", "message": "Request body must be JSON."}})
            return
        if not isinstance(payload, dict):
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": {"code": "INVALID_JSON", "message": "Request body must be a JSON object."}})
            return
        try:
            self.send_json(HTTPStatus.OK, review_case(payload))
        except core.CoreError as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, exc.to_dict())
        except Exception as exc:  # noqa: BLE001
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}})


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the EvidenceGate QwenPaw companion console.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), CompanionHandler)
    server.daemon_threads = True
    print(f"EvidenceGate QwenPaw companion: http://{args.host}:{args.port}")
    print("Localhost only. Deterministic preview; synthetic DemoCo cases only.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping companion server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
