"""Tests that guard the real data, the drafts and the review step."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_db  # noqa: E402
import review_drafts  # noqa: E402

DRAFTS = ROOT / "data" / "drafts.json"
REAL = ROOT / "data" / "notices.json"
FIXTURE = ROOT / "tests" / "fixtures" / "fake_notices.json"


class FakeDataStaysOut(unittest.TestCase):
    def test_app_files_contain_no_test_data(self):
        files = [REAL, DRAFTS, *(ROOT / "public").iterdir(), *(ROOT / "src").glob("*.py")]
        for path in files:
            text = path.read_text(encoding="utf-8")
            for word in ("FAKE", "example.invalid", "test-order", "test-segment"):
                with self.subTest(file=path.name, word=word):
                    self.assertNotIn(word, text)

    def test_fake_notice_cannot_be_added_to_real_data(self):
        real = build_db.load_json(REAL)
        fake = build_db.load_json(FIXTURE)["notices"][1]
        fake["segments"] = ["atal-tunnel"]
        with self.assertRaises(build_db.DataError):
            review_drafts.approve(real, fake, datetime(2030, 2, 1, tzinfo=timezone.utc))


class Drafts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "notices.json"
        data = build_db.load_json(REAL)
        data["notices"] = []
        review_drafts.save(data, self.path)
        self.drafts = build_db.load_json(DRAFTS)["notices"]

    def review(self, *answers):
        replies, opened = iter(answers), []
        with contextlib.redirect_stdout(io.StringIO()):
            code = review_drafts.main(
                self.path, DRAFTS, ask=lambda _: next(replies), open_url=opened.append
            )
        self.assertEqual(code, 0)
        return build_db.load_json(self.path)["notices"], opened

    def test_unreviewed_drafts_are_not_valid_notices(self):
        data = build_db.load_json(self.path)
        data["notices"] = self.drafts
        errors = build_db.validate(data)
        missing = [e for e in errors if "last_checked_at is required" in e]
        self.assertEqual(len(missing), len(self.drafts))
        self.assertEqual(len(errors), len(missing), errors)

    def test_drafts_do_not_invent_rules_the_source_leaves_out(self):
        drafts = {d["id"]: d for d in self.drafts}
        report = drafts["ls-2026-12-16-daily-report"]["rules"]
        self.assertEqual(report["4x2"], {"effect": "not_stated"})
        self.assertEqual(report["4x4"], {"effect": "reported_open"})

    def test_emergency_only_access_is_kept_as_a_condition(self):
        drafts = {d["id"]: d for d in self.drafts}
        for notice_id in ("etv-2026-12-10-tunnel-closed", "au-2026-12-11-tunnel-closed"):
            with self.subTest(notice=notice_id):
                rules = drafts[notice_id]["rules"]
                self.assertEqual(rules["4x2"], {"effect": "not_allowed"})
                self.assertEqual(rules["4x4"]["effect"], "conditional")
                self.assertIn("emergenc", rules["4x4"]["condition"].lower())
                self.assertIn("not allowed", rules["4x4"]["condition"])

    def test_tourist_restrictions_say_they_are_for_tourists(self):
        for draft in self.drafts:
            restricts = any(r["effect"] in ("not_allowed", "conditional")
                            for r in draft["rules"].values())
            if restricts and draft["source_type"] == "news":
                with self.subTest(notice=draft["id"]):
                    self.assertTrue(draft["applies_to"].strip())

    def test_project_text_is_not_garbled(self):
        for path in (REAL, DRAFTS):
            data = build_db.load_json(path)
            for notice in data["notices"]:
                with self.subTest(file=path.name, notice=notice["id"]):
                    self.assertEqual(build_db.validate({**data, "notices": [notice]}), []
                                     if path == REAL else build_db.validate(
                                         {**data, "notices": [{**notice, "last_checked_at":
                                                               "2026-12-21T09:00:00+05:30"}]}))

    def test_only_yes_adds_a_notice(self):
        notices, opened = self.review("yes", "skip", "y", "quit")
        self.assertEqual([n["id"] for n in notices], [self.drafts[0]["id"]])
        self.assertEqual(opened, [d["source_url"] for d in self.drafts[:4]])
        checked = datetime.fromisoformat(notices[0]["last_checked_at"])
        self.assertLess(datetime.now(timezone.utc) - checked, timedelta(minutes=1))

    def test_approved_drafts_are_not_offered_again_and_hindi_survives(self):
        self.review(*["yes"] * len(self.drafts))
        notices, opened = self.review()
        self.assertEqual(opened, [])
        self.assertEqual([n["excerpt"] for n in notices], [d["excerpt"] for d in self.drafts])


if __name__ == "__main__":
    unittest.main()
