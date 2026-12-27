"""Tests for the matching rules.

Every notice below is FAKE test data, dated 2030 and named TEST, so that it can
never be mistaken for a real road notice.
"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from matching import check  # noqa: E402

SEG = "test-segment"
DAY = date(2030, 1, 10)


def notice(id, kind="order", x2="not_allowed", x4="reported_open", **extra):
    base = {
        "id": id,
        "kind": kind,
        "title": f"TEST {id}",
        "segments": [SEG],
        "rules": {
            "4x2": {"effect": x2},
            "4x4": {"effect": x4},
        },
    }
    if kind == "order":
        base.update(valid_from="2030-01-09", valid_until="2030-01-11")
    if kind == "day_report":
        base.update(observed_on="2030-01-10")
    base.update(extra)
    return base


def run(*notices, day=DAY, vehicle="4x2", segment=SEG):
    return check(list(notices), segment, day, vehicle)


def state(result, id):
    return next(n["state"] for n in result["notices"] if n["id"] == id)


class VehicleAndSegment(unittest.TestCase):
    def test_4x2_is_restricted(self):
        r = run(notice("A"))
        self.assertEqual(r["result"], "restriction_found")
        self.assertEqual(r["restriction_ids"], ["A"])

    def test_same_notice_does_not_restrict_4x4(self):
        r = run(notice("A"), vehicle="4x4")
        self.assertEqual(r["result"], "no_restriction_recorded")

    def test_condition_is_returned(self):
        n = notice("A")
        n["rules"]["4x4"] = {"effect": "conditional", "condition": "TEST booking"}
        r = run(n, vehicle="4x4")
        self.assertEqual(r["result"], "restriction_found")
        self.assertEqual(r["notices"][0]["condition"], "TEST booking")

    def test_emergency_only_4x4_access_is_a_restriction(self):
        n = notice("A", x4="conditional")
        n["rules"]["4x4"]["condition"] = "TEST emergencies only, with chains fitted"
        r = run(n, vehicle="4x4")
        self.assertEqual(r["result"], "restriction_found")
        self.assertEqual(r["restriction_ids"], ["A"])
        self.assertIn("emergencies only", r["notices"][0]["condition"])

    def test_other_segment_is_ignored(self):
        r = run(notice("A"), segment="another")
        self.assertEqual(r["notices"], [])

    def test_vehicle_not_mentioned_is_uncertain(self):
        n = notice("A")
        del n["rules"]["4x4"]
        self.assertEqual(run(n, vehicle="4x4")["result"], "uncertain")

    def test_unknown_vehicle_is_rejected(self):
        with self.assertRaises(ValueError):
            run(notice("A"), vehicle="bike")

    def test_unknown_effect_is_rejected(self):
        with self.assertRaises(ValueError):
            run(notice("A", x2="safe"))


class Dates(unittest.TestCase):
    def test_first_and_last_day_are_included(self):
        for d in (9, 11):
            with self.subTest(day=d):
                r = run(notice("A"), day=date(2030, 1, d))
                self.assertEqual(state(r, "A"), "covers_date")

    def test_day_after_end_is_expired_but_still_shown(self):
        r = run(notice("A"), day=date(2030, 1, 12))
        self.assertEqual(state(r, "A"), "expired")
        self.assertEqual(r["result"], "uncertain")

    def test_day_before_start(self):
        r = run(notice("A"), day=date(2030, 1, 8))
        self.assertEqual(state(r, "A"), "starts_later")

    def test_listing_date_does_not_extend_validity(self):
        n = notice("A", listed_until="2030-01-31")
        r = run(n, day=date(2030, 1, 12))
        self.assertEqual(state(r, "A"), "expired")

    def test_missing_end_date_is_uncertain(self):
        r = run(notice("A", valid_until=None))
        self.assertEqual(state(r, "A"), "validity_not_stated")
        self.assertEqual(r["result"], "uncertain")
        self.assertEqual(r["restriction_ids"], ["A"])

    def test_undated_order_does_not_apply_before_publication(self):
        n = notice("A", valid_from=None, valid_until=None, published_on="2030-01-11")
        self.assertEqual(state(run(n), "A"), "starts_later")


class DayReports(unittest.TestCase):
    def test_report_covers_only_its_own_day(self):
        r = run(notice("A", kind="day_report"))
        self.assertEqual(r["result"], "restriction_found")

    def test_restriction_reported_yesterday_is_uncertain_today(self):
        r = run(notice("A", kind="day_report", observed_on="2030-01-09"))
        self.assertEqual(state(r, "A"), "older_report")
        self.assertEqual(r["result"], "uncertain")
        self.assertEqual(r["last_known_restriction_ids"], ["A"])

    def test_report_for_the_date_replaces_older_reports(self):
        r = run(
            notice("OLD", kind="day_report", observed_on="2030-01-09"),
            notice("TODAY", kind="day_report", x2="reported_open"),
        )
        self.assertEqual(r["last_known_restriction_ids"], [])
        self.assertEqual(r["result"], "no_restriction_recorded")

    def test_only_latest_older_report_counts(self):
        r = run(
            notice("OLD", kind="day_report", observed_on="2030-01-07"),
            notice("NEW", kind="day_report", observed_on="2030-01-09",
                   x2="reported_open"),
        )
        self.assertEqual(r["last_known_restriction_ids"], [])
        self.assertEqual(r["result"], "uncertain")

    # Regression tests: a newer report that does not mention the vehicle must
    # not remove an earlier restriction.
    def test_newer_silent_report_does_not_hide_older_restriction(self):
        for effect in ("not_allowed", "conditional"):
            with self.subTest(effect=effect):
                r = run(
                    notice("CLOSED", kind="day_report", observed_on="2030-01-08",
                           x2=effect),
                    notice("SILENT", kind="day_report", observed_on="2030-01-09",
                           x2="not_stated"),
                )
                self.assertEqual(r["last_known_restriction_ids"], ["CLOSED"])
                self.assertEqual(r["result"], "uncertain")

    def test_newer_report_without_a_rule_does_not_hide_older_restriction(self):
        silent = notice("SILENT", kind="day_report", observed_on="2030-01-09")
        del silent["rules"]["4x2"]
        r = run(notice("CLOSED", kind="day_report", observed_on="2030-01-08"), silent)
        self.assertEqual(r["last_known_restriction_ids"], ["CLOSED"])

    def test_silent_report_for_the_date_does_not_hide_older_restriction(self):
        r = run(
            notice("CLOSED", kind="day_report", observed_on="2030-01-08"),
            notice("SILENT", kind="day_report", x2="not_stated"),
        )
        self.assertEqual(r["last_known_restriction_ids"], ["CLOSED"])
        self.assertEqual(r["result"], "uncertain")


class Conflicts(unittest.TestCase):
    def test_overlapping_orders_conflict_directly(self):
        r = run(notice("A"), notice("B", x2="reported_open"))
        self.assertEqual(r["result"], "sources_conflict")
        self.assertEqual(r["conflicts"][0]["strength"], "direct")

    def test_conflict_never_hides_the_restriction(self):
        r = run(notice("A"), notice("B", x2="reported_open"))
        self.assertEqual(r["restriction_ids"], ["A"])

    def test_undated_open_page_is_a_possible_conflict(self):
        r = run(
            notice("REPORT", kind="day_report"),
            notice("PAGE", kind="standing_page", x2="reported_open",
                   published_on="2028-05-14"),
        )
        self.assertEqual(r["conflicts"], [{
            "notice_ids": ["PAGE", "REPORT"],
            "strength": "possible",
            "reason": "validity_not_stated",
        }])
        self.assertEqual(r["result"], "restriction_found")

    def test_two_undated_sources_that_disagree_are_uncertain(self):
        r = run(
            notice("PAGE", kind="standing_page", x2="reported_open"),
            notice("ORDER", valid_until=None),
        )
        self.assertEqual(r["result"], "uncertain")
        self.assertEqual(r["restriction_ids"], ["ORDER"])
        self.assertEqual(len(r["conflicts"]), 1)

    def test_dated_open_report_does_not_cancel_an_undated_restriction(self):
        r = run(
            notice("REPORT", kind="day_report", x2="reported_open"),
            notice("ORDER", valid_until=None),
        )
        self.assertEqual(r["result"], "uncertain")

    def test_two_reports_on_one_day_may_be_a_change(self):
        r = run(
            notice("AM", kind="day_report", x2="reported_open"),
            notice("PM", kind="day_report"),
        )
        self.assertEqual(r["conflicts"][0]["reason"], "may_have_changed_during_day")

    def test_new_order_starting_today_may_be_a_change(self):
        r = run(
            notice("A", valid_until="2030-01-10"),
            notice("B", x2="conditional", valid_from="2030-01-10"),
        )
        self.assertEqual(r["conflicts"][0]["reason"], "may_have_changed_during_day")

    def test_agreeing_sources_do_not_conflict(self):
        r = run(notice("A"), notice("B"))
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["result"], "restriction_found")

    def test_expired_notice_cannot_conflict(self):
        r = run(
            notice("A", valid_until="2030-01-09"),
            notice("B", x2="reported_open"),
        )
        self.assertEqual(r["conflicts"], [])

    def test_vehicle_not_mentioned_is_not_a_conflict(self):
        r = run(notice("A"), notice("B", x2="not_stated"))
        self.assertEqual(r["conflicts"], [])

    def test_superseded_only_when_source_says_so(self):
        r = run(notice("A"), notice("B", x2="reported_open", supersedes_id="A"))
        self.assertEqual(state(r, "A"), "superseded")
        self.assertEqual(r["conflicts"], [])

    def test_expired_replacement_does_not_bring_the_old_order_back(self):
        r = run(
            notice("OLD", valid_from="2030-01-01", valid_until="2030-01-20"),
            notice("NEW", x2="reported_open", supersedes_id="OLD",
                   valid_from="2030-01-05", valid_until="2030-01-08"),
        )
        self.assertEqual(state(r, "OLD"), "superseded")
        self.assertEqual(state(r, "NEW"), "expired")
        self.assertEqual(r["restriction_ids"], [])
        self.assertEqual(r["result"], "uncertain")

    def test_chain_of_replacements_leaves_only_the_last(self):
        r = run(
            notice("A"),
            notice("B", supersedes_id="A"),
            notice("C", x2="conditional", supersedes_id="B"),
        )
        self.assertEqual(r["restriction_ids"], ["C"])

    def test_replacement_that_omits_the_vehicle_keeps_last_known_restriction(self):
        r = run(notice("A"), notice("B", x2="not_stated", supersedes_id="A"))
        self.assertEqual(state(r, "A"), "superseded")
        self.assertEqual(r["restriction_ids"], [])
        self.assertEqual(r["last_known_restriction_ids"], ["A"])
        self.assertEqual(r["result"], "uncertain")

    def test_replacement_that_omits_the_vehicle_does_not_revive_expired_order(self):
        r = run(
            notice("A", valid_until="2030-01-09"),
            notice("B", x2="not_stated", supersedes_id="A"),
        )
        self.assertEqual(r["last_known_restriction_ids"], [])

    def test_future_order_does_not_supersede_yet(self):
        r = run(
            notice("A"),
            notice("B", x2="reported_open", supersedes_id="A",
                   valid_from="2030-01-11"),
        )
        self.assertEqual(state(r, "A"), "covers_date")


class Safety(unittest.TestCase):
    def test_no_data_is_not_called_safe_or_open(self):
        r = run()
        self.assertEqual(r["result"], "uncertain")
        self.assertIn("does not mean the road is open or safe", r["disclaimer"])

    # Regression test: no information for the date must not look like
    # "no restriction".
    def test_date_not_covered_by_any_notice_is_uncertain(self):
        cases = {
            "expired order": notice("A", valid_until="2030-01-09"),
            "order not started": notice("A", valid_from="2030-01-11"),
            "older open report": notice("A", kind="day_report", x2="reported_open",
                                        observed_on="2030-01-09"),
            "later report": notice("A", kind="day_report", observed_on="2030-01-11"),
            "other segment": notice("A", segments=["another"]),
        }
        for name, n in cases.items():
            for vehicle in ("4x2", "4x4"):
                with self.subTest(case=name, vehicle=vehicle):
                    self.assertEqual(run(n, vehicle=vehicle)["result"], "uncertain")

    def test_no_restriction_needs_a_dated_source_for_the_vehicle(self):
        r = run(notice("A", kind="day_report", x2="reported_open"))
        self.assertEqual(r["result"], "no_restriction_recorded")

    def test_only_an_undated_open_page_is_uncertain(self):
        r = run(notice("PAGE", kind="standing_page", x2="reported_open"))
        self.assertEqual(r["result"], "uncertain")


if __name__ == "__main__":
    unittest.main()
