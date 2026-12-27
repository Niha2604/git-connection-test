"""Tests for validation and the database build.

All notices come from tests/fixtures/fake_notices.json and are FAKE.
"""
import contextlib
import copy
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import build_db  # noqa: E402
from matching import EFFECTS, KINDS, VEHICLES, check  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "fake_notices.json"
NOW = datetime(2030, 2, 1, tzinfo=timezone.utc)


class Base(unittest.TestCase):
    def setUp(self):
        self.data = build_db.load_json(FIXTURE)
        self.new, self.old, self.report, self.page = self.data["notices"]

    def assertProblem(self, text):
        errors = build_db.validate(self.data, NOW)
        self.assertTrue(any(text in e for e in errors), f"{text!r} not in {errors}")

    def temp_dir(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)


class ValidData(Base):
    def test_fixture_is_valid(self):
        self.assertEqual(build_db.validate(self.data, NOW), [])

    def test_real_data_file_is_valid(self):
        data = build_db.load_json(ROOT / "data" / "notices.json")
        self.assertFalse(data["is_test_data"])
        self.assertEqual(build_db.validate(data), [])

    def test_empty_notice_list_is_valid(self):
        self.data["notices"] = []
        self.assertEqual(build_db.validate(self.data, NOW), [])

    def test_allowed_values_agree_with_matching_rules(self):
        self.assertEqual(set(build_db.KINDS), set(KINDS))
        self.assertEqual(set(build_db.EFFECTS), set(EFFECTS))
        self.assertEqual(set(build_db.VEHICLES), set(VEHICLES))


class RequiredFields(Base):
    def test_each_required_field(self):
        for name in build_db.REQUIRED_TEXT:
            for bad in (None, "  ", 5):
                with self.subTest(field=name, value=bad):
                    self.data = build_db.load_json(FIXTURE)
                    self.data["notices"][2][name] = bad
                    self.assertProblem(f"{name} is required")

    def test_misspelled_field(self):
        self.new["valid_untill"] = "2030-01-11"
        self.assertProblem("unknown field 'valid_untill'")

    def test_duplicate_notice_id(self):
        self.old["id"] = self.new["id"]
        self.assertProblem("duplicate notice id")

    def test_wrong_kind(self):
        self.new["kind"] = "rumour"
        self.assertProblem("kind must be one of")

    def test_garbled_text_is_rejected(self):
        for bad in ("\u00e0\u00a4\u2022\u00e0\u00a5\u20ac\u00e0\u00a4\u00b2", "4\u00c3\u20144",
                    "caf\u00c3\u00a9", "Koksar \u00e2\u20ac\u201c Darcha", "bad \ufffd character"):
            with self.subTest(text=bad):
                self.data = build_db.load_json(FIXTURE)
                self.data["notices"][0]["excerpt"] = bad
                self.assertProblem("looks garbled")

    def test_hindi_and_symbols_are_accepted(self):
        self.new["excerpt"] = "\u0915\u0947\u0935\u0932 4\u00d74 \u2013 \u201cFAKE\u201d"
        self.assertEqual(build_db.validate(self.data, NOW), [])

    def test_long_excerpt(self):
        self.new["excerpt"] = "x" * 201
        self.assertProblem("excerpt is longer")

    def test_record_that_is_not_an_object(self):
        self.data["notices"].append("text")
        self.assertProblem("must be an object")


class Dates(Base):
    def test_invalid_dates(self):
        for bad in ("2030-02-30", "9 Jan 2030", "20300109", "2030-1-9", 20300109, ""):
            with self.subTest(value=bad):
                self.new["valid_until"] = bad
                self.assertProblem("is not a real YYYY-MM-DD date")

    def test_invalid_last_checked_at(self):
        for bad in ("2030-01-20", "2030-01-20T09:00:00", "yesterday", "2030-01-20T25:00:00Z"):
            with self.subTest(value=bad):
                self.new["last_checked_at"] = bad
                self.assertProblem("last_checked_at must look like")

    def test_validity_reversed(self):
        self.new["valid_until"] = "2030-01-08"
        self.assertProblem("valid_until is before valid_from")

    def test_day_report_needs_observed_on(self):
        self.report["observed_on"] = None
        self.assertProblem("needs observed_on")

    def test_day_report_published_before_the_day_is_a_forecast(self):
        self.report["published_on"] = "2030-01-14"
        self.assertProblem("published_on is before observed_on")

    def test_standing_page_cannot_have_validity(self):
        self.page["valid_until"] = "2030-01-31"
        self.assertProblem("only an order may have")

    def test_order_cannot_have_observed_on(self):
        self.new["observed_on"] = "2030-01-09"
        self.assertProblem("only a day_report may have observed_on")

    def test_order_needs_some_date(self):
        self.old.update(published_on=None, valid_from=None)
        self.assertProblem("needs published_on or valid_from")

    def test_checked_before_published(self):
        self.new["last_checked_at"] = "2030-01-01T09:00:00+05:30"
        self.assertProblem("last_checked_at is before published_on")


class Urls(Base):
    def test_invalid_urls(self):
        for bad in (
            "http://example.invalid/a", "example.invalid/a", "https://", "https://localhost/a",
            "https://example.invalid/a b", "javascript:alert(1)", "https://[broken",
            "https://user:pw@example.invalid/a", "https://example.invalid:port/a",
        ):
            with self.subTest(url=bad):
                self.new["source_url"] = bad
                self.assertProblem("source_url")

    def test_test_data_cannot_point_at_a_real_site(self):
        self.new["source_url"] = "https://www.wikipedia.org/"
        self.assertProblem("must be a placeholder address in test data")


class RulesAndSegments(Base):
    def test_invalid_effects(self):
        for bad in ("safe", "open", "", None, ["not_allowed"]):
            with self.subTest(effect=bad):
                self.new["rules"]["4x2"] = {"effect": bad}
                self.assertProblem("4x2 effect")

    def test_conditional_needs_a_condition(self):
        del self.new["rules"]["4x4"]["condition"]
        self.assertProblem("condition is required")

    def test_condition_on_another_effect(self):
        self.new["rules"]["4x2"]["condition"] = "FAKE"
        self.assertProblem("is not 'conditional'")

    def test_each_vehicle_needs_a_rule(self):
        del self.new["rules"]["4x4"]
        self.assertProblem("rule for 4x4 is required")

    def test_unknown_vehicle(self):
        self.new["rules"]["bike"] = {"effect": "not_allowed"}
        self.assertProblem("unknown vehicle 'bike'")

    def test_bad_segment_lists(self):
        for bad, text in (
            (["test-nowhere"], "unknown road segment"),
            ([], "at least one road segment"),
            (None, "at least one road segment"),
            (["test-segment-a", "test-segment-a"], "listed twice"),
        ):
            with self.subTest(segments=bad):
                self.new["segments"] = bad
                self.assertProblem(text)

    def test_duplicate_segment(self):
        self.data["segments"].append(copy.deepcopy(self.data["segments"][0]))
        self.assertProblem("duplicate segment id")


class Supersedes(Base):
    def test_missing_target(self):
        self.new["supersedes_id"] = "test-missing"
        self.assertProblem("does not exist")

    def test_itself(self):
        self.new["supersedes_id"] = self.new["id"]
        self.assertProblem("cannot supersede itself")

    def test_loop(self):
        self.old["supersedes_id"] = self.new["id"]
        self.assertProblem("forms a loop")

    def test_no_shared_segment(self):
        self.new["segments"] = ["test-segment-b"]
        self.assertProblem("shares no road segment")

    def test_older_notice_cannot_replace_newer(self):
        self.old["published_on"] = "2030-01-10"
        self.assertProblem("was published before")


class RealDataGuards(Base):
    def setUp(self):
        super().setUp()
        self.data["is_test_data"] = False

    def test_fake_ids_are_rejected(self):
        self.assertProblem("never in real data")

    def test_placeholder_urls_are_rejected(self):
        self.assertProblem("placeholder address, not a real source")

    def test_future_check_time_is_rejected(self):
        errors = build_db.validate(self.data, datetime(2030, 1, 1, tzinfo=timezone.utc))
        self.assertTrue(any("in the future" in e for e in errors))


class Loading(Base):
    def write(self, content):
        path = self.temp_dir() / "input.json"
        path.write_bytes(content)
        return path

    def test_duplicate_json_field_is_not_silently_dropped(self):
        with self.assertRaisesRegex(build_db.DataError, "duplicate field 'a'"):
            build_db.load_json(self.write(b'{"a": 1, "a": 2}'))

    def test_broken_json_names_the_line(self):
        with self.assertRaisesRegex(build_db.DataError, "line 2"):
            build_db.load_json(self.write(b'{\n"a": }'))

    def test_file_saved_with_byte_order_mark(self):
        self.assertEqual(build_db.load_json(self.write(b'\xef\xbb\xbf{"a": 1}')), {"a": 1})


class Build(Base):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = build_db.main([str(a) for a in args])
        return code, out.getvalue() + err.getvalue()

    def open_db(self, path):
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        return db

    def test_every_record_is_stored(self):
        counts = build_db.build(self.data, self.temp_dir() / "t.db", NOW)
        self.assertEqual(
            counts, {"segments": 2, "notices": 4, "notice_segments": 5, "notice_rules": 8}
        )

    def test_one_bad_record_stops_the_build_and_all_problems_are_listed(self):
        self.new["source_url"] = "http://example.invalid"
        self.report["observed_on"] = "bad"
        path = self.temp_dir() / "t.db"
        with self.assertRaises(build_db.DataError) as caught:
            build_db.build(self.data, path, NOW)
        self.assertGreaterEqual(len(caught.exception.errors), 2)
        self.assertEqual(list(path.parent.iterdir()), [])

    def test_failed_build_keeps_old_database_and_says_it_is_out_of_date(self):
        folder = self.temp_dir()
        path, source = folder / "t.db", folder / "bad.json"
        build_db.build(self.data, path, NOW)
        before = path.read_bytes()
        self.new["kind"] = "rumour"
        source.write_text(json.dumps(self.data), encoding="utf-8")
        code, text = self.run_main("--data", source, "--out", path)
        self.assertEqual(code, 1)
        self.assertIn("out of date", text)
        self.assertEqual(path.read_bytes(), before)

    def test_rebuild_replaces_the_old_database(self):
        path = self.temp_dir() / "t.db"
        build_db.build(self.data, path, NOW)
        self.data["notices"] = []
        self.assertEqual(build_db.build(self.data, path, NOW)["notices"], 0)

    def test_test_data_cannot_become_the_app_database(self):
        code, text = self.run_main("--data", FIXTURE)
        self.assertEqual(code, 1)
        self.assertIn("test data may not be built", text)

    def test_check_builds_nothing(self):
        path = self.temp_dir() / "t.db"
        code, _ = self.run_main("--data", FIXTURE, "--out", path, "--check")
        self.assertEqual(code, 0)
        self.assertFalse(path.exists())

    def test_schema_rejects_bad_rows_on_its_own(self):
        path = self.temp_dir() / "t.db"
        build_db.build(self.data, path, NOW)
        db = self.open_db(path)
        db.execute("PRAGMA foreign_keys = ON")
        for sql in (
            "UPDATE notices SET valid_until = '2030-02-30' WHERE kind = 'order'",
            "UPDATE notices SET observed_on = NULL WHERE kind = 'day_report'",
            "UPDATE notices SET valid_from = '2030-01-01' WHERE kind = 'standing_page'",
            "UPDATE notices SET source_url = 'http://example.invalid'",
            "UPDATE notice_rules SET effect = 'safe'",
            "INSERT INTO notice_segments VALUES ('test-order-new', 'test-nowhere')",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                db.execute(sql)

    def test_hindi_survives_the_database(self):
        text = "FAKE \u0915\u0947\u0935\u0932 \u092b\u094b\u0930 \u092c\u093e\u0908 4\u00d74 \u0901"
        self.new["excerpt"] = text
        path = self.temp_dir() / "t.db"
        build_db.build(self.data, path, NOW)
        db = self.open_db(path)
        stored = db.execute(
            "SELECT excerpt FROM notices WHERE id = 'test-order-new'").fetchone()[0]
        self.assertEqual(stored, text)

    def test_stored_notices_work_with_stage_1_matching(self):
        path = self.temp_dir() / "t.db"
        build_db.build(self.data, path, NOW)
        db = self.open_db(path)
        db.row_factory = sqlite3.Row
        notices = []
        for row in db.execute("SELECT * FROM notices"):
            notice = dict(row)
            notice["segments"] = [r[0] for r in db.execute(
                "SELECT segment_id FROM notice_segments WHERE notice_id = ?", (row["id"],))]
            notice["rules"] = {r["vehicle"]: dict(r) for r in db.execute(
                "SELECT * FROM notice_rules WHERE notice_id = ?", (row["id"],))}
            notices.append(notice)

        result = check(notices, "test-segment-a", date(2030, 1, 10), "4x2")
        self.assertEqual(result["result"], "restriction_found")
        self.assertEqual(result["conflicts"][0]["notice_ids"], ["test-order-new", "test-standing-page"])
        self.assertEqual(result["restriction_ids"], ["test-order-new"])
        states = {n["id"]: n["state"] for n in result["notices"]}
        self.assertEqual(states["test-order-old"], "superseded")
        self.assertEqual(states["test-standing-page"], "validity_not_stated")


if __name__ == "__main__":
    unittest.main()
