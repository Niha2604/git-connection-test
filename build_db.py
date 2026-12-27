"""Validate data/notices.json and build the WinterRoute SQLite database.

Usage, from the project folder:
    python scripts/build_db.py --check     validate only
    python scripts/build_db.py             validate, then build src/notices.db

If any record is invalid, every problem is listed, no database is written and
the exit code is 1. Records are never skipped, corrected or guessed.

This script checks the FORM of each record. It cannot check that a notice is
true, current or copied correctly. A person must read every source.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data" / "notices.json"
DEFAULT_OUT = ROOT / "src" / "notices.db"
SCHEMA = ROOT / "db" / "schema.sql"

KINDS = ("order", "day_report", "standing_page")
SOURCE_TYPES = ("official", "news")
VEHICLES = ("4x2", "4x4")
EFFECTS = ("not_allowed", "conditional", "reported_open", "not_stated")
MAX_EXCERPT = 200

TOP_FIELDS = {"is_test_data", "segments", "notices"}
SEGMENT_FIELDS = {"id", "name", "sort_order"}
REQUIRED_TEXT = (
    "id", "kind", "title", "summary", "excerpt", "applies_to",
    "source_name", "source_type", "source_url", "last_checked_at",
)
DATE_FIELDS = ("published_on", "observed_on", "valid_from", "valid_until", "listed_until")
OPTIONAL_TEXT = ("time_note", "uncertainty", "supersedes_id")
NOTICE_COLUMNS = REQUIRED_TEXT + DATE_FIELDS + OPTIONAL_TEXT
NOTICE_FIELDS = set(NOTICE_COLUMNS) | {"segments", "rules"}

ID_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIME_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-9]{2})"
)
IST = timezone(timedelta(hours=5, minutes=30))
PLACEHOLDER_HOSTS = ("example.com", "example.org", "example.net")
PLACEHOLDER_ENDINGS = (".invalid", ".test", ".example", ".localhost")
# Text saved by a program that misread UTF-8 (for example Windows PowerShell 5.1)
# shows these. Dashes and quotes become "\u00e2\u20ac...". Hindi becomes "\u00e0\u00a4...", and 4\u00d74 becomes "4\u00c3\u20144".
GARBLED = re.compile("[\u00c2\u00c3\u00e0\u00e2][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013-\u203a\u20ac\u2122]|\ufffd")


class DataError(Exception):
    """Raised with the full list of problems found in the data."""

    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


def _no_duplicate_keys(pairs):
    # Plain json.load keeps only the last duplicate, which would lose data.
    result = {}
    for key, value in pairs:
        if key in result:
            raise DataError([f"duplicate field {key!r} inside one JSON object"])
        result[key] = value
    return result


def load_json(path):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
        return json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except OSError as exc:
        raise DataError([f"cannot read {path}: {exc.strerror}"]) from exc
    except UnicodeDecodeError as exc:
        raise DataError([f"{path} is not saved as UTF-8"]) from exc
    except json.JSONDecodeError as exc:
        raise DataError(
            [f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"]
        ) from exc


def _is_text(value):
    return isinstance(value, str) and value.strip() != ""


def _parse_date(value):
    if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_time(value):
    if not isinstance(value, str) or not TIME_PATTERN.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _url_problem(url, is_test_data):
    if re.search(r"\s", url):
        return "must not contain spaces"
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # raises ValueError if the port is not a valid number
    except ValueError:
        return "is not a valid web address"
    if parts.scheme != "https":
        return "must start with https://"
    if "." not in host or host.startswith(".") or ".." in host:
        return "must contain a full site name"
    if parts.username or parts.password:
        return "must not contain a user name or password"
    placeholder = host.endswith(PLACEHOLDER_ENDINGS) or any(
        host == h or host.endswith("." + h) for h in PLACEHOLDER_HOSTS
    )
    if placeholder and not is_test_data:
        return "is a placeholder address, not a real source"
    if is_test_data and not placeholder:
        return "must be a placeholder address in test data"
    return None


def _check_fields(record, allowed, where, errors):
    for name in sorted(set(record) - allowed):
        errors.append(f"{where}: unknown field {name!r} (check the spelling)")


def _check_id(value, where, is_test_data, errors):
    if not ID_PATTERN.fullmatch(value):
        errors.append(f"{where}: id may use only a-z, 0-9 and single hyphens")
    elif value.startswith("test-") != is_test_data:
        errors.append(
            f"{where}: id must start with 'test-' in test data, and never in real data"
        )


def _check_segments(items, is_test_data, errors):
    ids, orders = set(), set()
    if not isinstance(items, list) or not items:
        errors.append("segments: must be a list with at least one segment")
        return ids
    for index, item in enumerate(items):
        where = f"segments[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where}: must be an object")
            continue
        _check_fields(item, SEGMENT_FIELDS, where, errors)
        if not _is_text(item.get("name")):
            errors.append(f"{where}: name is required")
        order = item.get("sort_order")
        if type(order) is not int:
            errors.append(f"{where}: sort_order must be a whole number")
        elif order in orders:
            errors.append(f"{where}: sort_order {order} is used twice")
        else:
            orders.add(order)
        segment_id = item.get("id")
        if not _is_text(segment_id):
            errors.append(f"{where}: id is required")
            continue
        _check_id(segment_id, where, is_test_data, errors)
        if segment_id in ids:
            errors.append(f"{where}: duplicate segment id {segment_id!r}")
        ids.add(segment_id)
    return ids


def _check_rules(rules, where, errors):
    if not isinstance(rules, dict):
        errors.append(f"{where}: rules must be an object with '4x2' and '4x4'")
        return
    for vehicle in sorted(set(rules) - set(VEHICLES)):
        errors.append(f"{where}: unknown vehicle {vehicle!r}")
    for vehicle in VEHICLES:
        rule = rules.get(vehicle)
        if not isinstance(rule, dict):
            errors.append(
                f"{where}: rule for {vehicle} is required "
                "(use effect 'not_stated' if the source does not say)"
            )
            continue
        _check_fields(rule, {"effect", "condition"}, f"{where} rule {vehicle}", errors)
        effect, condition = rule.get("effect"), rule.get("condition")
        if effect not in EFFECTS:
            errors.append(
                f"{where}: {vehicle} effect {effect!r} must be one of {', '.join(EFFECTS)}"
            )
        elif effect == "conditional" and not _is_text(condition):
            errors.append(f"{where}: {vehicle} is conditional, so condition is required")
        elif effect != "conditional" and condition is not None:
            errors.append(f"{where}: {vehicle} has a condition but is not 'conditional'")


def _check_dates(notice, where, is_test_data, now, errors):
    dates = {}
    for name in DATE_FIELDS:
        value = notice.get(name)
        if value is None:
            continue
        dates[name] = _parse_date(value)
        if dates[name] is None:
            errors.append(f"{where}: {name} {value!r} is not a real YYYY-MM-DD date")
    checked = None
    if _is_text(notice.get("last_checked_at")):
        checked = _parse_time(notice["last_checked_at"])
        if checked is None:
            errors.append(
                f"{where}: last_checked_at must look like 2030-01-20T09:00:00+05:30"
            )

    kind = notice.get("kind")
    given = {name for name in DATE_FIELDS if notice.get(name) is not None}
    if kind == "day_report" and "observed_on" not in given:
        errors.append(f"{where}: a day_report needs observed_on")
    if kind in ("order", "standing_page") and "observed_on" in given:
        errors.append(f"{where}: only a day_report may have observed_on")
    if kind in ("day_report", "standing_page") and given & {"valid_from", "valid_until"}:
        errors.append(f"{where}: only an order may have valid_from or valid_until")
    if kind == "order" and not given & {"published_on", "valid_from"}:
        errors.append(f"{where}: an order needs published_on or valid_from")

    def in_order(first, second):
        a, b = dates.get(first), dates.get(second)
        if a and b and a > b:
            errors.append(f"{where}: {second} is before {first}")

    in_order("valid_from", "valid_until")
    in_order("published_on", "listed_until")
    in_order("observed_on", "published_on")  # otherwise it is a forecast, not a report

    if checked:
        checked_day = checked.astimezone(IST).date()
        for name in ("published_on", "observed_on"):
            if dates.get(name) and dates[name] > checked_day:
                errors.append(f"{where}: last_checked_at is before {name}")
        if not is_test_data and checked > now:
            errors.append(f"{where}: last_checked_at is in the future")


def _check_supersedes(notices, errors):
    by_id = {n["id"]: n for n in notices if _is_text(n.get("id"))}
    for notice_id, notice in by_id.items():
        old_id = notice.get("supersedes_id")
        if not _is_text(old_id):
            continue
        where = f"notice {notice_id!r}"
        if old_id == notice_id:
            errors.append(f"{where}: cannot supersede itself")
            continue
        old = by_id.get(old_id)
        if old is None:
            errors.append(f"{where}: supersedes_id {old_id!r} does not exist")
            continue
        if isinstance(notice.get("segments"), list) and isinstance(old.get("segments"), list):
            if not any(s in old["segments"] for s in notice["segments"]):
                errors.append(f"{where}: shares no road segment with {old_id!r}")
        new_day = _parse_date(notice.get("published_on"))
        old_day = _parse_date(old.get("published_on"))
        if new_day and old_day and new_day < old_day:
            errors.append(f"{where}: was published before {old_id!r}, so cannot replace it")

        seen, current = {notice_id}, old_id
        while current in by_id and current not in seen:
            seen.add(current)
            current = by_id[current].get("supersedes_id")
            if not isinstance(current, str):
                break
        if current == notice_id:
            errors.append(f"{where}: supersedes_id forms a loop")


def validate(data, now=None):
    """Return a list of every problem found. An empty list means valid."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(data, dict):
        return ["the file must contain one JSON object"]
    errors = []
    _check_fields(data, TOP_FIELDS, "file", errors)
    is_test_data = data.get("is_test_data")
    if not isinstance(is_test_data, bool):
        return errors + ["file: is_test_data must be true or false"]

    segment_ids = _check_segments(data.get("segments"), is_test_data, errors)
    notices = data.get("notices")
    if not isinstance(notices, list):
        return errors + ["notices: must be a list (it may be empty)"]

    seen = set()
    for index, notice in enumerate(notices):
        where = f"notices[{index}]"
        if not isinstance(notice, dict):
            errors.append(f"{where}: must be an object")
            continue
        if _is_text(notice.get("id")):
            where += f" {notice['id']!r}"
        _check_fields(notice, NOTICE_FIELDS, where, errors)

        for name in REQUIRED_TEXT:
            if not _is_text(notice.get(name)):
                errors.append(f"{where}: {name} is required")
        for name in OPTIONAL_TEXT:
            if notice.get(name) is not None and not _is_text(notice[name]):
                errors.append(f"{where}: {name} must be text or null")
        for name in NOTICE_COLUMNS:
            if isinstance(notice.get(name), str) and GARBLED.search(notice[name]):
                errors.append(
                    f"{where}: {name} looks garbled (text saved with the wrong encoding)"
                )

        if _is_text(notice.get("id")):
            _check_id(notice["id"], where, is_test_data, errors)
            if notice["id"] in seen:
                errors.append(f"{where}: duplicate notice id")
            seen.add(notice["id"])
        if _is_text(notice.get("kind")) and notice["kind"] not in KINDS:
            errors.append(f"{where}: kind must be one of {', '.join(KINDS)}")
        if _is_text(notice.get("source_type")) and notice["source_type"] not in SOURCE_TYPES:
            errors.append(f"{where}: source_type must be one of {', '.join(SOURCE_TYPES)}")
        if _is_text(notice.get("excerpt")) and len(notice["excerpt"]) > MAX_EXCERPT:
            errors.append(f"{where}: excerpt is longer than {MAX_EXCERPT} characters")
        if _is_text(notice.get("source_url")):
            problem = _url_problem(notice["source_url"], is_test_data)
            if problem:
                errors.append(f"{where}: source_url {problem}")

        _check_dates(notice, where, is_test_data, now, errors)

        links = notice.get("segments")
        if not isinstance(links, list) or not links:
            errors.append(f"{where}: needs at least one road segment")
        else:
            for position, link in enumerate(links):
                if not isinstance(link, str) or link not in segment_ids:
                    errors.append(f"{where}: unknown road segment {link!r}")
                elif link in links[:position]:
                    errors.append(f"{where}: road segment {link!r} is listed twice")
        _check_rules(notice.get("rules"), where, errors)

    _check_supersedes([n for n in notices if isinstance(n, dict)], errors)
    return errors


def build(data, out_path, now=None):
    """Validate data, then write the database. Returns the row counts.

    The database is built in a temporary file and moved into place only when
    complete, so a failed build never leaves a half-written database.
    """
    errors = validate(data, now)
    if errors:
        raise DataError(errors)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = out_path.with_name(out_path.name + ".tmp")
    temp_path.unlink(missing_ok=True)
    notices = data["notices"]
    expected = {
        "segments": len(data["segments"]),
        "notices": len(notices),
        "notice_segments": sum(len(n["segments"]) for n in notices),
        "notice_rules": len(notices) * len(VEHICLES),
    }
    db = sqlite3.connect(temp_path)
    try:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        with db:
            db.executemany(
                "INSERT INTO segments (id, name, sort_order) VALUES (?, ?, ?)",
                [(s["id"], s["name"], s["sort_order"]) for s in data["segments"]],
            )
            marks = ", ".join("?" for _ in NOTICE_COLUMNS)
            db.executemany(
                f"INSERT INTO notices ({', '.join(NOTICE_COLUMNS)}) VALUES ({marks})",
                [[n.get(name) for name in NOTICE_COLUMNS] for n in notices],
            )
            db.executemany(
                "INSERT INTO notice_segments (notice_id, segment_id) VALUES (?, ?)",
                [(n["id"], s) for n in notices for s in n["segments"]],
            )
            db.executemany(
                "INSERT INTO notice_rules (notice_id, vehicle, effect, condition) "
                "VALUES (?, ?, ?, ?)",
                [
                    (n["id"], v, n["rules"][v]["effect"], n["rules"][v].get("condition"))
                    for n in notices
                    for v in VEHICLES
                ],
            )
        actual = {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in expected
        }
        if actual != expected:
            raise DataError([f"row counts differ: expected {expected}, got {actual}"])
        db.close()
        os.replace(temp_path, out_path)
    except sqlite3.Error as exc:
        raise DataError([f"the database rejected the data: {exc}"]) from exc
    finally:
        db.close()
        temp_path.unlink(missing_ok=True)
    return actual


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate notices and build the database.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="validate without building")
    args = parser.parse_args(argv)
    try:
        data = load_json(args.data)
        errors = validate(data)
        if errors:
            raise DataError(errors)
        if data["is_test_data"] and args.out.resolve() == DEFAULT_OUT.resolve() and not args.check:
            raise DataError(["test data may not be built into the app database; use --out"])
        if args.check:
            print(f"VALID FORM: {len(data['notices'])} notices. Nothing was built.")
            return 0
        counts = build(data, args.out)
    except DataError as exc:
        print(f"FAILED: {len(exc.errors)} problem(s). No database was written.", file=sys.stderr)
        for error in exc.errors:
            # ascii() style escapes keep Hindi text from crashing older consoles.
            print("  - " + error.encode("ascii", "backslashreplace").decode(), file=sys.stderr)
        if args.out.exists() and not args.check:
            print("The existing database was left unchanged and may be out of date.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"FAILED: could not write the database: {exc}", file=sys.stderr)
        return 1
    print(f"BUILT {args.out}")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    if data["is_test_data"]:
        print("  This is FAKE TEST DATA.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
