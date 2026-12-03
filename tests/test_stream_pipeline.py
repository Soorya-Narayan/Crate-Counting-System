#!/usr/bin/env python3
"""
Hardware-free unit tests for the Baumer GVSP stream pipeline, incomplete-frame
rejection, last-good-frame hold / time-based standby & reconnect, Baumer FPS
register encoding/fallback, and non-blocking async SQLite DB writer.
"""

import importlib
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from baumer_camera import (
    FALLBACK_LINUX_PACKET_DELAY,
    FRAME_RATE_ENABLE_BIT,
    REG_ACQ_FRAME_RATE,
    REG_GEV_TIMESTAMP_TICK_FREQ_HIGH,
    REG_GEV_TIMESTAMP_TICK_FREQ_LOW,
    REG_PAYLOAD_SIZE,
    BaumerCamera,
    decode_frame_rate_reg,
    encode_frame_rate_reg,
)
from shift_logger import ShiftLogger


class FakeReceiver:
    """Deterministic fake GVSPReceiver returning scripted frames/timeouts."""

    def __init__(self, script):
        self._script = list(script)
        self.stats = SimpleNamespace(
            frames_emitted=0,
            frames_complete=0,
            frames_incomplete=0,
            frames_dropped_queue_full=0,
            resend_requested=0,
            resend_recovered=0,
            resend_failed=0,
            last_packet_time=None,
        )

    def get_frame_with_info(self, timeout=0.4):
        if not self._script:
            return None
        item = self._script.pop(0)
        if item is not None:
            _, info = item
            self.stats.frames_emitted += 1
            if info.get("complete", True) and int(info.get("missing_packets", 0) or 0) == 0:
                self.stats.frames_complete += 1
            else:
                self.stats.frames_incomplete += 1
        return item


class FakeGVCPClient:
    """Fake GVCP register bank for testing Baumer 0x82000028 FPS cap + fallback."""

    def __init__(self, fail_fps_reg=False):
        self.fail_fps_reg = fail_fps_reg
        self.regs = {
            REG_GEV_TIMESTAMP_TICK_FREQ_HIGH: 0,
            REG_GEV_TIMESTAMP_TICK_FREQ_LOW: 1_000_000_000,
            REG_PAYLOAD_SIZE: 2048 * 1536,
        }

    def read_reg(self, addr):
        if self.fail_fps_reg and addr == REG_ACQ_FRAME_RATE:
            raise OSError("Simulated GVCP register read error")
        return self.regs.get(addr, 0)

    def write_reg(self, addr, val):
        if self.fail_fps_reg and addr == REG_ACQ_FRAME_RATE:
            raise OSError("Simulated GVCP register write error")
        self.regs[addr] = int(val)


class FakeStreamCamera:
    """Fake camera object implementing get_frame(timeout) for BaumerStreamController tests."""

    def __init__(self, sequence):
        self._seq = list(sequence)

    def get_frame(self, timeout=0.4):
        if not self._seq:
            return None, None
        return self._seq.pop(0)


class TestBaumerCameraIncompleteAndFPS(unittest.TestCase):
    def test_frame_rate_register_encode_decode_15fps(self):
        reg = encode_frame_rate_reg(15.0, enable=True)
        self.assertTrue(bool(reg & FRAME_RATE_ENABLE_BIT))
        enabled, fps, period_us = decode_frame_rate_reg(reg)
        self.assertTrue(enabled)
        self.assertEqual(period_us, 66667)
        self.assertAlmostEqual(fps, 15.0, places=3)

    def test_baumer_source_fps_cap_and_fallback(self):
        # 1. Normal path: writes 0x82000028 and reads back 15.0 Hz
        cam = BaumerCamera(target_fps=15.0, max_queue=2)
        cam.client = FakeGVCPClient(fail_fps_reg=False)
        cam._configure_source_frame_rate()
        self.assertTrue(cam.frame_rate_enabled)
        self.assertAlmostEqual(cam.configured_fps, 15.0, places=2)
        self.assertFalse(cam.frame_rate_fallback_active)

        # 2. Failure path: falls back cleanly without crashing
        cam_fb = BaumerCamera(target_fps=15.0, max_queue=2)
        cam_fb.client = FakeGVCPClient(fail_fps_reg=True)
        cam_fb._configure_source_frame_rate()
        self.assertFalse(cam_fb.frame_rate_enabled)
        self.assertTrue(cam_fb.frame_rate_fallback_active)
        if sys.platform.startswith("linux"):
            self.assertEqual(cam_fb.packet_delay, FALLBACK_LINUX_PACKET_DELAY)

    def test_get_frame_drops_incomplete_and_distinguishes_timeout(self):
        bayer = np.full(64 * 64, 128, dtype=np.uint8)
        cam = BaumerCamera(target_fps=15.0, max_queue=2)
        cam.is_streaming = True
        cam.receiver = FakeReceiver([
            # 1. Incomplete via complete=False
            (bayer, {"block_id": 1, "width": 64, "height": 64, "complete": False, "missing_packets": 12}),
            # 2. Incomplete via missing_packets > 0 even if complete key omitted
            (bayer, {"block_id": 2, "width": 64, "height": 64, "missing_packets": 3}),
            # 3. Timeout
            None,
            # 4. Complete frame
            (bayer, {"block_id": 3, "width": 64, "height": 64, "complete": True, "missing_packets": 0}),
        ])

        f1, info1 = cam.get_frame(timeout=0.1)
        self.assertIsNone(f1)
        self.assertIsNotNone(info1)  # Distinguishable from timeout
        self.assertEqual(info1["block_id"], 1)

        f2, info2 = cam.get_frame(timeout=0.1)
        self.assertIsNone(f2)
        self.assertIsNotNone(info2)
        self.assertEqual(info2["missing_packets"], 3)

        f3, info3 = cam.get_frame(timeout=0.1)
        self.assertIsNone(f3)
        self.assertIsNone(info3)  # Pure timeout

        f4, info4 = cam.get_frame(timeout=0.1)
        self.assertIsNotNone(f4)
        self.assertEqual(f4.shape, (64, 64, 3))
        self.assertEqual(cam.dropped_incomplete_frames, 2)
        self.assertEqual(cam.completed_frames, 1)


class TestStreamControllerAndAsyncDBWriter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls._orig_env = {
            k: os.environ.get(k)
            for k in (
                "VISION_SKIP_RUNTIME",
                "VISION_AUTH_PATH",
                "VISION_SECRET_KEY_PATH",
                "SHIFT_DB_PATH",
                "AUDIT_RETRY_QUEUE_PATH",
            )
        }
        os.environ["VISION_SKIP_RUNTIME"] = "1"
        os.environ["VISION_AUTH_PATH"] = os.path.join(cls.tmpdir.name, "auth.json")
        os.environ["VISION_SECRET_KEY_PATH"] = os.path.join(cls.tmpdir.name, "secret.key")
        os.environ["SHIFT_DB_PATH"] = os.path.join(cls.tmpdir.name, "shifts.db")
        os.environ["AUDIT_RETRY_QUEUE_PATH"] = os.path.join(cls.tmpdir.name, "pending.json")

        if "app" in sys.modules:
            cls.app_mod = importlib.reload(sys.modules["app"])
        else:
            import app as app_mod
            cls.app_mod = app_mod

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmpdir.cleanup()

    def test_three_timeouts_hold_last_good_frame_without_calling_process_fn(self):
        ctrl = self.app_mod.BaumerStreamController(standby_after_s=2.0, reconnect_after_s=4.0)
        ctrl.mark_connected(100.0)

        good_frame = np.full((64, 64, 3), 180, dtype=np.uint8)
        cam = FakeStreamCamera([
            (good_frame, {"block_id": 1, "complete": True, "missing_packets": 0}),
            (None, None),  # Timeout 1 @ +0.4s
            (None, None),  # Timeout 2 @ +0.8s
            (None, None),  # Timeout 3 @ +1.2s
        ])

        process_calls = 0
        standby_calls = 0

        def fake_process(frame):
            nonlocal process_calls
            process_calls += 1
            return frame, {"total_detections": 1, "last_audit_status": "CRATE-0001 · PASSED 20/20"}

        def fake_standby(msg):
            nonlocal standby_calls
            standby_calls += 1
            return np.zeros((64, 64, 3), dtype=np.uint8)

        def fake_encode(frame):
            return b"GOOD_JPEG" if int(frame[0, 0, 0]) == 180 else b"STANDBY_JPEG"

        r0 = ctrl.step(cam, 100.0, fake_process, fake_standby, fake_encode)
        self.assertEqual(r0["kind"], "new_frame")
        self.assertEqual(r0["jpeg"], b"GOOD_JPEG")
        self.assertEqual(process_calls, 1)

        for dt in (0.4, 0.8, 1.2):
            r = ctrl.step(cam, 100.0 + dt, fake_process, fake_standby, fake_encode)
            self.assertEqual(r["kind"], "hold_last_good")
            self.assertEqual(r["jpeg"], b"GOOD_JPEG")
            self.assertFalse(r["standby_active"])
            self.assertFalse(r["needs_reconnect"])

        self.assertEqual(process_calls, 1, "process_frame_detections must NOT run on held frames")
        self.assertEqual(standby_calls, 0, "standby frame must NOT flash on 3 short timeouts")

    def test_no_good_frame_over_2s_emits_standby_and_4s_triggers_reconnect(self):
        ctrl = self.app_mod.BaumerStreamController(standby_after_s=2.0, reconnect_after_s=4.0)
        ctrl.mark_connected(10.0)

        good_frame = np.full((64, 64, 3), 200, dtype=np.uint8)
        cam = FakeStreamCamera([
            (good_frame, {"block_id": 1, "complete": True, "missing_packets": 0}),
            (None, None),  # @ +2.1s -> standby
            (None, None),  # @ +4.1s -> standby + reconnect
        ])

        process_calls = 0

        def fake_process(frame):
            nonlocal process_calls
            process_calls += 1
            return frame, {"total_detections": 0}

        def fake_standby(msg):
            return np.zeros((64, 64, 3), dtype=np.uint8)

        def fake_encode(frame):
            return b"GOOD" if int(frame[0, 0, 0]) == 200 else b"STANDBY"

        ctrl.step(cam, 10.0, fake_process, fake_standby, fake_encode)

        r_21 = ctrl.step(cam, 12.1, fake_process, fake_standby, fake_encode)
        self.assertEqual(r_21["kind"], "standby")
        self.assertEqual(r_21["jpeg"], b"STANDBY")
        self.assertTrue(r_21["standby_active"])
        self.assertFalse(r_21["needs_reconnect"])

        r_41 = ctrl.step(cam, 14.1, fake_process, fake_standby, fake_encode)
        self.assertEqual(r_41["kind"], "standby")
        self.assertTrue(r_41["needs_reconnect"])
        self.assertEqual(process_calls, 1)

    def test_incomplete_frames_never_reach_process_frame_detections(self):
        ctrl = self.app_mod.BaumerStreamController(standby_after_s=2.0, reconnect_after_s=4.0)
        ctrl.mark_connected(50.0)

        good_frame = np.full((64, 64, 3), 150, dtype=np.uint8)
        bad_frame = np.zeros((64, 64, 3), dtype=np.uint8)
        cam = FakeStreamCamera([
            (good_frame, {"block_id": 1, "complete": True, "missing_packets": 0}),
            # Dropped by BaumerCamera.get_frame() -> (None, info)
            (None, {"block_id": 2, "complete": False, "missing_packets": 45}),
            # Even if a raw incomplete frame slipped through -> secondary guard drops it
            (bad_frame, {"block_id": 3, "complete": False, "missing_packets": 10}),
            (bad_frame, {"block_id": 4, "missing_packets": 1}),
        ])

        process_calls = 0

        def fake_process(frame):
            nonlocal process_calls
            process_calls += 1
            return frame, {"ok": True}

        r0 = ctrl.step(cam, 50.0, fake_process, lambda m: bad_frame, lambda f: b"J")
        self.assertEqual(r0["kind"], "new_frame")
        for i, dt in enumerate((0.1, 0.2, 0.3), start=1):
            r = ctrl.step(cam, 50.0 + dt, fake_process, lambda m: bad_frame, lambda f: b"J")
            self.assertEqual(r["kind"], "hold_last_good")
            self.assertTrue(r["is_incomplete"])
        self.assertEqual(process_calls, 1, "Incomplete frames must NEVER reach process_frame_detections")
        self.assertEqual(ctrl.dropped_incomplete_count, 3)

    def test_slow_db_write_does_not_block_video_loop(self):
        """A 1.0s slow record_crate_audit must not block enqueueing or video frame production."""
        written = []
        write_started = threading.Event()

        def slow_persist(ev):
            write_started.set()
            time.sleep(1.0)
            written.append(ev["track_id"])

        writer = self.app_mod.CrateAuditAsyncWriter(persist_fn=slow_persist)
        writer.start()
        try:
            t0 = time.monotonic()
            writer.enqueue({"track_id": 101, "pouch_count": 20})
            enqueue_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(enqueue_ms, 50.0, "Enqueue must return immediately without blocking on DB I/O")

            # Simulate video loop producing 20 frames while the 1.0s DB write is in progress
            frames_produced = 0
            loop_t0 = time.monotonic()
            for _ in range(20):
                frames_produced += 1
                time.sleep(0.005)
            loop_elapsed = time.monotonic() - loop_t0
            self.assertEqual(frames_produced, 20)
            self.assertLess(loop_elapsed, 0.5, "Video loop must stay fast during slow DB write")
            self.assertTrue(write_started.wait(timeout=0.5))

            # Clean shutdown drains the in-flight slow write
            drained = writer.shutdown(timeout_s=3.0)
            self.assertTrue(drained)
            self.assertEqual(written, [101])
        finally:
            writer.shutdown(timeout_s=2.0)

    def test_shutdown_flush_writes_all_queued_events_exactly_once(self):
        """Queued events are all written before shutdown returns, with zero duplicates."""
        with tempfile.TemporaryDirectory() as td:
            sl = ShiftLogger(os.path.join(td, "shutdown_test.db"))

            def persist_to_sqlite(ev):
                time.sleep(0.03)
                sl.record_crate_audit(
                    crate_type="crate",
                    pouch_count=ev["pouch_count"],
                    pouch_green=ev["pouch_count"],
                    pouch_orange=0,
                    pouch_purple=0,
                    track_id=ev["track_id"],
                    confidence=0.95,
                    expected_pouches=20,
                    low_confidence=False,
                )

            writer = self.app_mod.CrateAuditAsyncWriter(persist_fn=persist_to_sqlite)
            writer.start()
            for tid in range(1, 6):
                writer.enqueue({"track_id": tid, "pouch_count": 20})

            drained = writer.shutdown(timeout_s=5.0)
            self.assertTrue(drained)
            self.assertEqual(writer.pending_count(), 0)

            audits = sl.get_crate_audits(limit=20)
            self.assertEqual(len(audits), 5)
            self.assertEqual(sorted(a["track_id"] for a in audits), [1, 2, 3, 4, 5])
            sh = sl.get_active_shift()
            self.assertEqual(sh["total_crates"], 5)
            self.assertEqual(sh["total_pouches"], 100)

    def test_status_endpoint_exposes_camera_stream_telemetry(self):
        client = self.app_mod.app.test_client()
        r = client.get("/api/status")
        self.assertEqual(r.status_code, 200)
        cs = r.get_json().get("camera_stream")
        self.assertIsInstance(cs, dict)
        for key in (
            "configured_fps",
            "measured_fps",
            "processing_fps",
            "frames_received",
            "frames_incomplete",
            "frames_dropped_queue_full",
            "resend_requested",
            "resend_recovered",
            "resend_failed",
            "seconds_since_last_good_frame",
        ):
            self.assertIn(key, cs)


if __name__ == "__main__":
    unittest.main()
