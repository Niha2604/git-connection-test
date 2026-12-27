"""Tests for repair_notices.py, using copies of the drafts in temporary folders."""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_db  # noqa: E402
import repair_notices  # noqa: E402

CHECKED = "2026-12-19T10:00:00+05:30"


def scramble(text):
    """Imitate UTF-8 read as Windows-1252, as Windows PowerShell 5.1 does."""
    out = []
    for byte in text.encode("utf-8"):
        try:
            out.append(bytes([byte]).decode("cp1252"))
        except UnicodeDecodeError:
            out.append(chr(byte))
    return "".join(out)


class Repair(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.drafts = build_db.load_json(ROOT / "data" / "drafts.json")
        self.ids = ["ls-2026-12-09-tourist-order", "au-2026-12-04-tunnel-closed",
                    "ls-2026-12-16-daily-report"]
        base = build_db.load_json(ROOT / "data" / "notices.json")
        chosen = [d for d in self.drafts["notices"] if d["id"] in self.ids]
        base["notices"] = [{**d, "last_checked_at": CHECKED} for d in chosen]
        self.good = base
        self.data_path = self.dir / "notices.json"
        self.drafts_path = self.dir / "drafts.json"
        self.drafts_path.write_text(json.dumps(self.drafts, ensure_ascii=False), encoding="utf-8")
        patcher = mock.patch.object(repair_notices, "BACKUPS", self.dir / "backups")
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, data, bom=False, crlf=False):
        text = json.dumps(data, ensure_ascii=False, indent=2)
        if crlf:
            text = text.replace("\n", "\r\n")
        self.data_path.write_bytes(("\ufeff" if bom else "").encode() + text.encode("utf-8"))

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = repair_notices.main(list(args), self.data_path, self.drafts_path)
        return code, out.getvalue()

    def scrambled(self):
        bad = json.loads(json.dumps(self.good))
        for n in bad["notices"]:
            n["excerpt"] = scramble(n["excerpt"])
        return bad

    def test_scrambled_hindi_is_detected_and_restored_exactly(self):
        for draft in self.drafts["notices"]:
            with self.subTest(notice=draft["id"]):
                bad = scramble(draft["excerpt"])
                if bad != draft["excerpt"]:
                    self.assertRegex(bad, build_db.GARBLED)
                    self.assertEqual(repair_notices.unscramble(bad), draft["excerpt"])

    def test_report_only_changes_nothing(self):
        self.write(self.scrambled(), bom=True, crlf=True)
        before = self.data_path.read_bytes()
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("repairable: excerpt", text)
        self.assertEqual(self.data_path.read_bytes(), before)
        self.assertFalse((self.dir / "backups").exists())

    def test_fix_restores_the_file_and_keeps_a_backup(self):
        self.write(self.scrambled(), bom=True, crlf=True)
        before = self.data_path.read_bytes()
        code, _ = self.run_main("--fix")
        self.assertEqual(code, 0)
        self.assertEqual(build_db.load_json(self.data_path), self.good)
        backups = list((self.dir / "backups").rglob("notices.json"))
        self.assertEqual([b.read_bytes() for b in backups], [before])
        self.assertEqual(build_db.validate(build_db.load_json(self.data_path)), [])

    def test_clean_file_is_not_touched(self):
        self.write(self.good)
        before = self.data_path.read_bytes()
        code, text = self.run_main("--fix")
        self.assertEqual(code, 0)
        self.assertIn("only the display was wrong", text)
        self.assertEqual(self.data_path.read_bytes(), before)

    def test_repair_that_does_not_match_the_draft_is_not_saved(self):
        bad = self.scrambled()
        bad["notices"][0]["excerpt"] = scramble("\u0915\u0941\u091b \u0914\u0930")
        self.write(bad)
        before = self.data_path.read_bytes()
        code, text = self.run_main("--fix")
        self.assertEqual(code, 1)
        self.assertIn("NOT repairable automatically", text)
        self.assertIn("Check these by hand", text)
        self.assertNotEqual(self.data_path.read_bytes(), before)  # the others were repaired
        repaired = build_db.load_json(self.data_path)["notices"]
        self.assertEqual(repaired[1:], self.good["notices"][1:])
        kept = build_db.load_json(self.data_path)["notices"][0]["excerpt"]
        self.assertEqual(kept, bad["notices"][0]["excerpt"])

    def test_encoding_is_repaired_even_when_a_correction_is_pending(self):
        bad = self.scrambled()
        bad["notices"][1]["time_note"] = "An older wording"
        self.write(bad)
        code, text = self.run_main("--fix")
        self.assertEqual(code, 0)
        notice = build_db.load_json(self.data_path)["notices"][1]
        self.assertEqual(notice["excerpt"], self.good["notices"][1]["excerpt"])
        self.assertEqual(notice["time_note"], "An older wording")
        self.assertIn("still differs from its draft: time_note", text)
        self.assertIn("--withdraw", text)

    def test_withdraw_moves_notices_back_to_review(self):
        self.write(self.good)
        code, _ = self.run_main("--withdraw", self.ids[1])
        self.assertEqual(code, 0)
        ids = [n["id"] for n in build_db.load_json(self.data_path)["notices"]]
        self.assertNotIn(self.ids[1], ids)
        self.assertEqual(len(list((self.dir / "backups").rglob("notices.json"))), 1)

    def test_two_changes_in_the_same_second_keep_both_backups(self):
        self.write(self.scrambled())
        fixed_time = datetime(2030, 1, 1, 9, 0, 0, tzinfo=repair_notices.IST)
        with mock.patch.object(repair_notices, "now", return_value=fixed_time):
            self.assertEqual(self.run_main("--fix")[0], 0)
            self.assertEqual(self.run_main("--withdraw", self.ids[0])[0], 0)
        folders = sorted(p.name for p in (self.dir / "backups").iterdir())
        self.assertEqual(folders, ["20300101-090000", "20300101-090000-2"])
        for name in folders:
            self.assertTrue((self.dir / "backups" / name / "notices.json").is_file())

    def test_backup_folder_names_are_valid_on_windows(self):
        self.write(self.good)
        self.assertEqual(self.run_main("--withdraw", self.ids[0])[0], 0)
        for folder in (self.dir / "backups").iterdir():
            self.assertRegex(folder.name, r"\A[0-9]{8}-[0-9]{6}(-[0-9]+)?\Z")
            self.assertIsNone(re.search(r'[<>:"/\\|?*]', folder.name))

    def test_backup_name_refuses_anything_but_a_real_time(self):
        with self.assertRaises(TypeError):
            repair_notices.backup_stamp(mock.MagicMock())

    def test_withdraw_refuses_unknown_ids(self):
        self.write(self.good)
        before = self.data_path.read_bytes()
        code, _ = self.run_main("--withdraw", "not-there")
        self.assertEqual(code, 1)
        self.assertEqual(self.data_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
