"""WinterRoute matching rules.

Pure functions: no database, no network, no AWS. The caller passes notices that
were entered by hand from real sources. Nothing here may ever conclude that a
road is open or safe.
"""
from datetime import date
from itertools import combinations

VEHICLES = ("4x2", "4x4")
KINDS = ("order", "day_report", "standing_page")
RESTRICTIVE = ("not_allowed", "conditional")
EFFECTS = RESTRICTIVE + ("reported_open", "not_stated")

# States that take part in the result. All other states are shown as history.
CURRENT = ("covers_date", "validity_not_stated")

DISCLAIMER = (
    "Notices are entered by hand and are not live. A missing restriction does "
    "not mean the road is open or safe. Confirm with the police before leaving."
)


def _day(value):
    return date.fromisoformat(value) if value else None


def date_state(notice, travel_date):
    """Describe how one notice relates to the travel date."""
    kind = notice["kind"]
    published = _day(notice.get("published_on"))

    if kind == "day_report":
        # A report of conditions on one day says nothing certain about later days.
        observed = _day(notice["observed_on"])
        if travel_date == observed:
            return "covers_date"
        return "older_report" if travel_date > observed else "starts_later"

    if kind == "standing_page":
        # A web page that stays up with no stated validity.
        if published and travel_date < published:
            return "starts_later"
        return "validity_not_stated"

    if kind != "order":
        raise ValueError(f"unknown notice kind: {kind}")

    start = _day(notice.get("valid_from"))
    end = _day(notice.get("valid_until"))
    if end and travel_date > end:
        return "expired"
    if start and travel_date < start:
        return "starts_later"
    if start is None and published and travel_date < published:
        return "starts_later"
    if start and end:
        return "covers_date"
    return "validity_not_stated"


def _compare(a, b, travel_date):
    """Return a conflict record for two current notices, or None if they agree."""
    effects = {a["effect"], b["effect"]}
    if len(effects) == 1 or "not_stated" in effects:
        return None

    if "validity_not_stated" in (a["state"], b["state"]):
        strength, reason = "possible", "validity_not_stated"
    elif "day_report" in (a["kind"], b["kind"]):
        strength, reason = "possible", "may_have_changed_during_day"
    elif travel_date.isoformat() in (a.get("valid_from"), b.get("valid_from")) and (
        a.get("valid_from") != b.get("valid_from")
    ):
        # A newer order begins on this date, so the rule may have changed that day.
        strength, reason = "possible", "may_have_changed_during_day"
    else:
        strength, reason = "direct", "overlapping_orders"
    return {
        "notice_ids": sorted([a["id"], b["id"]]),
        "strength": strength,
        "reason": reason,
    }


def check(notices, segment_id, travel_date, vehicle):
    """Match notices to a segment, date and vehicle.

    result is one of: sources_conflict, restriction_found, uncertain,
    no_restriction_recorded.
    """
    if vehicle not in VEHICLES:
        raise ValueError(f"unknown vehicle: {vehicle}")

    matched = []
    for notice in notices:
        if segment_id not in notice["segments"]:
            continue
        rule = notice["rules"].get(vehicle, {"effect": "not_stated"})
        if rule["effect"] not in EFFECTS:
            raise ValueError(f"unknown effect: {rule['effect']}")
        matched.append(
            {
                **notice,
                "effect": rule["effect"],
                "condition": rule.get("condition"),
                "state": date_state(notice, travel_date),
            }
        )

    # Only a source's own words may retire an earlier notice (supersedes_id).
    # Once the replacement has started, the old notice stays retired even if the
    # replacement later expires.
    started = [n for n in matched if n["state"] != "starts_later"]
    replaced = {n.get("supersedes_id") for n in started}
    # A replacement that does not mention this vehicle leaves its rule unknown.
    replaced_silently = replaced - {
        n.get("supersedes_id") for n in started if n["effect"] != "not_stated"
    }
    unresolved = []
    for notice in matched:
        if notice["id"] in replaced:
            if (
                notice["id"] in replaced_silently
                and notice["state"] in CURRENT
                and notice["effect"] in RESTRICTIVE
            ):
                unresolved.append(notice)
            notice["state"] = "superseded"

    current = [n for n in matched if n["state"] in CURRENT]
    conflicts = [
        c for a, b in combinations(current, 2) if (c := _compare(a, b, travel_date))
    ]
    restrictions = [n for n in current if n["effect"] in RESTRICTIVE]

    # The latest earlier day report still matters if it described a restriction,
    # because nobody has told us that the restriction ended. A report about the
    # travel date itself replaces it. Reports that do not mention this vehicle
    # are ignored here, so they can never hide an earlier restriction.
    reported_today = any(
        n["kind"] == "day_report" and n["effect"] != "not_stated" for n in current
    )
    older = [
        n for n in matched
        if n["state"] == "older_report"
        and n["effect"] != "not_stated"
        and not reported_today
    ]
    latest = max((n["observed_on"] for n in older), default=None)
    last_known = [
        n for n in older
        if n["observed_on"] == latest and n["effect"] in RESTRICTIVE
    ] + unresolved

    # A source with no stated validity may simply be out of date. Its disagreement
    # is always reported in "conflicts", but it must not mask a dated restriction
    # or turn every date into "sources_conflict".
    dated_conflict = any(c["reason"] != "validity_not_stated" for c in conflicts)

    # With no dated source for this date we know nothing, so the result must be
    # "uncertain" and never "no_restriction_recorded".
    date_covered = any(n["state"] == "covers_date" for n in current)

    if dated_conflict:
        result = "sources_conflict"
    elif any(n["state"] == "covers_date" for n in restrictions):
        result = "restriction_found"
    elif (
        not date_covered
        or restrictions
        or last_known
        or any(
            n["state"] == "validity_not_stated" or n["effect"] == "not_stated"
            for n in current
        )
    ):
        result = "uncertain"
    else:
        result = "no_restriction_recorded"

    return {
        "segment": segment_id,
        "travel_date": travel_date.isoformat(),
        "vehicle": vehicle,
        "result": result,
        "restriction_ids": sorted(n["id"] for n in restrictions),
        "last_known_restriction_ids": sorted(n["id"] for n in last_known),
        "conflicts": conflicts,
        "notices": matched,
        "disclaimer": DISCLAIMER,
    }
