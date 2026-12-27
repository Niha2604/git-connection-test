"""Check draft notices against their sources, one at a time.

Usage, from the project folder:
    python scripts/review_drafts.py

For each draft this shows every field and opens the source in your browser.
Only a draft you approve is stamped with the current time and copied to
data/notices.json. To correct a draft, edit data/drafts.json and run this again.
"""
import json
import os
import sys
import webbrowser
from datetime import datetime
from pathlib import Path

from build_db import DEFAULT_DATA, IST, ROOT, DataError, load_json, validate

DRAFTS = ROOT / "data" / "drafts.json"


def approve(data, draft, now):
    """Return a copy of data with the draft added, or raise DataError."""
    if any(n["id"] == draft["id"] for n in data["notices"]):
        raise DataError([f"{draft['id']!r} is already in notices.json"])
    stamped = {**draft, "last_checked_at": now.astimezone(IST).isoformat(timespec="seconds")}
    updated = {**data, "notices": data["notices"] + [stamped]}
    errors = validate(updated, now)
    if errors:
        raise DataError(errors)
    return updated


def save(data, path):
    temp = Path(path).with_name(Path(path).name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def show(draft):
    print("\n" + "=" * 70)
    for name, value in draft.items():
        if name == "rules":
            for vehicle, rule in value.items():
                extra = f" ({rule['condition']})" if rule.get("condition") else ""
                print(f"  {'rule ' + vehicle:16} {rule['effect']}{extra}")
        elif name != "last_checked_at":
            text = ", ".join(value) if isinstance(value, list) else value
            print(f"  {name:16} {text if text is not None else '- not stated'}")


def main(data_path=DEFAULT_DATA, drafts_path=DRAFTS, ask=input, open_url=webbrowser.open):
    # Older Windows consoles cannot print Hindi. Show a placeholder, do not crash.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        data = load_json(data_path)
        errors = validate(data)
        if errors:
            raise DataError(errors)
        drafts = load_json(drafts_path)["notices"]
    except DataError as exc:
        print("FAILED:\n  - " + "\n  - ".join(exc.errors))
        return 1

    done = {n["id"] for n in data["notices"]}
    waiting = [d for d in drafts if d["id"] not in done]
    added = 0
    for number, draft in enumerate(waiting, 1):
        show(draft)
        open_url(draft["source_url"])
        print(f"\nDraft {number} of {len(waiting)}. Compare every field with the source.")
        answer = ask("Does everything match? Type yes, skip or quit: ").strip().lower()
        if answer == "quit":
            break
        if answer != "yes":
            print("Skipped.")
            continue
        try:
            data = approve(data, draft, datetime.now(IST))
        except DataError as exc:
            print("NOT ADDED:\n  - " + "\n  - ".join(exc.errors))
            continue
        save(data, data_path)
        added += 1
        print("Added to notices.json.")
    print(f"\n{added} added, {len(data['notices'])} in notices.json.")
    if added:
        print("Now run: python scripts/build_db.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
