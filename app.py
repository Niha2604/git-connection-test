"""WinterRoute API: one AWS Lambda function behind API Gateway.

GET /api/health
GET /api/segments
GET /api/check?segment=<id>&date=YYYY-MM-DD&vehicle=4x2|4x4

The API is read-only. Notices can only be changed in data/notices.json.
"""
import json
import logging
import re
from datetime import date
from pathlib import Path

from matching import VEHICLES, check
from repository import DatabaseUnavailable, load

DB_PATH = Path(__file__).resolve().parent / "notices.db"
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
log = logging.getLogger(__name__)

NOTICE_FIELDS = (
    "id", "kind", "title", "summary", "excerpt", "applies_to", "source_name",
    "source_type", "source_url", "published_on", "observed_on", "valid_from",
    "valid_until", "listed_until", "time_note", "uncertainty", "last_checked_at",
    "supersedes_id", "effect", "condition", "state",
)


class BadRequest(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def _response(status, body, **headers):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            **headers,
        },
        "body": json.dumps(body, ensure_ascii=False),
    }


def _error(status, code, message, **headers):
    return _response(status, {"error": {"code": code, "message": message}}, **headers)


def _dataset(notices):
    return {
        "notice_count": len(notices),
        "entered_by_hand": True,
        "live": False,
    }


def _health():
    _, notices = load(DB_PATH)
    return {"status": "ok", "dataset": _dataset(notices)}


def _segments():
    segments, notices = load(DB_PATH)
    return {"segments": segments, "vehicles": list(VEHICLES), "dataset": _dataset(notices)}


def _check(params):
    for name in ("segment", "date", "vehicle"):
        if not params.get(name):
            raise BadRequest("missing_parameter", f"'{name}' is required.")
    if params["vehicle"] not in VEHICLES:
        raise BadRequest("invalid_vehicle", "'vehicle' must be 4x2 or 4x4.")
    try:
        if not DATE_PATTERN.fullmatch(params["date"]):
            raise ValueError
        travel_date = date.fromisoformat(params["date"])
    except ValueError:
        raise BadRequest("invalid_date", "'date' must be a real date, as YYYY-MM-DD.") from None

    segments, notices = load(DB_PATH)
    names = {s["id"]: s["name"] for s in segments}
    if params["segment"] not in names:
        raise BadRequest("unknown_segment", "'segment' is not a known road segment.")

    result = check(notices, params["segment"], travel_date, params["vehicle"])
    result["segment_name"] = names[params["segment"]]
    result["notices"] = [{f: n.get(f) for f in NOTICE_FIELDS} for n in result["notices"]]
    result["dataset"] = _dataset(notices)
    return result


ROUTES = {
    "/api/health": lambda params: _health(),
    "/api/segments": lambda params: _segments(),
    "/api/check": _check,
}


def lambda_handler(event, context):
    route = ROUTES.get((event.get("path") or "").rstrip("/"))
    if route is None:
        return _error(404, "not_found", "No such address.")
    if event.get("httpMethod") != "GET":
        return _error(405, "method_not_allowed", "Only GET is supported.", Allow="GET")
    try:
        return _response(200, route(event.get("queryStringParameters") or {}))
    except BadRequest as exc:
        return _error(400, exc.code, exc.message)
    except DatabaseUnavailable:
        log.exception("database unavailable")
        return _error(503, "database_unavailable", "The notice database is not available.")
    except Exception:
        # Details go to the log only, never to the browser.
        log.exception("unexpected error")
        return _error(500, "internal_error", "Something went wrong.")
