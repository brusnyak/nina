"""Tests for nina.core.keylog: record_line, append_record, summarize."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.keylog import append_record, record_line, summarize


class TestRecordLine(unittest.TestCase):
    def test_record_format_exact_fields(self) -> None:
        line = record_line(
            ts="2026-12-19T11:00:00Z",
            key_name="API_KEY",
            key_index=0,
            key_count=3,
            model="gpt-4",
            tokens=120,
        )
        rec = json.loads(line)
        self.assertEqual(
            set(rec.keys()),
            {"ts", "key_name", "key_index", "key_count", "model", "tokens"},
        )
        self.assertEqual(rec["ts"], "2026-12-19T11:00:00Z")
        self.assertEqual(rec["key_name"], "API_KEY")
        self.assertEqual(rec["key_index"], 0)
        self.assertEqual(rec["key_count"], 3)
        self.assertEqual(rec["model"], "gpt-4")
        self.assertEqual(rec["tokens"], 120)

    def test_record_line_is_compact_json(self) -> None:
        line = record_line("t", "K", 1, 2, "m", 3)
        self.assertNotIn(" ", line)

    def test_bad_key_name_raises_value_error(self) -> None:
        bad_names = ["api_key", "API-key", "123ABC", "ABC abc", "", "lower", "A-B"]
        for name in bad_names:
            with self.assertRaises(ValueError):
                record_line("t", name, 0, 1, "m", 0)

    def test_valid_key_names(self) -> None:
        for name in ["A", "API_KEY", "NIM_1", "KEY_9", "Z"]:
            record_line("t", name, 0, 1, "m", 0)  # should not raise


class TestAppendRecord(unittest.TestCase):
    def test_append_creates_parent_dirs_and_returns_true(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "deep" / "log.jsonl"
            ok = append_record(p, ts="t", key_name="K", key_index=0, key_count=1, model="m", tokens=5)
            self.assertTrue(ok)
            self.assertTrue(p.exists())
            self.assertEqual(p.read_text().strip(), '{"ts":"t","key_name":"K","key_index":0,"key_count":1,"model":"m","tokens":5}')

    def test_append_record_adds_newline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "log.jsonl"
            append_record(p, ts="t1", key_name="K", key_index=0, key_count=1, model="m", tokens=1)
            append_record(p, ts="t2", key_name="K", key_index=1, key_count=2, model="m", tokens=2)
            lines = p.read_text().splitlines()
            self.assertEqual(len(lines), 2)

    def test_append_record_never_raises_on_os_error(self) -> None:
        ok = append_record("/proc/1/keylog.jsonl", ts="t", key_name="K", key_index=0, key_count=1, model="m", tokens=1)
        self.assertFalse(ok)


class TestSummarize(unittest.TestCase):
    def test_summarize_maps_key_name_to_count(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "log.jsonl"
            append_record(p, ts="t1", key_name="API_KEY", key_index=0, key_count=1, model="m", tokens=1)
            append_record(p, ts="t2", key_name="API_KEY", key_index=1, key_count=2, model="m", tokens=2)
            append_record(p, ts="t3", key_name="OTHER_KEY", key_index=0, key_count=1, model="m", tokens=3)
            self.assertEqual(summarize(p), {"API_KEY": 2, "OTHER_KEY": 1})

    def test_summarize_missing_file_returns_empty_dict(self) -> None:
        self.assertEqual(summarize("/nonexistent/path/log.jsonl"), {})


if __name__ == "__main__":
    unittest.main()
