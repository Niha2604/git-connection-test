"""Read segments and notices from the generated SQLite database (read-only)."""
import sqlite3
from pathlib import Path


class DatabaseUnavailable(Exception):
    """The database file is missing or is not a WinterRoute database."""


def load(db_path):
    """Return (segments, notices) in the shape that matching.check() expects."""
    path = Path(db_path)
    if not path.is_file():
        raise DatabaseUnavailable(f"{path.name} has not been built")
    db = None
    try:
        # Lambda's code folder is read-only. immutable=1 stops SQLite from trying
        # to create lock files next to the database.
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        db.row_factory = sqlite3.Row
        segments = [
            dict(row)
            for row in db.execute("SELECT id, name FROM segments ORDER BY sort_order")
        ]
        notices = {
            row["id"]: {**dict(row), "segments": [], "rules": {}}
            for row in db.execute("SELECT * FROM notices ORDER BY id")
        }
        for row in db.execute("SELECT notice_id, segment_id FROM notice_segments"):
            notices[row["notice_id"]]["segments"].append(row["segment_id"])
        for row in db.execute("SELECT * FROM notice_rules"):
            notices[row["notice_id"]]["rules"][row["vehicle"]] = {
                "effect": row["effect"],
                "condition": row["condition"],
            }
        return segments, list(notices.values())
    except sqlite3.Error as exc:
        raise DatabaseUnavailable(str(exc)) from exc
    finally:
        if db is not None:
            db.close()
