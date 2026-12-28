#!/usr/bin/env python3
"""
Regression tests for pre-shipment production reliability fixes:
  1. BaumerStreamController reconnect grace window (no reconnect thrashing loop)
  2. BaumerCamera GVSPReceiver cleanup on mid-start_stream() failure
  3. Zero unclosed sqlite3.Connection ResourceWarnings in ShiftLogger & WhiteBalanceStore
  4. Concurrent CrateAuditRetryQueue.flush() serialization (no double-writes or dropped crates)
  5. SupervisorAuth lockout expiry under /api/status polling + monotonic lockout clock
  6. Concurrent _write_camera_config() atomic lock safety
  7. ShiftLogger.get_crate_audits(newest_first=True) returns newest crates
  8. Offline-safe templates/index.html and Pi/Tailscale setup script checks
"""

import gc
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

import numpy as np

os.environ["VISION_SKIP_RUNTIME"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as vision_app  # noqa: E402
import auth as vision_auth  # noqa: E402
import baumer_camera  # noqa: E402
from shift_logger import CrateAuditRetryQueue, ShiftLogger  # noqa: E402
from white_balance import WhiteBalanceStore  # noqa: E402


class _FakeCam:
    def __init__(self, script):
        self._script = list(script)
        self._idx = 0

    def get_frame(self, timeout=0.4):
        if self._idx < len(self._script):
            item = self._script[self._idx]
            self._idx += 1
            return item
        return None, None


class TestPreShipmentFixes(unittest.TestCase):
    def test_stream_controller_reconnect_gets_full_grace_window(self):
        """After a >=4s outage and reconnect, first timeout/incomplete must NOT immediately trigger needs_reconnect."""
        good_frame = np.full((24, 32, 3), 120, dtype=np.uint8)
        ctrl = vision_app.BaumerStreamController(standby_after_s=2.0, reconnect_after_s=4.0)
        process_fn = lambda f: (f, {"ok": True})
        standby_fn = lambda msg="": np.zeros((24, 32, 3), dtype=np.uint8)
        encode_fn = lambda f: b"JPEG"

        # Healthy frame at t=10.0
        ctrl.mark_connected(9.5)
        cam1 = _FakeCam([(good_frame, {"complete": True, "missing_packets": 0})])
        r1 = ctrl.step(cam1, 10.0, process_fn, standby_fn, encode_fn)
        self.assertEqual(r1["kind"], "new_frame")

        # Link drops for 10s, then camera reconnects at t=20.0
        ctrl.mark_disconnected()
        ctrl.mark_connected(20.0)

        # First call at t=20.4 times out, second at t=20.8 returns an incomplete frame:
        # Must stay on standby (no stale frame flash) AND must NOT kill the new connection yet.
        cam2 = _FakeCam([(None, None), (None, {"complete": False, "missing_packets": 3}), (None, None)])
        r2 = ctrl.step(cam2, 20.4, process_fn, standby_fn, encode_fn)
        self.assertEqual(r2["kind"], "standby")
        self.assertFalse(r2["needs_reconnect"])

        r3 = ctrl.step(cam2, 20.8, process_fn, standby_fn, encode_fn)
        self.assertEqual(r3["kind"], "standby")
        self.assertFalse(r3["needs_reconnect"])

        # Only after >= 4.0s since reconnect (t=24.1) should reconnect trigger
        r4 = ctrl.step(cam2, 24.1, process_fn, standby_fn, encode_fn)
        self.assertTrue(r4["needs_reconnect"])

    def test_baumer_start_stream_cleans_up_receiver_on_register_failure(self):
        """If GVCP register write fails after receiver.start(), receiver.stop()/close() must run."""
        cam = baumer_camera.BaumerCamera()
        fake_receiver = mock.MagicMock()
        fake_receiver.port = 50000

        fake_client = mock.MagicMock()
        # Fail on 3rd register write inside start_stream()
        fake_client.write_reg.side_effect = [None, None, RuntimeError("GVCP timeout")]
        cam.client = fake_client

        with mock.patch.object(baumer_camera.gv, "GVSPReceiver", return_value=fake_receiver), \
             mock.patch.object(cam, "get_effective_host_ip", return_value="169.254.1.10"):
            with self.assertRaises(RuntimeError):
                cam.start_stream()

        fake_receiver.start.assert_called_once()
        fake_receiver.stop.assert_called_once()
        fake_receiver.close.assert_called_once()
        self.assertIsNone(cam.receiver)
        self.assertFalse(cam.is_streaming)

        # Also verify stop_stream() cleans up an orphaned receiver even if is_streaming is False
        orphan = mock.MagicMock()
        cam.receiver = orphan
        cam.is_streaming = False
        cam.stop_stream()
        orphan.stop.assert_called_once()
        orphan.close.assert_called_once()
        self.assertIsNone(cam.receiver)

    def test_sqlite_connections_always_closed_zero_resource_warnings(self):
        """ShiftLogger and WhiteBalanceStore must close every SQLite connection cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "test.db")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                sl = ShiftLogger(db_path=db_path)
                sl.get_active_shift()
                sl.record_crate_audit("crate", 20, 10, 5, 5, track_id=1, confidence=0.95)
                sl.get_last_crate_audit()
                sl.get_crate_audits(limit=10, newest_first=True)
                sl.get_recent_shifts(limit=5)
                sl.export_shift_csv(scope="single")
                sl.export_shift_csv(scope="all")
                sl.start_new_shift(notes="handover")
                sl.reset_all_data()

                wb = WhiteBalanceStore(db_path=db_path)
                prof = wb.save_profile("Test LED", 1.2, 1.0, 1.4, exposure_ms=20.0)
                wb.list_profiles()
                wb.get_profile(prof["id"])
                wb.update_state(mode="LOCKED", active_profile_id=prof["id"])
                wb.get_state()
                wb.delete_profile(prof["id"])
                gc.collect()

            db_warnings = [w for w in caught if "unclosed database" in str(w.message)]
            self.assertEqual(db_warnings, [], f"Leaked SQLite connections: {db_warnings}")

    def test_retry_queue_concurrent_flush_no_duplicates_or_drops(self):
        """Concurrent flush() calls must serialize so each queued crate is written exactly once."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "shifts.db")
            q_path = os.path.join(tmp, "pending.json")
            sl = ShiftLogger(db_path=db_path)
            rq = CrateAuditRetryQueue(queue_path=q_path)

            for tid in (101, 102):
                rq.enqueue({
                    "crate_type": "crate",
                    "pouch_count": 20,
                    "pouch_green": 10,
                    "pouch_orange": 5,
                    "pouch_purple": 5,
                    "track_id": tid,
                    "confidence": 0.9,
                    "expected_pouches": 20,
                    "low_confidence": False,
                }, error_msg="disk busy")

            real_record = sl.record_crate_audit
            call_tids = []
            call_lock = threading.Lock()

            def slow_record(*args, **kwargs):
                time.sleep(0.08)
                with call_lock:
                    call_tids.append(kwargs.get("track_id"))
                return real_record(*args, **kwargs)

            sl.record_crate_audit = slow_record

            threads = [threading.Thread(target=rq.flush, args=(sl,)) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)

            self.assertEqual(call_tids, [101, 102])
            self.assertEqual(rq.get_status()["pending_count"], 0)
            audits = sl.get_crate_audits(limit=10)
            self.assertEqual([a["track_id"] for a in audits], [101, 102])

    def test_auth_lockout_expiry_with_status_polling_does_not_escalate_on_single_typo(self):
        """Polling get_lockout_remaining() after lockout expiry must reset failures cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            clock = [1000.0]
            auth = vision_auth.SupervisorAuthManager(
                auth_path=os.path.join(tmp, "auth.json"),
                secret_path=os.path.join(tmp, "secret.key"),
                time_fn=lambda: clock[0],
            )
            auth.set_pin("098765")
            ip = "192.168.1.50"

            # 5 failures trigger tier-1 60s lockout
            for i in range(4):
                st, _ = auth.verify_and_record_attempt("111111", ip)
                self.assertEqual(st, "INVALID")
            st, rem = auth.verify_and_record_attempt("111111", ip)
            self.assertEqual(st, "LOCKED_OUT")
            self.assertEqual(rem, 60)

            # Advance past 60s lockout and simulate /api/status polling get_lockout_remaining()
            clock[0] += 61.0
            self.assertEqual(auth.get_lockout_remaining(ip), 0)

            # A single typo MUST return INVALID (NOT immediately escalate to 300s lockout)
            st, rem = auth.verify_and_record_attempt("222222", ip)
            self.assertEqual(st, "INVALID")
            self.assertEqual(rem, 0)

            # 4 more typos (total 5) now escalate to tier-2 300s lockout
            for _ in range(3):
                st, _ = auth.verify_and_record_attempt("222222", ip)
                self.assertEqual(st, "INVALID")
            st, rem = auth.verify_and_record_attempt("222222", ip)
            self.assertEqual(st, "LOCKED_OUT")
            self.assertEqual(rem, 300)

    def test_auth_default_uses_monotonic_clock_for_lockouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = vision_auth.SupervisorAuthManager(
                auth_path=os.path.join(tmp, "auth.json"),
                secret_path=os.path.join(tmp, "secret.key"),
            )
            self.assertIs(auth._mono, time.monotonic)
            self.assertIs(auth._time, time.time)

    def test_concurrent_camera_config_writes_are_atomic_and_thread_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "camera_config.json")
            orig_path = vision_app.CAMERA_CONFIG_PATH
            vision_app.CAMERA_CONFIG_PATH = cfg_path
            try:
                errors = []

                def writer(idx):
                    try:
                        for step in range(5):
                            vision_app._write_camera_config({f"k_{idx}": step})
                    except Exception as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=writer, args=(i,)) for i in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=5.0)

                self.assertEqual(errors, [])
                with open(cfg_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for i in range(6):
                    self.assertEqual(data.get(f"k_{i}"), 4)
                leftovers = [fn for fn in os.listdir(tmp) if ".tmp." in fn]
                self.assertEqual(leftovers, [])
            finally:
                vision_app.CAMERA_CONFIG_PATH = orig_path

    def test_get_crate_audits_newest_first_returns_latest_crates(self):
        with tempfile.TemporaryDirectory() as tmp:
            sl = ShiftLogger(db_path=os.path.join(tmp, "shifts.db"))
            for i in range(55):
                sl.record_crate_audit("crate", 20, 10, 5, 5, track_id=i + 1, confidence=0.9)
            latest = sl.get_crate_audits(limit=50, newest_first=True)
            self.assertEqual(len(latest), 50)
            self.assertEqual(latest[0]["crate_code"], "CRATE-0055")
            self.assertEqual(latest[-1]["crate_code"], "CRATE-0006")

    def test_offline_template_and_setup_scripts_production_defaults(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "templates", "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("fonts.gstatic.com", html)

        with open(os.path.join(root, "setup_pi5.sh"), "r", encoding="utf-8") as f:
            setup_sh = f.read()
        self.assertIn('Environment="CAMERA_SOURCE=baumer"', setup_sh)
        self.assertIn("connection.autoconnect-priority 10", setup_sh)

        with open(os.path.join(root, "scripts", "setup_tailscale.sh"), "r", encoding="utf-8") as f:
            ts_sh = f.read()
        self.assertIn("5353", ts_sh)
        self.assertIn("who -m", ts_sh)

    def test_export_shift_pdf_caps_detail_rows_on_large_shift(self):
        """Large shifts (e.g. >500 crates) must cap the PDF table rows cleanly while keeping full CSV."""
        with tempfile.TemporaryDirectory() as tmp:
            sl = ShiftLogger(db_path=os.path.join(tmp, "shifts.db"))
            # Insert 80 crates quickly using a single batch transaction
            with sl._db() as conn:
                sid = sl.active_shift_id
                rows = [
                    (sid, i, f"CRATE-{i:04d}", "2026-12-24T13:00:00", "crate", 22, 22, "FILLED", 0, 22, 0, i, 88.0, 0)
                    for i in range(1, 81)
                ]
                conn.executemany(
                    """
                    INSERT INTO crate_audits (
                        shift_id, crate_seq, crate_code, timestamp, crate_type,
                        pouch_count, expected_pouches, fill_status,
                        pouch_green, pouch_orange, pouch_purple,
                        track_id, confidence, low_confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.execute("UPDATE shifts SET total_crates = 80, total_pouches = 1760, pouch_orange = 1760 WHERE id = ?", (sid,))
                conn.commit()

            pdf_capped = sl.export_shift_pdf(max_detail_rows=20, expected_pouches=22)
            pdf_full = sl.export_shift_pdf(max_detail_rows=500, expected_pouches=22)
            self.assertTrue(pdf_capped.startswith(b"%PDF-"))
            self.assertTrue(pdf_full.startswith(b"%PDF-"))
            # Capped PDF must be strictly smaller than the full 80-row PDF
            self.assertLess(len(pdf_capped), len(pdf_full))
            # CSV still contains all 80 crate rows
            csv_txt = sl.export_shift_csv(expected_pouches=22)
            self.assertIn("CRATE-0001", csv_txt)
            self.assertIn("CRATE-0080", csv_txt)

    def test_date_time_range_export_csv_and_pdf_across_shifts(self):
        """Date + time range filter spans multiple shifts accurately and validates bounds."""
        from shift_logger import parse_export_range

        # Bound parsing: date-only, minute precision, seconds, and invalid/inverted
        self.assertEqual(
            parse_export_range("2026-12-24", "2026-12-28"),
            ("2026-12-24T00:00:00", "2026-12-28T23:59:59"),
        )
        self.assertEqual(
            parse_export_range("2026-12-24T08:30", "2026-12-24T14:15"),
            ("2026-12-24T08:30:00", "2026-12-24T14:15:59"),
        )
        with self.assertRaises(ValueError):
            parse_export_range("2026-12-28T10:00", "2026-12-24T10:00")
        with self.assertRaises(ValueError):
            parse_export_range("not-a-date", "2026-12-28")

        with tempfile.TemporaryDirectory() as tmp:
            sl = ShiftLogger(db_path=os.path.join(tmp, "shifts.db"))
            sid1 = sl.active_shift_id
            # Insert 2 crates in Shift 1: 08:00 (out of range) and 12:15 (in range)
            with sl._db() as conn:
                conn.executemany(
                    """
                    INSERT INTO crate_audits (
                        shift_id, crate_seq, crate_code, timestamp, crate_type,
                        pouch_count, expected_pouches, fill_status,
                        pouch_green, pouch_orange, pouch_purple,
                        track_id, confidence, low_confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (sid1, 1, "CRATE-0001", "2026-12-24T08:00:00", "crate", 22, 22, "FILLED", 0, 22, 0, 1, 88.0, 0),
                        (sid1, 2, "CRATE-0002", "2026-12-24T12:15:30", "crate", 22, 22, "FILLED", 0, 22, 0, 2, 87.0, 0),
                    ],
                )
                conn.commit()

            # Start Shift 2 and add 2 crates: 14:30 (in range) and 19:00 (out of range)
            sl.start_new_shift()
            sid2 = sl.active_shift_id
            with sl._db() as conn:
                conn.executemany(
                    """
                    INSERT INTO crate_audits (
                        shift_id, crate_seq, crate_code, timestamp, crate_type,
                        pouch_count, expected_pouches, fill_status,
                        pouch_green, pouch_orange, pouch_purple,
                        track_id, confidence, low_confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (sid2, 1, "CRATE-0001", "2026-12-24T14:30:10", "crate", 20, 22, "UNDERFILLED", 20, 0, 0, 3, 86.0, 0),
                        (sid2, 2, "CRATE-0002", "2026-12-24T19:00:00", "crate", 22, 22, "FILLED", 0, 0, 22, 4, 89.0, 0),
                    ],
                )
                conn.commit()

            start_ts, end_ts = parse_export_range("2026-12-24T10:00", "2026-12-24T15:00")
            csv_txt = sl.export_shift_csv(start_ts=start_ts, end_ts=end_ts, expected_pouches=22)
            self.assertIn("DATE/TIME RANGE", csv_txt)
            self.assertIn("Total Crates Audited,2", csv_txt)
            self.assertIn("Total Pouches Across Crates,42", csv_txt)
            self.assertIn("2026-12-24 12:15:30", csv_txt)
            self.assertIn("2026-12-24 14:30:10", csv_txt)
            self.assertNotIn("2026-12-24 08:00:00", csv_txt)
            self.assertNotIn("2026-12-24 19:00:00", csv_txt)

            pdf_bytes = sl.export_shift_pdf(start_ts=start_ts, end_ts=end_ts, expected_pouches=22)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
            self.assertGreater(len(pdf_bytes), 2000)

    def test_daily_5am_auto_shift_rollover_logic_and_app_hook(self):
        """Daily 05:00 AM shift reset handles live crossing, overnight power-off, and no double-rotation."""
        from datetime import datetime
        from shift_logger import (
            latest_daily_reset_boundary,
            next_daily_reset_time,
            parse_daily_reset_time,
            should_auto_rotate_shift,
        )

        self.assertEqual(parse_daily_reset_time("05:00"), (5, 0))
        self.assertIsNone(parse_daily_reset_time("off"))
        with self.assertRaises(ValueError):
            parse_daily_reset_time("25:99")

        # 04:59:59 -> latest boundary was yesterday 05:00, next is today 05:00
        t_before = datetime(2026, 12, 28, 4, 59, 59)
        self.assertEqual(latest_daily_reset_boundary(t_before, 5, 0), datetime(2026, 12, 27, 5, 0, 0))
        self.assertEqual(next_daily_reset_time(t_before, 5, 0), datetime(2026, 12, 28, 5, 0, 0))
        self.assertFalse(should_auto_rotate_shift("2026-12-27T05:00:02", t_before))
        self.assertFalse(should_auto_rotate_shift("2026-12-28T03:00:00", t_before))

        # 05:00:00 -> latest boundary is today 05:00, next is tomorrow 05:00
        t_at = datetime(2026, 12, 28, 5, 0, 0)
        self.assertEqual(latest_daily_reset_boundary(t_at, 5, 0), datetime(2026, 12, 28, 5, 0, 0))
        self.assertEqual(next_daily_reset_time(t_at, 5, 0), datetime(2026, 12, 29, 5, 0, 0))
        # Shift started yesterday or at 03:00 today -> MUST rotate
        self.assertTrue(should_auto_rotate_shift("2026-12-27T05:00:02", t_at))
        self.assertTrue(should_auto_rotate_shift("2026-12-28T03:00:00", t_at))
        # Overnight power-off: started yesterday 23:30, Pi boots today 06:15 -> MUST rotate
        self.assertTrue(should_auto_rotate_shift("2026-12-27T23:30:00", datetime(2026, 12, 28, 6, 15, 0)))
        # Already rotated today at 05:00:01 -> must NOT rotate again today
        self.assertFalse(should_auto_rotate_shift("2026-12-28T05:00:01", datetime(2026, 12, 28, 5, 0, 30)))
        self.assertFalse(should_auto_rotate_shift("2026-12-28T05:00:01", datetime(2026, 12, 28, 14, 0, 0)))

        # End-to-end app.check_and_apply_daily_shift_reset test (idempotent: rotates once, not twice)
        from email_reporter import DailyEmailReporter

        with tempfile.TemporaryDirectory() as tmp:
            orig_sl = vision_app.shift_logger
            orig_emailer = vision_app.daily_email_reporter
            orig_shift = dict(vision_app._last_committed_shift)
            orig_crate = vision_app._last_committed_crate
            try:
                test_sl = ShiftLogger(db_path=os.path.join(tmp, "auto_reset.db"))
                test_emailer = DailyEmailReporter(
                    shift_logger=test_sl,
                    config_path=os.path.join(tmp, "email_config.json"),
                    queue_path=os.path.join(tmp, "pending_email_reports.json"),
                )
                # Backdate shift 1 to yesterday 05:00:05
                with test_sl._db() as conn:
                    conn.execute(
                        "UPDATE shifts SET started_at = ? WHERE id = ?",
                        ("2026-12-27T05:00:05", test_sl.active_shift_id),
                    )
                    conn.commit()
                vision_app.shift_logger = test_sl
                vision_app.daily_email_reporter = test_emailer
                vision_app.reconcile_totals_from_db()

                # Before 05:00 today -> no rotation; first run after upgrade only evaluates latest completed day (Dec 26)
                self.assertIsNone(vision_app.check_and_apply_daily_shift_reset(now=datetime(2026, 12, 28, 4, 59, 0)))
                self.assertEqual(test_sl.active_shift_id, 1)

                # At 05:00:01 today -> rotates to shift 2, and separate report pass queues 2026-12-27 once
                rotated = vision_app.check_and_apply_daily_shift_reset(now=datetime(2026, 12, 28, 5, 0, 1))
                self.assertIsNotNone(rotated)
                self.assertEqual(rotated["id"], 2)
                self.assertEqual(test_sl.active_shift_id, 2)
                queued = vision_app.check_and_enqueue_daily_reports(now=datetime(2026, 12, 28, 5, 0, 1))
                self.assertEqual([j["report_date"] for j in queued], ["2026-12-27"])
                self.assertEqual(test_emailer.get_public_status()["pending_count"], 1)

                # Calling again right after (or later same day) -> does NOT double-rotate or double-queue!
                self.assertIsNone(vision_app.check_and_apply_daily_shift_reset(now=datetime(2026, 12, 28, 5, 5, 0)))
                self.assertEqual(vision_app.check_and_enqueue_daily_reports(now=datetime(2026, 12, 28, 5, 5, 0)), [])
                self.assertEqual(test_sl.active_shift_id, 2)
                self.assertEqual(test_emailer.get_public_status()["pending_count"], 1)

                # Issue 3: Manual reset at 05:00:05 followed by worker pass at 05:00:12 still queues the day's report ONCE
                # and does NOT double-rotate the shift!
                with test_sl._db() as conn:
                    conn.execute(
                        "UPDATE shifts SET started_at = ? WHERE id = ?",
                        ("2026-12-29T05:00:05", test_sl.active_shift_id),
                    )
                    conn.commit()
                vision_app.reconcile_totals_from_db()
                before_shift_id = test_sl.active_shift_id
                vision_app.run_daily_rollover_pass(now=datetime(2026, 12, 29, 5, 0, 12))
                self.assertEqual(test_sl.active_shift_id, before_shift_id)  # No duplicate rotation
                pending_dates = [j["report_date"] for j in test_emailer._state["pending"]]
                self.assertEqual(pending_dates, ["2026-12-27", "2026-12-28"])
                # Second worker pass at 05:00:27 does not duplicate 2026-12-28
                vision_app.run_daily_rollover_pass(now=datetime(2026, 12, 29, 5, 0, 27))
                self.assertEqual([j["report_date"] for j in test_emailer._state["pending"]], ["2026-12-27", "2026-12-28"])

                # AUTO_SHIFT_RESET_TIME=off disables both rotation and report queueing
                orig_hm = vision_app._AUTO_SHIFT_RESET_HM
                try:
                    vision_app._AUTO_SHIFT_RESET_HM = None
                    self.assertIsNone(vision_app.check_and_apply_daily_shift_reset(now=datetime(2026, 12, 30, 5, 0, 10)))
                    self.assertEqual(vision_app.check_and_enqueue_daily_reports(now=datetime(2026, 12, 30, 5, 0, 10)), [])
                finally:
                    vision_app._AUTO_SHIFT_RESET_HM = orig_hm

                # Verify daily_shift_rollover_worker exits cleanly on _shutdown_event without NameError
                vision_app._shutdown_event.set()
                try:
                    vision_app.daily_shift_rollover_worker()
                finally:
                    vision_app._shutdown_event.clear()
            finally:
                vision_app.shift_logger = orig_sl
                vision_app.daily_email_reporter = orig_emailer
                with vision_app._committed_state_lock:
                    vision_app._last_committed_shift = orig_shift
                    vision_app._last_committed_crate = orig_crate

    def test_rollover_pass_isolates_rotation_and_queueing_failures(self):
        """
        Issue 1 (rollover isolation):
          - If shift rotation raises (e.g. sqlite 'database is locked'), the report is STILL
            queued and sent in the same pass, and rotation succeeds on the next pass.
          - If report queueing raises, an already-pending email is STILL sent in the same pass.
        """
        from datetime import datetime
        import sqlite3
        from unittest import mock
        import email_reporter as er

        with tempfile.TemporaryDirectory() as tmp:
            orig_sl = vision_app.shift_logger
            orig_emailer = vision_app.daily_email_reporter
            orig_shift = dict(vision_app._last_committed_shift)
            orig_crate = vision_app._last_committed_crate
            try:
                test_sl = ShiftLogger(db_path=os.path.join(tmp, "iso.db"))
                cfg_path = os.path.join(tmp, "email_config.json")
                q_path = os.path.join(tmp, "pending_email_reports.json")
                er.save_email_config(
                    {
                        "enabled": True,
                        "smtp_host": "smtp.example.com",
                        "smtp_port": 587,
                        "smtp_user": "vision@example.com",
                        "smtp_password": "secret",
                        "from_addr": "vision@example.com",
                        "recipients": ["ops@example.com"],
                    },
                    config_path=cfg_path,
                )
                sent = []
                test_emailer = er.DailyEmailReporter(
                    shift_logger=test_sl,
                    config_path=cfg_path,
                    queue_path=q_path,
                    smtp_sender=lambda msg, cfg: sent.append(msg),
                )

                # Backdate shift 1 to yesterday so 05:00 rotation is due
                with test_sl._db() as conn:
                    conn.execute(
                        "UPDATE shifts SET started_at = ? WHERE id = ?",
                        ("2026-12-27T05:00:05", test_sl.active_shift_id),
                    )
                    conn.commit()
                vision_app.shift_logger = test_sl
                vision_app.daily_email_reporter = test_emailer
                vision_app.reconcile_totals_from_db()

                # Case A: Rotation raises OperationalError -> report is STILL queued & sent in same pass
                t_pass1 = datetime(2026, 12, 28, 5, 0, 10)
                with mock.patch.object(
                    vision_app,
                    "_rotate_to_new_shift_locked",
                    side_effect=sqlite3.OperationalError("database is locked"),
                ):
                    with self.assertLogs(level="ERROR") as cm:
                        vision_app.run_daily_rollover_pass(now=t_pass1)
                self.assertTrue(any("rotation step failed" in m.lower() for m in cm.output))
                self.assertEqual(test_sl.active_shift_id, 1)  # Rotation failed as simulated
                self.assertEqual(len(sent), 1)                # Report STILL queued & sent!
                self.assertIn("2026-12-27", sent[0]["Subject"])

                # Next 15s pass (DB lock cleared): rotation now succeeds, email is NOT sent a second time
                vision_app.run_daily_rollover_pass(now=datetime(2026, 12, 28, 5, 0, 25))
                self.assertEqual(test_sl.active_shift_id, 2)
                self.assertEqual(len(sent), 1)

                # Case B: Queueing raises -> an already-pending email is STILL sent in the same pass
                test_emailer.enqueue_daily_report(boundary_dt=datetime(2026, 12, 29, 5, 0, 0))
                with mock.patch.object(
                    vision_app,
                    "check_and_enqueue_daily_reports",
                    side_effect=RuntimeError("simulated queue lookup failure"),
                ):
                    with self.assertLogs(level="ERROR") as cm2:
                        vision_app.run_daily_rollover_pass(now=datetime(2026, 12, 29, 5, 0, 10))
                self.assertTrue(any("queueing step failed" in m.lower() for m in cm2.output))
                self.assertEqual(len(sent), 2)
                self.assertIn("2026-12-28", sent[1]["Subject"])
            finally:
                vision_app.shift_logger = orig_sl
                vision_app.daily_email_reporter = orig_emailer
                with vision_app._committed_state_lock:
                    vision_app._last_committed_shift = orig_shift
                    vision_app._last_committed_crate = orig_crate


if __name__ == "__main__":
    unittest.main()
