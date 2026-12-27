"""Tests for the Lambda handler and for the page and API working together.

Databases are temporary and built from FAKE fixtures.
"""
import json
import logging
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "tests")]

import app  # noqa: E402
import build_db  # noqa: E402
import local_server  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "fake_notices.json"
NOW = datetime(2030, 2, 1, tzinfo=timezone.utc)
GOOD = {"segment": "test-segment-a", "date": "2030-01-10", "vehicle": "4x2"}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "notices.db"
        self.data = build_db.load_json(FIXTURE)
        build_db.build(self.data, self.db, NOW)
        patcher = mock.patch.object(app, "DB_PATH", self.db)
        patcher.start()
        self.addCleanup(patcher.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def call(self, path="/api/check", params=None, method="GET"):
        response = app.lambda_handler(
            {"httpMethod": method, "path": path, "queryStringParameters": params}, None
        )
        return response["statusCode"], json.loads(response["body"]), response["headers"]


class Api(Base):
    def test_health_says_data_is_not_live(self):
        status, body, _ = self.call("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(
            body["dataset"], {"notice_count": 4, "entered_by_hand": True, "live": False}
        )

    def test_segments_in_route_order(self):
        _, body, _ = self.call("/api/segments")
        self.assertEqual([s["id"] for s in body["segments"]], ["test-segment-a", "test-segment-b"])

    def test_check_returns_result_source_and_dates(self):
        status, body, headers = self.call(params=GOOD)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], "restriction_found")
        self.assertEqual(body["restriction_ids"], ["test-order-new"])
        self.assertEqual(body["conflicts"][0]["reason"], "validity_not_stated")
        notice = next(n for n in body["notices"] if n["id"] == "test-order-new")
        for name in ("source_name", "source_url", "published_on", "valid_from",
                     "valid_until", "last_checked_at", "state", "effect"):
            self.assertTrue(notice[name], name)
        self.assertIn("does not mean the road is open or safe", body["disclaimer"])
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_expired_notice_is_returned_as_expired(self):
        _, body, _ = self.call(params={**GOOD, "segment": "test-segment-b", "date": "2030-01-12"})
        self.assertEqual(body["notices"][0]["state"], "expired")
        self.assertEqual(body["result"], "uncertain")

    def test_check_returns_who_each_notice_applies_to(self):
        _, body, _ = self.call(params=GOOD)
        for notice in body["notices"]:
            self.assertTrue(notice["applies_to"])

    def test_vehicle_changes_the_answer(self):
        base = {**GOOD, "segment": "test-segment-b"}
        effects = [
            self.call(params={**base, "vehicle": v})[1]["notices"][0]["effect"]
            for v in ("4x2", "4x4")
        ]
        self.assertEqual(effects, ["not_allowed", "conditional"])

    def test_missing_parameters(self):
        for name in GOOD:
            params = {k: v for k, v in GOOD.items() if k != name}
            with self.subTest(missing=name):
                status, body, _ = self.call(params=params)
                self.assertEqual((status, body["error"]["code"]), (400, "missing_parameter"))
        self.assertEqual(self.call(params=None)[0], 400)

    def test_invalid_parameters(self):
        for change, code in (
            ({"vehicle": "bike"}, "invalid_vehicle"),
            ({"date": "2030-02-30"}, "invalid_date"),
            ({"date": "20300110"}, "invalid_date"),
            ({"date": "tomorrow"}, "invalid_date"),
            ({"segment": "nowhere"}, "unknown_segment"),
            ({"segment": "' OR 1=1 --"}, "unknown_segment"),
        ):
            with self.subTest(**change):
                status, body, _ = self.call(params={**GOOD, **change})
                self.assertEqual((status, body["error"]["code"]), (400, code))

    def test_unknown_path_and_method(self):
        self.assertEqual(self.call("/api/nothing")[0], 404)
        status, _, headers = self.call("/api/health", method="POST")
        self.assertEqual((status, headers["Allow"]), (405, "GET"))

    def test_empty_dataset(self):
        self.data["notices"] = []
        build_db.build(self.data, self.db, NOW)
        status, body, _ = self.call(params=GOOD)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], "uncertain")
        self.assertEqual(body["dataset"]["notice_count"], 0)

    def test_date_far_outside_the_data_is_uncertain(self):
        for day in ("1900-01-01", "2099-12-31"):
            with self.subTest(date=day):
                params = {**GOOD, "segment": "test-segment-b", "date": day}
                self.assertEqual(self.call(params=params)[1]["result"], "uncertain")

    def test_missing_or_damaged_database_is_an_error_not_an_empty_answer(self):
        self.db.write_bytes(b"not a database")
        self.assertEqual(self.call(params=GOOD)[0], 503)
        self.db.unlink()
        self.assertEqual(self.call(params=GOOD)[0], 503)
        self.assertFalse(self.db.exists())

    def test_unexpected_error_hides_details(self):
        with mock.patch.object(app, "check", side_effect=RuntimeError("secret path")):
            status, body, _ = self.call(params=GOOD)
        self.assertEqual(status, 500)
        self.assertNotIn("secret", json.dumps(body))


class PageAndApi(Base):
    def setUp(self):
        super().setUp()
        self.server, self.url = local_server.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        with urllib.request.urlopen(self.url + path, timeout=10) as response:
            return response.read().decode("utf-8")

    def test_page_and_its_files_load(self):
        page = self.get("/")
        for name in ("style.css", "app.js", "icon.svg"):
            self.assertIn(name, page)
            self.assertTrue(self.get("/" + name))

    def test_api_answers_over_http(self):
        body = json.loads(self.get("/api/check?segment=test-segment-a&date=2030-01-10&vehicle=4x2"))
        self.assertEqual(body["result"], "restriction_found")

    def test_error_status_reaches_the_browser(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/check?segment=test-segment-a&date=bad&vehicle=4x2")
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()

    def test_page_warns_to_check_every_segment(self):
        script = self.get("/app.js")
        self.assertIn(
            '"This result covers one segment only. '
            'Check every segment of your journey."',
            script,
        )

    def test_page_shows_who_a_notice_applies_to_and_its_condition(self):
        script = self.get("/app.js")
        self.assertIn('"For: "', script)
        self.assertIn("Condition: ${n.condition}", script)
        self.assertIn("allows it only under the conditions shown", script)

    def test_page_and_api_keep_hindi_text(self):
        text = "FAKE \u0915\u0947\u0935\u0932 4\u00d74"
        self.data["notices"][0]["excerpt"] = text
        build_db.build(self.data, self.db, NOW)
        body = json.loads(self.get("/api/check?segment=test-segment-a&date=2030-01-10&vehicle=4x2"))
        self.assertIn(text, [n["excerpt"] for n in body["notices"]])
        self.assertIn('<meta charset="utf-8">', self.get("/"))

    def test_page_handles_every_value_the_api_can_send(self):
        script = self.get("/app.js")
        from matching import EFFECTS
        for value in EFFECTS + (
            "covers_date", "validity_not_stated", "expired", "starts_later",
            "older_report", "superseded", "may_have_changed_during_day",
            "overlapping_orders", "restriction_found", "sources_conflict", "uncertain",
        ):
            self.assertIn(value, script)


if __name__ == "__main__":
    unittest.main()
