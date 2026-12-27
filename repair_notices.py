"""Repair notices.json text that was saved with the wrong encoding.

Usage, from the project folder:
    python scripts/repair_notices.py              report only, changes nothing
    python scripts/repair_notices.py --fix        repair the encoding
    python scripts/repair_notices.py --withdraw ID [ID ...]
                                                  move approved notices back to
                                                  review (drafts.json keeps them)

Before any change, data/notices.json is copied to data/backups/<time>/.
A garbled field is repaired only if the repaired text is exactly the same as
that field in data/drafts.json. Nothing is guessed. Anything else is reported
and left unchanged for a person to check.
"""
import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from build_db import DEFAULT_DATA, GARBLED, IST, ROOT, DataError, load_json, validate

DRAFTS = ROOT / "data" / "drafts.json"
BACKUPS = ROOT / "data" / "backups"

# Windows-1252 bytes that have no character. Programs that misread UTF-8 as
# Windows-1252 usually keep these as the matching control character.
_UNDEFINED = {0x81, 0x8D, 0x8F, 0x90, 0x9D}


def unscramble(text):
    """Undo UTF-8 that was read as Windows-1252, or return None if it was not."""
    current = text
    for _ in range(3):  # text can be scrambled more than once
        if not GARBLED.search(current):
            return current if current != text else None
        data = bytearray()
        for char in current:
            if ord(char) in _UNDEFINED:
                data.append(ord(char))
                continue
            try:
                data += char.encode("cp1252")
            except UnicodeEncodeError:
                return None
        try:
            current = data.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return None if GARBLED.search(current) else current


def repair_value(value):
    if isinstance(value, str):
        fixed = unscramble(value)
        return fixed if fixed is not None else value
    if isinstance(value, list):
        return [repair_value(v) for v in value]
    if isinstance(value, dict):
        return {k: repair_value(v) for k, v in value.items()}
    return value


def repair_notice(notice, draft):
    """Return the notice with verified repairs, the repaired and the unrepaired fields."""
    result, fixed, failed = dict(notice), [], []
    for name, value in notice.items():
        repaired = repair_value(value)
        if repaired == value:
            continue
        if draft is not None and draft.get(name) == repaired:
            result[name] = repaired
            fixed.append(name)
        else:
            failed.append(name)
    return result, fixed, failed


def compare(notice, draft):
    """Fields that differ from the draft, apart from the approval time."""
    names = (set(notice) | set(draft)) - {"last_checked_at"}
    return sorted(n for n in names if notice.get(n) != draft.get(n))


def now():
    """The current time in India. Tests replace this function."""
    return datetime.now(IST)


def backup_stamp(moment):
    """A folder name such as 20261222-120200: digits and a hyphen only."""
    if not isinstance(moment, datetime):
        raise TypeError("backup time must be a datetime")
    return moment.strftime("%Y%m%d-%H%M%S")


def backup(path):
    stamp = backup_stamp(now())
    folder = BACKUPS / stamp
    number = 1
    while folder.exists():  # two runs in the same second must not share a folder
        number += 1
        folder = BACKUPS / f"{stamp}-{number}"
    folder.mkdir(parents=True)
    shutil.copy2(path, folder / path.name)
    return folder / path.name


def save(data, path):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def main(argv=None, data_path=DEFAULT_DATA, drafts_path=DRAFTS):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fix", action="store_true")
    group.add_argument("--withdraw", nargs="+", metavar="ID")
    args = parser.parse_args(argv)
    data_path, drafts_path = Path(data_path), Path(drafts_path)
    try:
        data = load_json(data_path)
        drafts = {d["id"]: d for d in load_json(drafts_path)["notices"]}
    except DataError as exc:
        print("FAILED:", *exc.errors, sep="\n  - ")
        return 1

    notices = data["notices"]
    if args.withdraw:
        known = {n["id"] for n in notices}
        missing = [i for i in args.withdraw if i not in known]
        if missing:
            print("NOT CHANGED. Not in notices.json:", ", ".join(missing))
            return 1
        no_draft = [i for i in args.withdraw if i not in drafts]
        if no_draft:
            print("NOT CHANGED. These have no draft, so they would be lost:", ", ".join(no_draft))
            return 1
        saved = backup(data_path)
        data["notices"] = [n for n in notices if n["id"] not in args.withdraw]
        save(data, data_path)
        print(f"Backup: {saved}")
        print(f"Moved back to review: {', '.join(args.withdraw)}")
        print("Run python scripts/review_drafts.py to check them again.")
        return 0

    repaired, problems, changed = [], [], []
    for notice in notices:
        draft = drafts.get(notice["id"])
        result, fixed, failed = repair_notice(notice, draft)
        differs = compare(result, draft) if draft else ["no draft found"]
        parts = []
        if fixed:
            parts.append("repairable: " + ", ".join(fixed))
            changed.append(notice["id"])
        if failed:
            parts.append("garbled, NOT repairable automatically: " + ", ".join(failed))
            problems.append(notice["id"])
        print(f"{notice['id']}: {'; '.join(parts) or 'text OK'}")
        if differs:
            print(f"    still differs from its draft: {', '.join(differs)}")
        repaired.append(result)

    if not changed:
        print("\nNo repairable garbled text found. If Hindi looked garbled in PowerShell,")
        print("the file is probably fine and only the display was wrong.")
    if problems:
        print("\nCheck these by hand against their sources:", ", ".join(problems))
    if any(compare(n, drafts[n["id"]]) for n in repaired if n["id"] in drafts):
        print("\nA notice that differs from its draft was approved from an older draft.")
        print("Move it back to review with --withdraw, then approve it again.")
    if not args.fix or not changed:
        if changed:
            print("\nReport only. Run again with --fix to repair:", ", ".join(changed))
        return 1 if problems else 0

    updated = {**data, "notices": repaired}
    errors = [] if problems else validate(updated)
    if errors:
        print("NOT CHANGED. The repaired file would be invalid:", *errors, sep="\n  - ")
        return 1
    saved = backup(data_path)
    save(updated, data_path)
    print(f"\nBackup: {saved}\nRepaired: {', '.join(changed)}")
    print("Now run: python scripts/build_db.py")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
