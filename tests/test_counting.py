#!/usr/bin/env python3
"""
Unit Tests for Pure Per-Crate Pouch Counting Engine (counting.py)
=================================================================
Run with: python3 -m unittest tests/test_counting.py -v
"""

import glob
import os
import sqlite3
import tempfile
import unittest

from counting import (
    CrateCountingEngine,
    assign_pouches_to_crates,
    bbox_iou,
    classify_crate_fill,
    compute_confirmed_peak_counts,
    compute_mode_counts,
    format_crate_verdict,
)
from shift_logger import CrateAuditRetryQueue, ShiftLogger
from white_balance import WhiteBalanceStore


def _crate(tid: int, x1: float, y1: float, x2: float, y2: float, conf: float = 0.92):
    return {
        "track_id": tid,
        "obj_name": "crate",
        "bbox": (x1, y1, x2, y2),
        "center": ((x1 + x2) / 2.0, (y1 + y2) / 2.0),
        "conf": conf,
    }


def _pouches_in_box(x1: float, y1: float, x2: float, y2: float, n: int, cls_name: str = "pouch_orange"):
    """Generate `n` neatly tiled pouch detections strictly inside [x1, y1, x2, y2]."""
    out = []
    cols = 5
    rows = max(1, (n + cols - 1) // cols)
    w = (x2 - x1) / cols
    h = (y2 - y1) / rows
    for i in range(n):
        r, c = divmod(i, cols)
        px1 = x1 + c * w + 2
        py1 = y1 + r * h + 2
        px2 = x1 + (c + 1) * w - 2
        py2 = y1 + (r + 1) * h - 2
        out.append({
            "obj_name": cls_name,
            "bbox": (px1, py1, px2, py2),
            "center": ((px1 + px2) / 2.0, (py1 + py2) / 2.0),
            "conf": 0.85,
        })
    return out


class TestCrateCountingEngine(unittest.TestCase):
    def test_1_to_17_pouches_never_stale_status(self):
        """Issue 3: Every count from 0..25 maps deterministically, including 1..17."""
        for count in range(1, 18):
            self.assertEqual(classify_crate_fill(count, 20), "UNDERFILLED")
            text, css = format_crate_verdict(count, 20, crate_code="CRATE-0001")
            self.assertIn("UNDERFILLED", text)
            self.assertIn(f"{count}/20", text)
            self.assertEqual(css, "badge-fail")

        self.assertEqual(classify_crate_fill(0, 20), "EMPTY")
        self.assertEqual(classify_crate_fill(20, 20), "FILLED")
        self.assertEqual(classify_crate_fill(21, 20), "OVERFILLED")

        # End-to-end crossing with 7 pouches must update badge immediately (not stay stale)
        eng = CrateCountingEngine(expected_pouches=20)
        line_y = 500.0
        for step, y in enumerate([360, 420, 470, 520]):
            c = _crate(1, 100, y - 80, 400, y + 80)
            ps = _pouches_in_box(100, y - 80, 400, y + 80, 7, "pouch_green")
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(step))

        self.assertEqual(eng.total_counted_crates, 1)
        self.assertIn("UNDERFILLED 7/20", res["last_audit_status"])
        self.assertEqual(res["last_audit_class"], "badge-fail")

    def test_two_crates_in_view_20_each_both_pass_no_overfilled(self):
        """Issue 4: Two crates in view with 20 pouches each never report OVERFILLED."""
        eng = CrateCountingEngine(expected_pouches=20)
        line_y = 500.0
        crossed_all = []

        # Crate 1 leads (y: 350 -> 550), Crate 2 trails behind (y: 120 -> 320 -> 550)
        trajectory = [
            (350, 120),
            (410, 180),
            (470, 240),
            (530, 300),  # Crate 1 crosses
            (600, 380),
            (670, 460),
            (740, 530),  # Crate 2 crosses
        ]
        for t, (y1, y2) in enumerate(trajectory):
            c1 = _crate(10, 100, y1 - 80, 420, y1 + 80)
            c2 = _crate(11, 100, y2 - 80, 420, y2 + 80)
            p1 = _pouches_in_box(100, y1 - 80, 420, y1 + 80, 20, "pouch_orange")
            p2 = _pouches_in_box(100, y2 - 80, 420, y2 + 80, 20, "pouch_green")
            res = eng.process_frame([c1, c2], p1 + p2, line_y=line_y, now_time=float(t))
            crossed_all.extend(res["crossed_events"])
            # Approaching crate must report 20 (never 40!) when an uncrossed crate is in view
            if res["approaching_crate_pouches"] is not None:
                self.assertEqual(res["approaching_crate_pouches"], 20)
            self.assertNotIn("OVERFILLED", res["last_audit_status"])
            self.assertEqual(res["loose_pouches_in_view"], 0)

        self.assertEqual(len(crossed_all), 2)
        self.assertEqual([e["fill_status"] for e in crossed_all], ["FILLED", "FILLED"])
        self.assertEqual([e["pouch_count"] for e in crossed_all], [20, 20])
        self.assertEqual(eng.total_counted_crates, 2)
        self.assertEqual(eng.total_counted_pouches, 40)

        # When no crates are in view, approaching_crate_pouches is None ("—")
        empty_res = eng.process_frame([], [], line_y=line_y, now_time=20.0)
        self.assertIsNone(empty_res["approaching_crate_pouches"])

    def test_one_frame_false_positive_spike_ignored_by_mode(self):
        """Issue 5: History (20, 20, 21, 20, 20) logs mode 20, not peak 21."""
        self.assertEqual(
            compute_mode_counts([
                (20, 0, 20, 0),
                (20, 0, 20, 0),
                (21, 0, 21, 0),
                (20, 0, 20, 0),
                (20, 0, 20, 0),
            ]),
            (20, 0, 20, 0),
        )

        # Tie-breaking goes to most recent value
        self.assertEqual(
            compute_mode_counts([(19, 19, 0, 0), (20, 20, 0, 0)]),
            (20, 20, 0, 0),
        )

        eng = CrateCountingEngine(expected_pouches=20)
        line_y = 500.0
        counts_per_frame = [(340, 20), (390, 20), (440, 21), (480, 20), (525, 20)]
        crossed = []
        for t, (y, n) in enumerate(counts_per_frame):
            c = _crate(5, 100, y - 80, 420, y + 80)
            ps = _pouches_in_box(100, y - 80, 420, y + 80, n, "pouch_orange")
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(t))
            crossed.extend(res["crossed_events"])

        self.assertEqual(len(crossed), 1)
        self.assertEqual(crossed[0]["pouch_count"], 20)
        self.assertEqual(crossed[0]["pouch_orange"], 20)
        self.assertFalse(crossed[0]["low_confidence"])
        self.assertEqual(eng.total_counted_pouches, 20)

    def test_boundary_pouch_between_touching_crates_counted_once(self):
        """Issue 5: A pouch near the seam of two touching crates is assigned to at most ONE crate."""
        c1 = _crate(1, 100, 100, 400, 300)
        c2 = _crate(2, 100, 300, 400, 500)  # Touches c1 along y=300
        # Pouch centred at y=299 with larger overlap in c1 (y: 270..310 -> 30px in c1, 10px in c2)
        boundary_pouch = {
            "obj_name": "pouch_purple",
            "bbox": (220, 270, 280, 310),
            "center": (250, 299),
            "conf": 0.9,
        }
        # Loose pouch completely outside both crates
        loose_pouch = {
            "obj_name": "pouch_green",
            "bbox": (600, 120, 660, 180),
            "center": (630, 150),
            "conf": 0.88,
        }

        assigned, loose = assign_pouches_to_crates([boundary_pouch, loose_pouch], [c1, c2], margin_ratio=0.02)
        self.assertEqual(len(assigned[0]), 1)
        self.assertEqual(len(assigned[1]), 0)
        self.assertEqual(len(loose), 1)
        self.assertEqual(len(assigned[0]) + len(assigned[1]), 1)

    def test_fewer_than_3_frames_logged_with_low_confidence(self):
        """Issue 5: Fast crate seen in only 2 frames is still logged with low_confidence=True."""
        eng = CrateCountingEngine(expected_pouches=20, min_confident_frames=3)
        line_y = 500.0
        c_a = _crate(77, 100, 380, 400, 520)  # center y=450
        c_b = _crate(77, 100, 460, 400, 600)  # center y=530 -> crosses on 2nd frame
        ps_a = _pouches_in_box(100, 380, 400, 520, 19, "pouch_purple")
        ps_b = _pouches_in_box(100, 460, 400, 600, 19, "pouch_purple")

        eng.process_frame([c_a], ps_a, line_y=line_y, now_time=1.0)
        res = eng.process_frame([c_b], ps_b, line_y=line_y, now_time=1.1)

        self.assertEqual(len(res["crossed_events"]), 1)
        ev = res["crossed_events"][0]
        self.assertTrue(ev["low_confidence"])
        self.assertEqual(ev["observed_frames"], 2)
        self.assertEqual(ev["pouch_count"], 19)
        self.assertEqual(eng.total_counted_crates, 1)

    def test_crossing_both_directions_and_jitter_counted_once(self):
        """Issue 5: Crossing up->down, down->up, and jittering across line_y counts exactly once."""
        eng = CrateCountingEngine(expected_pouches=20)
        line_y = 500.0
        # Forward crate jitters back and forth across 500
        ys = [460, 495, 505, 498, 504, 499, 510, 540]
        total_events = 0
        for i, y in enumerate(ys):
            c = _crate(30, 100, y - 80, 400, y + 80)
            ps = _pouches_in_box(100, y - 80, 400, y + 80, 20)
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(i) * 0.1)
            total_events += len(res["crossed_events"])

        # Reverse direction crate (down -> up)
        rev_ys = [550, 515, 490, 502, 485]
        for i, y in enumerate(rev_ys):
            c = _crate(31, 100, y - 80, 400, y + 80)
            ps = _pouches_in_box(100, y - 80, 400, y + 80, 20)
            res = eng.process_frame([c], ps, line_y=line_y, now_time=5.0 + float(i) * 0.1)
            total_events += len(res["crossed_events"])

        self.assertEqual(total_events, 2)
        self.assertEqual(eng.total_counted_crates, 2)

    def test_stationary_crate_on_tripwire_120s_with_jitter_counted_once(self):
        """Addition 1: Pruning by LAST-SEEN time ensures a stopped crate on the line for 120s is never recounted."""
        eng = CrateCountingEngine(expected_pouches=20, prune_after_s=60.0)
        line_y = 500.0
        total_events = 0

        # Approach and cross at t=0..3s
        for t, y in [(0.0, 440), (1.0, 470), (2.0, 495), (3.0, 502)]:
            c = _crate(99, 100, y - 80, 400, y + 80)
            ps = _pouches_in_box(100, y - 80, 400, y + 80, 20)
            res = eng.process_frame([c], ps, line_y=line_y, now_time=t)
            total_events += len(res["crossed_events"])

        self.assertEqual(total_events, 1)

        # Conveyor stops: crate sits right on line_y for 120 seconds with ±3px jitter
        for sec in range(4, 125):
            y_jitter = 500 + (3 if sec % 2 == 0 else -3)
            c = _crate(99, 100, y_jitter - 80, 400, y_jitter + 80)
            ps = _pouches_in_box(100, y_jitter - 80, 400, y_jitter + 80, 20)
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(sec))
            total_events += len(res["crossed_events"])

        # Conveyor resumes and crate moves off downstream
        for t, y in [(125.0, 520), (126.0, 560), (127.0, 610)]:
            c = _crate(99, 100, y - 80, 400, y + 80)
            ps = _pouches_in_box(100, y - 80, 400, y + 80, 20)
            res = eng.process_frame([c], ps, line_y=line_y, now_time=t)
            total_events += len(res["crossed_events"])

        self.assertEqual(total_events, 1)
        self.assertEqual(eng.total_counted_crates, 1)
        self.assertIn(99, eng.counted_crate_track_ids)

        # After crate disappears for > 60 s (e.g. t = 200s), track IS pruned to bound memory
        eng.process_frame([], [], line_y=line_y, now_time=200.0)
        self.assertNotIn(99, eng.counted_crate_track_ids)
        self.assertNotIn(99, eng.track_histories)
        self.assertNotIn(99, eng.track_last_seen)

    def test_id_switch_jitter_on_tripwire_does_not_double_count(self):
        """
        Fix 1: tid 1 crosses line_y=500 to y=505; conveyor stops and ByteTrack reassigns
        the crate to tid 7 which jitters y=503 -> 498 -> 502 within 2s (IoU > 0.5).
        Must reject the duplicate crossing so total_counted_crates == 1.
        """
        eng = CrateCountingEngine()
        line_y = 500
        t = 100.0

        # tid 1 approaches and crosses at y=505
        for cy in (460, 485, 505):
            c = _crate(1, 200, cy - 80, 420, cy + 80)
            ps = _pouches_in_box(200, cy - 80, 420, cy + 80, 20)
            eng.process_frame([c], ps, line_y=line_y, now_time=t)
            t += 0.1
        self.assertEqual(eng.total_counted_crates, 1)

        # ByteTrack ID switch: tid 1 disappears, tid 7 appears at same box and jitters 503 -> 498 -> 502
        for cy in (503, 498, 502):
            c = _crate(7, 200, cy - 80, 420, cy + 80)
            ps = _pouches_in_box(200, cy - 80, 420, cy + 80, 20)
            eng.process_frame([c], ps, line_y=line_y, now_time=t)
            t += 0.1
        self.assertEqual(eng.total_counted_crates, 1)
        self.assertEqual(eng.total_counted_pouches, 20)

        # Verify IoU helper sanity and that a distinct crate arriving 3s later still counts normally
        self.assertGreater(bbox_iou((200, 425, 420, 585), (200, 423, 420, 583)), 0.5)
        t += 3.0
        for cy in (440, 480, 520):
            c = _crate(12, 200, cy - 80, 420, cy + 80)
            ps = _pouches_in_box(200, cy - 80, 420, cy + 80, 19)
            eng.process_frame([c], ps, line_y=line_y, now_time=t)
            t += 0.1
        self.assertEqual(eng.total_counted_crates, 2)
        self.assertEqual(eng.total_counted_pouches, 39)

    def test_approaching_crate_only_considers_incoming_side(self):
        """
        Minor fix: only uncounted crates on the incoming side of the tripwire are eligible
        for 'approaching crate' (POUCHES IN CRATE).
        """
        eng = CrateCountingEngine()
        line_y = 500
        t = 10.0

        # Default incoming side is 'above' (cy < line_y): crate already past line_y (cy=580) is ignored
        past_crate = _crate(1, 200, 500, 420, 660)  # cy=580
        res = eng.process_frame(
            [past_crate], _pouches_in_box(200, 500, 420, 660, 15), line_y=line_y, now_time=t
        )
        self.assertIsNone(res["approaching_crate_pouches"])

        # Add an incoming crate at cy=410 alongside the outgoing crate -> picks incoming crate (18)
        t += 0.1
        incoming_crate = _crate(2, 200, 330, 420, 490)  # cy=410
        pouches = _pouches_in_box(200, 500, 420, 660, 15) + _pouches_in_box(200, 330, 420, 490, 18)
        res = eng.process_frame([past_crate, incoming_crate], pouches, line_y=line_y, now_time=t)
        self.assertEqual(res["approaching_crate_pouches"], 18)

        # Reverse conveyor (bottom -> top): upward crossing infers incoming side = 'below' (cy > line_y)
        eng_up = CrateCountingEngine()
        for cy in (560, 520, 480):
            c = _crate(10, 200, cy - 80, 420, cy + 80)
            ps = _pouches_in_box(200, cy - 80, 420, cy + 80, 20)
            eng_up.process_frame([c], ps, line_y=line_y, now_time=t)
            t += 0.1
        self.assertEqual(eng_up.total_counted_crates, 1)

        # Now cy=420 (above line) is outgoing (ignored), cy=580 (below line) is incoming (selected)
        out_top = _crate(11, 200, 340, 420, 500)  # cy=420
        res_out = eng_up.process_frame(
            [out_top], _pouches_in_box(200, 340, 420, 500, 12), line_y=line_y, now_time=t
        )
        self.assertIsNone(res_out["approaching_crate_pouches"])
        t += 0.1
        in_bot = _crate(12, 200, 500, 420, 660)  # cy=580
        res_in = eng_up.process_frame(
            [out_top, in_bot],
            _pouches_in_box(200, 340, 420, 500, 12) + _pouches_in_box(200, 500, 420, 660, 17),
            line_y=line_y,
            now_time=t,
        )
        self.assertEqual(res_in["approaching_crate_pouches"], 17)


class TestShiftLoggerDurability(unittest.TestCase):
    def test_synchronous_full_enabled_on_shift_and_wb_connections(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma.db")
            sl = ShiftLogger(db_path)
            wb = WhiteBalanceStore(db_path)
            # PRAGMA synchronous=FULL returns 2 in SQLite
            with sl._connect() as c1:
                self.assertEqual(c1.execute("PRAGMA synchronous;").fetchone()[0], 2)
            with wb._connect() as c2:
                self.assertEqual(c2.execute("PRAGMA synchronous;").fetchone()[0], 2)

    def test_mid_transaction_exception_rolls_back_completely(self):
        """Addition 4: Forcing an exception during UPDATE shifts leaves zero partial crate/event/shift rows."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma.db")
            sl = ShiftLogger(db_path)

            # Record one valid crate first
            sl.record_crate_audit("crate", 20, 0, 20, 0, track_id=1, confidence=0.95, low_confidence=False)
            before_shift = sl.get_active_shift()
            self.assertEqual(before_shift["total_crates"], 1)
            self.assertEqual(before_shift["total_pouches"], 20)

            # Install a BEFORE UPDATE trigger on shifts that raises an error mid-transaction
            # (AFTER crate_audits and crossing_events have already been INSERTed!)
            with sl._connect() as conn:
                conn.execute(
                    """
                    CREATE TRIGGER fail_shift_update
                    BEFORE UPDATE ON shifts
                    BEGIN
                        SELECT RAISE(ABORT, 'simulated_mid_tx_failure');
                    END;
                    """
                )

            with self.assertRaises(sqlite3.IntegrityError):
                sl.record_crate_audit("crate", 18, 0, 18, 0, track_id=2, confidence=0.90, low_confidence=True)

            # Verify rollback: still only 1 crate_audit, 1 crossing_event, and unchanged shift totals!
            after_shift = sl.get_active_shift()
            self.assertEqual(after_shift["total_crates"], 1)
            self.assertEqual(after_shift["total_pouches"], 20)
            self.assertEqual(after_shift["low_confidence_crates"], 0)
            self.assertEqual(len(sl.get_crate_audits()), 1)
            with sl._connect() as conn:
                ev_cnt = conn.execute("SELECT COUNT(*) FROM crossing_events").fetchone()[0]
                self.assertEqual(ev_cnt, 1)

    def test_auto_migration_creates_backup_and_preserves_existing_shift_data(self):
        """Pre-migration backup is written to data/backups/ and existing rows survive migration."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma_shifts.db")
            # Create a legacy DB without the low_confidence column
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_code TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
                    total_pouches INTEGER NOT NULL DEFAULT 0, total_crates INTEGER NOT NULL DEFAULT 0,
                    pouch_green INTEGER NOT NULL DEFAULT 0, pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0, empty_trays INTEGER NOT NULL DEFAULT 0,
                    underfilled_alerts INTEGER NOT NULL DEFAULT 0, overfilled_alerts INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT ''
                );
                CREATE TABLE crossing_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER NOT NULL,
                    timestamp TEXT NOT NULL, event_type TEXT NOT NULL, class_name TEXT NOT NULL,
                    track_id INTEGER, confidence REAL, audit_status TEXT
                );
                CREATE TABLE crate_audits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER NOT NULL,
                    crate_seq INTEGER NOT NULL, crate_code TEXT NOT NULL, timestamp TEXT NOT NULL,
                    crate_type TEXT NOT NULL, pouch_count INTEGER NOT NULL DEFAULT 0,
                    expected_pouches INTEGER NOT NULL DEFAULT 20, fill_status TEXT NOT NULL,
                    pouch_green INTEGER NOT NULL DEFAULT 0, pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0, track_id INTEGER, confidence REAL
                );
                INSERT INTO shifts (shift_code, started_at, total_crates, total_pouches)
                    VALUES ('LEGACY-SHIFT', '2026-12-03T08:00:00', 1, 20);
                INSERT INTO crate_audits (shift_id, crate_seq, crate_code, timestamp, crate_type, pouch_count, fill_status)
                    VALUES (1, 1, 'CRATE-0001', '2026-12-03T08:01:00', 'crate', 20, 'FILLED');
                """
            )
            conn.commit()
            conn.close()

            sl = ShiftLogger(db_path)
            backups = glob.glob(os.path.join(tmpdir, "backups", "milma_shifts_pre_migration_*.db"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(sl.get_active_shift()["shift_code"], "LEGACY-SHIFT")
            audits = sl.get_crate_audits()
            self.assertEqual(len(audits), 1)
            self.assertEqual(audits[0]["low_confidence"], 0)

            # New low-confidence crate records and shows in active_shift + CSV
            sl.record_crate_audit("crate", 19, 19, 0, 0, track_id=9, confidence=0.8, low_confidence=True)
            self.assertEqual(sl.get_active_shift()["low_confidence_crates"], 1)
            csv_txt = sl.export_shift_csv()
            self.assertIn("Low Confidence", csv_txt)
            self.assertIn("YES", csv_txt)

    def test_retry_queue_persists_with_fsync_and_reconciles_totals_on_recovery(self):
        """
        Fix 2: Failed record_crate_audit enqueues into bounded JSON retry queue with fsync,
        flags db_write_error=True, survives reload, and reconciles cleanly once DB recovers.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "milma.db")
            q_path = os.path.join(tmpdir, "pending_crate_audits.json")
            sl = ShiftLogger(db_path)
            rq = CrateAuditRetryQueue(queue_path=q_path, max_size=2)

            self.assertFalse(rq.get_status()["db_write_error"])

            # Force DB write failure with a trigger
            with sl._connect() as conn:
                conn.execute(
                    """
                    CREATE TRIGGER block_writes
                    BEFORE INSERT ON crate_audits
                    BEGIN
                        SELECT RAISE(ABORT, 'disk_full_simulated');
                    END;
                    """
                )

            ev1 = {
                "crate_type": "crate",
                "pouch_count": 20,
                "pouch_green": 10,
                "pouch_orange": 10,
                "pouch_purple": 0,
                "track_id": 1,
                "confidence": 0.92,
                "expected_pouches": 20,
                "low_confidence": False,
            }
            ev2 = dict(ev1, track_id=2, pouch_count=18, pouch_orange=8)
            ev3 = dict(ev1, track_id=3, pouch_count=19, pouch_orange=9)

            with self.assertRaises(sqlite3.IntegrityError):
                sl.record_crate_audit(**{k: ev1[k] for k in ev1})
            rq.enqueue(ev1, error_msg="disk_full_simulated")
            rq.enqueue(ev2, error_msg="disk_full_simulated")
            # Bounded max_size=2 -> enqueueing 3rd drops oldest and records dropped_count=1
            rq.enqueue(ev3, error_msg="disk_full_simulated")

            st = rq.get_status()
            self.assertTrue(st["db_write_error"])
            self.assertEqual(st["pending_count"], 2)
            self.assertEqual(st["dropped_count"], 1)
            self.assertTrue(os.path.exists(q_path))

            # DB still has 0 crates -> on-screen totals stay reconciled at 0 while error badge shows
            self.assertEqual(sl.get_active_shift()["total_crates"], 0)

            # Simulate restart/power-cut: fresh queue loads the 2 persisted items from disk
            rq_reloaded = CrateAuditRetryQueue(queue_path=q_path, max_size=2)
            self.assertEqual(rq_reloaded.get_status()["pending_count"], 2)
            self.assertTrue(rq_reloaded.get_status()["db_write_error"])

            # Still failing -> flush leaves both queued
            res_fail = rq_reloaded.flush(sl)
            self.assertFalse(res_fail["ok"])
            self.assertEqual(res_fail["flushed"], 0)
            self.assertEqual(res_fail["remaining"], 2)

            # DB recovers (drop blocking trigger) -> flush commits both and clears DB WRITE ERROR
            with sl._connect() as conn:
                conn.execute("DROP TRIGGER block_writes")

            res_ok = rq_reloaded.flush(sl)
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["flushed"], 2)
            self.assertEqual(res_ok["remaining"], 0)
            self.assertFalse(rq_reloaded.get_status()["db_write_error"])

            # DB totals match the 2 flushed crates (18 + 19 = 37 pouches)
            sh = sl.get_active_shift()
            self.assertEqual(sh["total_crates"], 2)
            self.assertEqual(sh["total_pouches"], 37)

    def test_22_pouches_per_crate_default_and_csv_headers(self):
        """Default expected_pouches is 22; 22/22 passes, 21/22 underfills, 23/22 overfills."""
        self.assertEqual(classify_crate_fill(21), "UNDERFILLED")
        self.assertEqual(classify_crate_fill(22), "FILLED")
        self.assertEqual(classify_crate_fill(23), "OVERFILLED")

        eng = CrateCountingEngine()
        self.assertEqual(eng.expected_pouches, 22)
        line_y = 500.0
        for step, y in enumerate([350, 410, 470, 520]):
            c = _crate(1, 100, y - 80, 460, y + 80)
            ps = _pouches_in_box(100, y - 80, 460, y + 80, 22, "pouch_orange")
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(step))

        self.assertEqual(len(res["crossed_events"]), 1)
        self.assertEqual(res["crossed_events"][0]["expected_pouches"], 22)
        self.assertEqual(res["crossed_events"][0]["fill_status"], "FILLED")
        self.assertIn("PASSED 22/22", res["last_audit_status"])

        with tempfile.TemporaryDirectory() as tmpdir:
            sl = ShiftLogger(db_path=os.path.join(tmpdir, "shifts.db"))
            sl.record_crate_audit(
                crate_type="crate",
                pouch_count=22,
                pouch_orange=22,
                expected_pouches=22,
            )
            csv_txt = sl.export_shift_csv()
            self.assertIn("Filled Crates (22/22)", csv_txt)
            self.assertIn("Underfilled Crates (<22)", csv_txt)
            self.assertIn("Overfilled Crates (>22)", csv_txt)

    def test_per_crate_majority_color_consensus(self):
        """Shadowed/white-side-up minority pouches inside a crate snap to the crate's dominant colour."""
        eng = CrateCountingEngine(expected_pouches=22)
        line_y = 500.0

        # Crate 1: 13 ORANGE + 3 misclassified GREEN (81.25% orange) -> all 16 unified to ORANGE
        # Plus 1 loose GREEN pouch outside the crate -> must NOT be relabeled!
        for step, y in enumerate([350, 410, 470, 520]):
            c = _crate(1, 100, y - 80, 460, y + 80)
            ps = _pouches_in_box(100, y - 80, 460, y + 80, 16, "pouch_orange")
            for i in range(3):
                ps[i]["obj_name"] = "pouch_green"
            loose_green = {
                "obj_name": "pouch_green",
                "bbox": (700.0, 100.0, 740.0, 140.0),
                "center": (720.0, 120.0),
                "conf": 0.70,
            }
            all_ps = ps + [loose_green]
            res = eng.process_frame([c], all_ps, line_y=line_y, now_time=float(step))
            # Every pouch inside the crate was unified in-place for live HUD drawing
            self.assertTrue(all(p["obj_name"] == "pouch_orange" for p in ps))
            self.assertEqual(ps[0].get("raw_obj_name"), "pouch_green")
            # Loose pouch outside crate stayed untouched
            self.assertEqual(loose_green["obj_name"], "pouch_green")

        self.assertEqual(len(res["crossed_events"]), 1)
        ev = res["crossed_events"][0]
        self.assertEqual(ev["pouch_count"], 16)
        self.assertEqual(ev["pouch_orange"], 16)
        self.assertEqual(ev["pouch_green"], 0)
        self.assertEqual(ev["pouch_purple"], 0)

    def test_color_consensus_preserves_genuinely_mixed_and_separate_crates(self):
        """50/50 mixed crates stay mixed; two adjacent crates of different SKUs resolve independently."""
        eng = CrateCountingEngine(expected_pouches=20)
        c_mixed = _crate(10, 100, 200, 420, 360)
        ps_mixed = _pouches_in_box(100, 200, 420, 360, 20, "pouch_orange")
        for i in range(10):
            ps_mixed[i]["obj_name"] = "pouch_green"

        res = eng.process_frame([c_mixed], ps_mixed, line_y=500.0, now_time=1.0)
        self.assertEqual(res["per_crate_counts"][0]["orange"], 10)
        self.assertEqual(res["per_crate_counts"][0]["green"], 10)

        # Two distinct crates in view: one mostly GREEN, one mostly PURPLE
        c_g = _crate(11, 100, 100, 420, 240)
        c_p = _crate(12, 100, 280, 420, 420)
        ps_g = _pouches_in_box(100, 100, 420, 240, 12, "pouch_green")
        ps_g[0]["obj_name"] = "pouch_orange"
        ps_g[1]["obj_name"] = "pouch_orange"
        ps_p = _pouches_in_box(100, 280, 420, 420, 12, "pouch_purple")
        ps_p[0]["obj_name"] = "pouch_green"

        res2 = eng.process_frame([c_g, c_p], ps_g + ps_p, line_y=500.0, now_time=2.0)
        by_tid = {x["track_id"]: x for x in res2["per_crate_counts"]}
        self.assertEqual((by_tid[11]["green"], by_tid[11]["orange"]), (12, 0))
        self.assertEqual((by_tid[12]["purple"], by_tid[12]["green"]), (12, 0))

    def test_confirmed_peak_recovers_occlusion_dips_and_ignores_partial_edge_frames(self):
        """
        Confirmed-peak counting recovers 22/22 when brief glare/shadow dips drop some frames
        (e.g. 19,20,21,22,22,21 -> 22), rejects 1-frame spikes (22,23,22 -> 22), preserves
        genuinely underfilled crates (19,19,18 -> 19), and ignores partially-clipped entry frames.
        """
        # Unit checks on compute_confirmed_peak_counts
        self.assertEqual(
            compute_confirmed_peak_counts([
                (19, 0, 19, 0), (20, 0, 20, 0), (21, 0, 21, 0),
                (22, 0, 22, 0), (22, 0, 22, 0), (21, 0, 21, 0),
            ]),
            (22, 0, 22, 0),
        )
        # Single-frame overcount spike above 22 is still rejected
        self.assertEqual(
            compute_confirmed_peak_counts([
                (21, 0, 21, 0), (22, 0, 22, 0), (23, 0, 23, 0), (22, 0, 22, 0),
            ]),
            (22, 0, 22, 0),
        )
        # Genuine underfilled crate (19 pouches) still logs 19
        self.assertEqual(
            compute_confirmed_peak_counts([
                (18, 18, 0, 0), (19, 19, 0, 0), (19, 19, 0, 0), (18, 18, 0, 0),
            ]),
            (19, 19, 0, 0),
        )

        # End-to-end: crate enters clipped at top border (y1=0 -> sees only 14, 16), then enters
        # full view (y1>=40, y2<=960 on 1000px frame) with occlusion dips [20, 22, 22, 21] -> logs 22!
        eng = CrateCountingEngine(expected_pouches=22)
        line_y = 500.0
        frame_h = 1000
        frames = [
            # Clipped at top border (y1=5 < 40) -> ignored once full-view frames exist
            (5, 165, 14),
            (10, 170, 14),
            (15, 175, 14),
            # Fully inside frame sweet spot -> sees 20, 22, 22, 21 while crossing tripwire
            (200, 360, 20),
            (310, 470, 22),
            (390, 550, 22),
            (450, 610, 21),  # center y=530 -> crosses line_y=500
        ]
        crossed = []
        for idx, (y1, y2, n) in enumerate(frames):
            c = _crate(55, 100, y1, 460, y2)
            ps = _pouches_in_box(100, y1, 460, y2, n, "pouch_orange")
            res = eng.process_frame([c], ps, line_y=line_y, now_time=float(idx) * 0.1, frame_height=frame_h)
            crossed.extend(res["crossed_events"])

        self.assertEqual(len(crossed), 1)
        self.assertEqual(crossed[0]["pouch_count"], 22)
        self.assertEqual(crossed[0]["fill_status"], "FILLED")


if __name__ == "__main__":
    unittest.main()
