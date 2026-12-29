#!/usr/bin/env python3
"""
Tests for Fix 2: Pouch detection off (`pouches_counted`), Empty vs Underfilled,
backward-compatible SQLite migration with backup, and CSV/PDF/Email report parity.
"""

import base64
import csv
import glob
import io
import os
import re
import sqlite3
import tempfile
import unittest
import zlib

from counting import CrateCountingEngine, classify_crate_fill
from email_reporter import DailyEmailReporter, save_email_config
from shift_logger import CrateAuditRetryQueue, ShiftLogger


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    """Lightweight ReportLab PDF text extractor (supports ASCII85 + FlateDecode streams)."""
    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, flags=re.S):
        raw = m.group(1).strip()
        decoded = None
        for decoder in (
            lambda b: zlib.decompress(base64.a85decode(b, adobe=True)),
            lambda b: zlib.decompress(b),
            lambda b: b,
        ):
            try:
                decoded = decoder(raw).decode("latin-1", errors="ignore")
                break
            except Exception:
                continue
        if decoded:
            chunks.append(decoded)
    return "\n".join(chunks)


class TestPouchDetectionOffAndEmptyCrates(unittest.TestCase):
    def test_backward_compatible_migration_backs_up_db_and_leaves_old_rows_null(self):
        """Migrating an existing DB (with low_confidence but no pouches_counted) backs up first and leaves old rows NULL."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma_shifts.db")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_code TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    total_pouches INTEGER NOT NULL DEFAULT 0,
                    total_crates INTEGER NOT NULL DEFAULT 0,
                    pouch_green INTEGER NOT NULL DEFAULT 0,
                    pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0,
                    empty_trays INTEGER NOT NULL DEFAULT 0,
                    underfilled_alerts INTEGER NOT NULL DEFAULT 0,
                    overfilled_alerts INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT ''
                );
                CREATE TABLE crossing_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_id INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    class_name TEXT NOT NULL,
                    track_id INTEGER,
                    confidence REAL,
                    audit_status TEXT
                );
                CREATE TABLE crate_audits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_id INTEGER NOT NULL,
                    crate_seq INTEGER NOT NULL,
                    crate_code TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    crate_type TEXT NOT NULL,
                    pouch_count INTEGER NOT NULL DEFAULT 0,
                    expected_pouches INTEGER NOT NULL DEFAULT 22,
                    fill_status TEXT NOT NULL,
                    pouch_green INTEGER NOT NULL DEFAULT 0,
                    pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0,
                    track_id INTEGER,
                    confidence REAL,
                    low_confidence INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO shifts (shift_code, started_at, total_crates, total_pouches)
                    VALUES ('EXISTING-PROD-SHIFT', '2026-12-28T05:00:00', 2, 22);
                INSERT INTO crate_audits (shift_id, crate_seq, crate_code, timestamp, crate_type, pouch_count, expected_pouches, fill_status, low_confidence)
                    VALUES (1, 1, 'CRATE-0001', '2026-12-28T05:10:00', 'crate', 22, 22, 'FILLED', 0);
                INSERT INTO crate_audits (shift_id, crate_seq, crate_code, timestamp, crate_type, pouch_count, expected_pouches, fill_status, low_confidence)
                    VALUES (1, 2, 'CRATE-0002', '2026-12-28T05:12:00', 'crate', 0, 22, 'EMPTY', 0);
                """
            )
            conn.commit()
            conn.close()

            sl = ShiftLogger(db_path)

            # 1. Pre-migration backup created and readable with pre-migration schema
            backups = glob.glob(os.path.join(tmpdir, "backups", "milma_shifts_pre_migration_*.db"))
            self.assertEqual(len(backups), 1)
            bconn = sqlite3.connect(backups[0])
            bcols = {r[1] for r in bconn.execute("PRAGMA table_info(crate_audits)").fetchall()}
            bcount = bconn.execute("SELECT COUNT(*) FROM crate_audits").fetchone()[0]
            bconn.close()
            self.assertNotIn("pouches_counted", bcols)
            self.assertEqual(bcount, 2)

            # 2. Old rows preserved with pouches_counted = NULL (unknown)
            audits = sl.get_crate_audits()
            self.assertEqual(len(audits), 2)
            self.assertIsNone(audits[0]["pouches_counted"])
            self.assertIsNone(audits[1]["pouches_counted"])

            # 3. Re-opening migrated DB does not trigger another backup
            ShiftLogger(db_path)
            backups_after = glob.glob(os.path.join(tmpdir, "backups", "milma_shifts_pre_migration_*.db"))
            self.assertEqual(len(backups_after), 1)

    def test_counting_engine_marks_pouches_counted_false_when_detection_off(self):
        engine = CrateCountingEngine(expected_pouches=22, min_confirm_frames=1, min_confident_frames=2)
        # Crate 1 crosses with detect_pouches=False
        crate_before = [{"track_id": 1, "obj_name": "crate", "bbox": [100, 100, 300, 260], "center": (200, 180), "conf": 0.95}]
        crate_after = [{"track_id": 1, "obj_name": "crate", "bbox": [100, 350, 300, 510], "center": (200, 430), "conf": 0.95}]
        pouches = [{"obj_name": "pouch_orange", "bbox": [150, 150, 180, 200], "center": (165, 175), "conf": 0.9}]

        engine.process_frame(crate_before, pouches, line_y=300, now_time=1.0, detect_crates=True, detect_pouches=False)
        res = engine.process_frame(crate_after, pouches, line_y=300, now_time=1.1, detect_crates=True, detect_pouches=False)
        self.assertEqual(len(res["crossed_events"]), 1)
        ev = res["crossed_events"][0]
        self.assertFalse(ev["pouches_counted"])
        self.assertEqual(ev["pouch_count"], 0)
        self.assertEqual(ev["fill_status"], "NOT_COUNTED")
        self.assertFalse(ev["low_confidence"])

        # Crate 2 crosses >2s later (outside ID-switch dedup window) with detect_pouches=True and 0 pouches -> EMPTY
        crate2_before = [{"track_id": 2, "obj_name": "crate", "bbox": [100, 100, 300, 260], "center": (200, 180), "conf": 0.95}]
        crate2_after = [{"track_id": 2, "obj_name": "crate", "bbox": [100, 350, 300, 510], "center": (200, 430), "conf": 0.95}]
        engine.process_frame(crate2_before, [], line_y=300, now_time=5.0, detect_crates=True, detect_pouches=True)
        res2 = engine.process_frame(crate2_after, [], line_y=300, now_time=5.1, detect_crates=True, detect_pouches=True)
        self.assertEqual(len(res2["crossed_events"]), 1)
        ev2 = res2["crossed_events"][0]
        self.assertTrue(ev2["pouches_counted"])
        self.assertEqual(ev2["pouch_count"], 0)
        self.assertEqual(ev2["fill_status"], "EMPTY")

    def test_average_excludes_not_counted_and_reports_handle_not_counted_and_empty(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma.db")
            sl = ShiftLogger(db_path)

            # Crate 1: detection ON, 22 pouches -> FILLED
            c1 = sl.record_crate_audit("crate", 22, 0, 22, 0, track_id=1, confidence=0.95, expected_pouches=22, pouches_counted=True)
            # Crate 2: detection ON, 20 pouches -> UNDERFILLED
            c2 = sl.record_crate_audit("crate", 20, 0, 20, 0, track_id=2, confidence=0.95, expected_pouches=22, pouches_counted=True)
            # Crate 3: detection ON, 0 pouches -> EMPTY (NOT underfilled!)
            c3 = sl.record_crate_audit("crate", 0, 0, 0, 0, track_id=3, confidence=0.95, expected_pouches=22, pouches_counted=True)
            # Crate 4: detection OFF -> NOT_COUNTED (excluded from average, not empty, not underfilled!)
            c4 = sl.record_crate_audit("crate", 0, 0, 0, 0, track_id=4, confidence=0.95, expected_pouches=22, pouches_counted=False)

            self.assertEqual(c1["pouches_counted"], 1)
            self.assertEqual(c1["fill_status"], "FILLED")
            self.assertEqual(c2["fill_status"], "UNDERFILLED")
            self.assertEqual(c3["pouches_counted"], 1)
            self.assertEqual(c3["fill_status"], "EMPTY")
            self.assertEqual(c4["pouches_counted"], 0)
            self.assertEqual(c4["fill_status"], "NOT_COUNTED")

            # Active shift totals & average breakdown:
            # 3 counted crates (22 + 20 + 0 = 42 pouches -> avg = 14.0), 1 not_counted excluded (would be 10.5 if included!)
            sh = sl.get_active_shift()
            self.assertEqual(sh["total_crates"], 4)
            self.assertEqual(sh["total_pouches"], 42)
            self.assertEqual(sh["pouches_counted_crates"], 3)
            self.assertEqual(sh["pouches_in_counted_crates"], 42)
            self.assertEqual(sh["not_counted_crates"], 1)
            self.assertEqual(sh["empty_trays"], 1)
            self.assertEqual(sh["underfilled_alerts"], 1)

            # Single-shift CSV
            csv_single = sl.export_shift_csv(expected_pouches=22)
            rows_single = list(csv.reader(io.StringIO(csv_single)))
            summary_map = {r[0]: r[1] for r in rows_single if len(r) == 2}
            self.assertEqual(summary_map["Not Counted Crates (Pouch Detection Off)"], "1")
            self.assertEqual(summary_map["Empty Crates (0/22)"], "1")
            self.assertEqual(summary_map["Underfilled Crates (<22)"], "1")
            self.assertEqual(summary_map["Average Pouches per Crate (Counted Only)"], "14.0")
            # Check per-crate rows
            crate_rows = {r[0]: r for r in rows_single if r and r[0].startswith("CRATE-")}
            self.assertEqual(crate_rows["CRATE-0003"][3], "0")
            self.assertEqual(crate_rows["CRATE-0003"][5], "Empty")
            self.assertEqual(crate_rows["CRATE-0004"][3], "Not counted")
            self.assertEqual(crate_rows["CRATE-0004"][5], "Not counted")

            # Date-range CSV
            csv_range = sl.export_shift_csv(start_ts="2000-01-01T00:00:00", end_ts="2099-12-31T23:59:59", expected_pouches=22)
            self.assertIn("Not Counted Crates (Pouch Detection Off),1", csv_range)
            self.assertIn("Average Pouches per Crate (Counted Only),14.0", csv_range)
            self.assertIn("CRATE-0004", csv_range)
            self.assertIn("Not counted", csv_range)

            # All-shifts CSV
            csv_all = sl.export_shift_csv(scope="all")
            self.assertIn("Not Counted Crates", csv_all)
            self.assertIn("14.0", csv_all)

            # PDF report
            pdf_bytes = sl.export_shift_pdf(expected_pouches=22)
            self.assertTrue(pdf_bytes.startswith(b"%PDF"))
            pdf_text = _extract_pdf_text(pdf_bytes)
            self.assertIn("NOT COUNTED", pdf_text)
            self.assertIn("Not counted", pdf_text)
            self.assertIn("Empty", pdf_text)
            self.assertIn("14.0", pdf_text)

            # Email report (injected mock sender — never sends real email)
            cfg_path = os.path.join(tmpdir, "email_config.json")
            q_path = os.path.join(tmpdir, "pending_email.json")
            save_email_config(
                {
                    "enabled": True,
                    "smtp_host": "smtp.example.test",
                    "smtp_port": 587,
                    "smtp_user": "vision@example.test",
                    "smtp_password": "secret",
                    "from_addr": "vision@example.test",
                    "recipients": ["qa@example.test"],
                },
                cfg_path,
            )
            sent_msgs = []
            reporter = DailyEmailReporter(
                shift_logger=sl,
                config_path=cfg_path,
                queue_path=q_path,
                smtp_sender=lambda msg, cfg: sent_msgs.append(msg),
            )
            reporter.send_range_report_now(
                start_ts="2000-01-01T00:00:00",
                end_ts="2099-12-31T23:59:59",
                report_date="2026-12-28",
                expected_pouches=22,
            )
            self.assertEqual(len(sent_msgs), 1)
            plain_part = sent_msgs[0].get_body(preferencelist=("plain",)).get_content()
            html_part = sent_msgs[0].get_body(preferencelist=("html",)).get_content()
            self.assertIn("Not Counted (Off)    : 1", plain_part)
            self.assertIn("Empty Crates         : 1", plain_part)
            self.assertIn("Underfilled (<22)    : 1", plain_part)
            self.assertIn("Average / Crate      : 14.0 of 22", plain_part)
            self.assertIn("14.0 of 22", html_part)
            self.assertIn("Not Counted (Off)", html_part)

    def test_retry_queue_preserves_pouches_counted_false(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma.db")
            q_path = os.path.join(tmpdir, "pending_audits.json")
            sl = ShiftLogger(db_path)
            q = CrateAuditRetryQueue(q_path)
            q.enqueue(
                {
                    "crate_type": "crate",
                    "pouch_count": 0,
                    "pouch_green": 0,
                    "pouch_orange": 0,
                    "pouch_purple": 0,
                    "track_id": 7,
                    "confidence": 0.9,
                    "expected_pouches": 22,
                    "low_confidence": False,
                    "pouches_counted": False,
                },
                error_msg="simulated lock",
            )
            q_reloaded = CrateAuditRetryQueue(q_path)
            res = q_reloaded.flush(sl)
            self.assertTrue(res["ok"])
            self.assertEqual(res["flushed"], 1)
            audits = sl.get_crate_audits()
            self.assertEqual(len(audits), 1)
            self.assertEqual(audits[0]["pouches_counted"], 0)
            self.assertEqual(audits[0]["fill_status"], "NOT_COUNTED")

    def test_classify_crate_fill_not_counted_and_empty(self):
        self.assertEqual(classify_crate_fill(0, 22, pouches_counted=False), "NOT_COUNTED")
        self.assertEqual(classify_crate_fill(22, 22, pouches_counted=False), "NOT_COUNTED")
        self.assertEqual(classify_crate_fill(0, 22, pouches_counted=True), "EMPTY")
        self.assertEqual(classify_crate_fill(1, 22, pouches_counted=True), "UNDERFILLED")

    def test_pdf_audit_remark_wraps_within_column_width(self):
        """Audit Remark cells in PDF use ReportLab Paragraph flowables so long remarks wrap inside the column."""
        from reportlab.platypus import Paragraph, Table

        captured_tables = []
        orig_table_init = Table.__init__

        def _spy_init(self_tbl, data, *args, **kwargs):
            captured_tables.append((data, kwargs.get("colWidths")))
            return orig_table_init(self_tbl, data, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmpdir:
            sl = ShiftLogger(os.path.join(tmpdir, "milma.db"))
            sl.record_crate_audit("crate", 20, 0, 20, 0, track_id=1, confidence=0.9, expected_pouches=22, low_confidence=True, pouches_counted=True)
            sl.record_crate_audit("crate", 0, 0, 0, 0, track_id=2, confidence=0.9, expected_pouches=22, pouches_counted=False)
            sl.record_crate_audit("crate", 0, 0, 0, 0, track_id=3, confidence=0.9, expected_pouches=22, pouches_counted=True)

            from unittest import mock
            with mock.patch.object(Table, "__init__", _spy_init):
                pdf_bytes = sl.export_shift_pdf(expected_pouches=22)

            self.assertTrue(pdf_bytes.startswith(b"%PDF"))
            detail_tables = [t for t in captured_tables if t[0] and t[0][0] and t[0][0][0] == "Crate ID"]
            self.assertEqual(len(detail_tables), 1)
            data, col_widths = detail_tables[0]
            remark_col_w = col_widths[-1]
            self.assertGreaterEqual(remark_col_w, 130)  # >= ~46mm
            for row in data[1:]:
                remark_cell = row[-1]
                self.assertIsInstance(remark_cell, Paragraph)
                w_used, _ = remark_cell.wrap(remark_col_w - 8, 1000)
                self.assertLessEqual(w_used, remark_col_w - 8)


if __name__ == "__main__":
    unittest.main()
