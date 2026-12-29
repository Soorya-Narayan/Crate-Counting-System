#!/usr/bin/env python3
"""
Unit tests for Supervisor PIN Access Control (auth.py + Flask route protection in app.py).

Covers:
  - Unconfigured PIN returns HTTP 403 with exact CLI instructions
  - CSRF header (`X-Requested-With: VisionHMI`) enforcement
  - Signed session unlock/lock + 15-minute sliding inactivity expiry
  - 5-failure rate limiting with 60 s lockout
  - Live auth.json mtime reload without service restart
  - 0600 permissions on auth.json and secret.key
  - Full route sweep on real Flask app (open GETs stay 200; all 18 protected routes locked)
"""

import importlib
import os
import stat
import sys
import tempfile
import unittest

from flask import Flask, jsonify

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from auth import (
    CSRF_HEADER_NAME,
    CSRF_HEADER_VALUE,
    PIN_NOT_CONFIGURED_MSG,
    SupervisorAuthManager,
    register_auth_routes,
)

CSRF_HEADERS = {CSRF_HEADER_NAME: CSRF_HEADER_VALUE}


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestSupervisorAuthManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.auth_path = os.path.join(self.tmpdir.name, "auth.json")
        self.secret_path = os.path.join(self.tmpdir.name, "secret.key")
        self.clock = FakeClock()
        self.mgr = SupervisorAuthManager(
            auth_path=self.auth_path,
            secret_path=self.secret_path,
            session_timeout_s=900,
            max_failures=5,
            lockout_s=60,
            time_fn=self.clock,
        )
        self.app = Flask(__name__)
        self.app.secret_key = self.mgr.secret_key
        register_auth_routes(self.app, self.mgr)

        @self.app.route("/api/protected", methods=["POST"])
        @self.mgr.require_supervisor
        def protected():
            return jsonify({"ok": True})

        @self.app.route("/api/open", methods=["GET"])
        def open_route():
            return jsonify({"ok": True})

        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_unconfigured_pin_returns_403_with_cli_hint(self):
        st = self.client.get("/api/auth/status").get_json()
        self.assertFalse(st["pin_configured"])
        self.assertFalse(st["unlocked"])
        self.assertEqual(st["message"], PIN_NOT_CONFIGURED_MSG)

        r = self.client.post("/api/protected", headers=CSRF_HEADERS)
        self.assertEqual(r.status_code, 403)
        body = r.get_json()
        self.assertEqual(body["code"], "PIN_NOT_CONFIGURED")
        self.assertEqual(body["error"], PIN_NOT_CONFIGURED_MSG)

        # Open route remains accessible
        self.assertEqual(self.client.get("/api/open").status_code, 200)

    def test_permissions_0600_on_auth_and_secret_files(self):
        self.mgr.set_pin("246810")
        auth_mode = stat.S_IMODE(os.stat(self.auth_path).st_mode)
        secret_mode = stat.S_IMODE(os.stat(self.secret_path).st_mode)
        self.assertEqual(auth_mode, 0o600)
        self.assertEqual(secret_mode, 0o600)

    def test_pin_minimum_6_digits_enforced(self):
        """Fix 3: PIN must be at least 6 digits (and at most 8 digits)."""
        for bad_pin in ("", "123", "1234", "12345", "123456789", "abcdef"):
            with self.assertRaises(ValueError, msg=f"PIN '{bad_pin}' should be rejected"):
                self.mgr.set_pin(bad_pin)
        # 6 and 8 digit numeric PINs succeed
        self.mgr.set_pin("123456")
        self.mgr.set_pin("12345678")

    def test_csrf_header_required_and_session_inactivity_timeout(self):
        self.mgr.set_pin("482910")

        # Missing CSRF header -> 403 even before session check
        r_no_csrf = self.client.post("/api/protected")
        self.assertEqual(r_no_csrf.status_code, 403)
        self.assertEqual(r_no_csrf.get_json()["code"], "CSRF_FAILED")

        # With CSRF header but locked -> 401
        r_locked = self.client.post("/api/protected", headers=CSRF_HEADERS)
        self.assertEqual(r_locked.status_code, 401)
        self.assertEqual(r_locked.get_json()["code"], "LOCKED")

        # Unlock with valid PIN
        r_unlock = self.client.post(
            "/api/auth/unlock", json={"pin": "482910"}, headers=CSRF_HEADERS
        )
        self.assertEqual(r_unlock.status_code, 200)
        self.assertTrue(r_unlock.get_json()["auth"]["unlocked"])

        # Protected call succeeds
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 200
        )

        # Active within 14 minutes -> slides window forward
        self.clock.advance(14 * 60)
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 200
        )

        # Another 10 minutes after slide (total 24m from login, 10m idle) -> still valid
        self.clock.advance(10 * 60)
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 200
        )

        # Idle for 15m + 1s -> expired (401)
        self.clock.advance(901)
        r_exp = self.client.post("/api/protected", headers=CSRF_HEADERS)
        self.assertEqual(r_exp.status_code, 401)

    def test_explicit_lock_revokes_session(self):
        self.mgr.set_pin("135790")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "135790"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/auth/lock", headers=CSRF_HEADERS).status_code, 200
        )
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 401
        )

    def test_escalating_per_ip_lockout_60s_5m_30m(self):
        """Fix 3: Repeated lockouts escalate per IP: 60s -> 300s (5m) -> 1800s (30m)."""
        self.mgr.set_pin("902100")

        def trigger_five_failures(remote_addr="192.168.1.50"):
            for attempt in range(4):
                r = self.client.post(
                    "/api/auth/unlock",
                    json={"pin": "000000"},
                    headers=CSRF_HEADERS,
                    environ_base={"REMOTE_ADDR": remote_addr},
                )
                self.assertEqual(r.status_code, 401, f"Attempt {attempt + 1} should return 401")
            return self.client.post(
                "/api/auth/unlock",
                json={"pin": "000000"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": remote_addr},
            )

        # Tier 1: 60s lockout
        r1 = trigger_five_failures("192.168.1.50")
        self.assertEqual(r1.status_code, 429)
        self.assertEqual(r1.get_json()["lockout_remaining_s"], 60)

        # Even valid PIN blocked during 60s lockout
        self.clock.advance(30)
        self.assertEqual(
            self.client.post(
                "/api/auth/unlock",
                json={"pin": "902100"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": "192.168.1.50"},
            ).status_code,
            429,
        )

        # Another IP is completely unaffected
        self.assertEqual(
            self.client.post(
                "/api/auth/unlock",
                json={"pin": "902100"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": "192.168.1.99"},
            ).status_code,
            200,
        )

        # Tier 2: after 60s elapses, 5 more failures escalate to 300s (5 min)
        self.clock.advance(31)
        r2 = trigger_five_failures("192.168.1.50")
        self.assertEqual(r2.status_code, 429)
        self.assertEqual(r2.get_json()["lockout_remaining_s"], 300)

        # Still locked out after 200s
        self.clock.advance(200)
        self.assertEqual(
            self.client.post(
                "/api/auth/unlock",
                json={"pin": "902100"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": "192.168.1.50"},
            ).status_code,
            429,
        )

        # Tier 3: after 300s elapses, 5 more failures escalate to 1800s (30 min)
        self.clock.advance(101)
        r3 = trigger_five_failures("192.168.1.50")
        self.assertEqual(r3.status_code, 429)
        self.assertEqual(r3.get_json()["lockout_remaining_s"], 1800)

        # Still locked out after 1000s
        self.clock.advance(1000)
        self.assertEqual(
            self.client.post(
                "/api/auth/unlock",
                json={"pin": "902100"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": "192.168.1.50"},
            ).status_code,
            429,
        )

        # After 1800s elapses, valid PIN succeeds and resets escalation back to 60s
        self.clock.advance(801)
        self.assertEqual(
            self.client.post(
                "/api/auth/unlock",
                json={"pin": "902100"},
                headers=CSRF_HEADERS,
                environ_base={"REMOTE_ADDR": "192.168.1.50"},
            ).status_code,
            200,
        )
        r_reset = trigger_five_failures("192.168.1.50")
        self.assertEqual(r_reset.status_code, 429)
        self.assertEqual(r_reset.get_json()["lockout_remaining_s"], 60)

    def test_live_pin_reload_on_mtime_change_without_restart(self):
        self.mgr.set_pin("111111")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "111111"}, headers=CSRF_HEADERS).status_code,
            200,
        )

        # Simulate external `python app.py --set-pin` writing a new hash to auth.json
        ext_mgr = SupervisorAuthManager(
            auth_path=self.auth_path,
            secret_path=self.secret_path,
            time_fn=self.clock,
        )
        ext_mgr.set_pin("999999")
        # Guarantee distinct mtime_ns even on fast filesystems
        st = os.stat(self.auth_path)
        os.utime(self.auth_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

        # Existing session from old PIN is invalidated without restart
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 401
        )
        # Old PIN is rejected; new PIN unlocks immediately
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "111111"}, headers=CSRF_HEADERS).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "999999"}, headers=CSRF_HEADERS).status_code,
            200,
        )


class TestAppRouteProtectionSweep(unittest.TestCase):
    """Imports real Flask app with VISION_SKIP_RUNTIME=1 and sweeps all open & protected routes."""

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
                "VISION_EMAIL_CONFIG_PATH",
                "VISION_EMAIL_QUEUE_PATH",
                "VISION_DATASET_CAPTURE_DIR",
            )
        }
        os.environ["VISION_SKIP_RUNTIME"] = "1"
        os.environ["VISION_AUTH_PATH"] = os.path.join(cls.tmpdir.name, "auth.json")
        os.environ["VISION_SECRET_KEY_PATH"] = os.path.join(cls.tmpdir.name, "secret.key")
        os.environ["SHIFT_DB_PATH"] = os.path.join(cls.tmpdir.name, "shifts.db")
        os.environ["VISION_EMAIL_CONFIG_PATH"] = os.path.join(cls.tmpdir.name, "email_config.json")
        os.environ["VISION_EMAIL_QUEUE_PATH"] = os.path.join(cls.tmpdir.name, "pending_email_reports.json")
        os.environ["VISION_DATASET_CAPTURE_DIR"] = os.path.join(cls.tmpdir.name, "dataset_capture")

        if "app" in sys.modules:
            cls.app_mod = importlib.reload(sys.modules["app"])
        else:
            import app as app_mod
            cls.app_mod = app_mod
        cls.client = cls.app_mod.app.test_client()

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmpdir.cleanup()

    def test_open_routes_accessible_and_all_18_protected_routes_blocked_when_locked(self):
        protected_routes = [
            ("POST", "/api/set_source", {"source": "simulated"}),
            ("POST", "/api/set_exposure", {"exposure_ms": 30}),
            ("POST", "/api/set_rotation", {"rotation": 180}),
            ("POST", "/api/set_confidence", {"confidence": 0.38}),
            ("POST", "/api/set_expected_pouches", {"expected_pouches": 22}),
            ("POST", "/api/set_lens", {"brightness": 5}),
            ("POST", "/api/wb/mode", {"mode": "LOCKED"}),
            ("POST", "/api/wb/calibrate", {"roi": [0.1, 0.1, 0.2, 0.2]}),
            ("POST", "/api/wb/lock_current", {"name": "test"}),
            ("POST", "/api/wb/auto_lock", {"name": "test"}),
            ("POST", "/api/wb/select_profile", {"profile_id": None}),
            ("DELETE", "/api/wb/profiles/999", None),
            ("POST", "/api/wb/preset", {"preset": "dairy"}),
            ("POST", "/api/wb/config", {"legacy_pipeline": False}),
            ("POST", "/api/toggle_roi", {"enabled": True}),
            ("POST", "/api/toggle_detection", {"target": "pouch", "enabled": True}),
            ("POST", "/api/set_overlay_details", {"enabled": True}),
            ("POST", "/api/reset_tripwire", {}),
            ("POST", "/api/shift/new", {}),
            ("POST", "/api/shift/reset_all", {}),
            ("GET", "/api/email/status", None),
            ("POST", "/api/email/send_test", {}),
            ("POST", "/api/dataset/start", {"target_count": 10}),
            ("POST", "/api/dataset/stop", {}),
            ("POST", "/api/dataset/cleanup", {}),
        ]
        self.assertEqual(len(protected_routes), 25)

        # 1. Before PIN is configured: every protected route returns 403 PIN_NOT_CONFIGURED
        for method, path, body in protected_routes:
            r = self.client.open(path, method=method, json=body, headers=CSRF_HEADERS)
            self.assertEqual(
                r.status_code, 403, f"{method} {path} should return 403 without PIN configured"
            )
            self.assertEqual(r.get_json()["error"], PIN_NOT_CONFIGURED_MSG)

        # 2. Configure PIN; while locked, every protected route returns 401
        self.app_mod.auth_manager.set_pin("567890")
        for method, path, body in protected_routes:
            r = self.client.open(path, method=method, json=body, headers=CSRF_HEADERS)
            self.assertEqual(
                r.status_code, 401, f"{method} {path} should return 401 while locked"
            )

        # 3. Open GET endpoints stay 200 while locked
        for open_path in (
            "/",
            "/api/status",
            "/api/shift/summary",
            "/api/wb/state",
            "/api/shift/export.csv",
            "/api/shift/export.pdf",
            "/api/auth/status",
        ):
            r = self.client.get(open_path)
            self.assertEqual(r.status_code, 200, f"GET {open_path} must remain open while locked")

        # 4. Unlock and verify a state-changing route now succeeds
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "567890"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        r_ok = self.client.post("/api/toggle_roi", json={"enabled": True}, headers=CSRF_HEADERS)
        self.assertEqual(r_ok.status_code, 200)

    def test_db_write_error_sets_badge_and_reconciles_totals_after_retry(self):
        """
        Fix 2 end-to-end: when record_crate_audit fails, /api/status reports db_write_error=True,
        on-screen totals stay reconciled with SQLite (0 crates), and flushing after DB recovery
        commits the queued crate and clears the badge.
        """
        sl = self.app_mod.shift_logger
        # Simulate optimistic increment in counting_engine followed by DB write failure
        with self.app_mod.counting_lock:
            self.app_mod.counting_engine.total_counted_crates += 1
            self.app_mod.counting_engine.total_counted_pouches += 20

        with sl._connect() as conn:
            conn.execute(
                """
                CREATE TRIGGER app_block_writes
                BEFORE INSERT ON crate_audits
                BEGIN
                    SELECT RAISE(ABORT, 'simulated_io_error');
                END;
                """
            )

        ev = {
            "crate_type": "crate",
            "pouch_count": 20,
            "pouch_green": 20,
            "pouch_orange": 0,
            "pouch_purple": 0,
            "track_id": 42,
            "confidence": 0.94,
            "expected_pouches": 20,
            "low_confidence": False,
        }
        ok = self.app_mod.persist_crossed_crate_event(ev)
        self.assertFalse(ok)

        status = self.client.get("/api/status").get_json()
        self.assertTrue(status["db_health"]["db_write_error"])
        self.assertEqual(status["db_health"]["pending_count"], 1)
        # Displayed totals stay reconciled with SQLite (0, not 1!)
        self.assertEqual(status["total_counted_crates"], sl.get_active_shift()["total_crates"])
        self.assertEqual(status["total_counted_pouches"], sl.get_active_shift()["total_pouches"])

        # Remove trigger (DB recovers) and trigger retry flush
        with sl._connect() as conn:
            conn.execute("DROP TRIGGER app_block_writes")

        flush_res = self.app_mod.flush_pending_crate_audits()
        self.assertTrue(flush_res["ok"])
        self.assertEqual(flush_res["flushed"], 1)

        status_after = self.client.get("/api/status").get_json()
        self.assertFalse(status_after["db_health"]["db_write_error"])
        self.assertEqual(status_after["db_health"]["pending_count"], 0)
        self.assertEqual(status_after["total_counted_crates"], 1)
        self.assertEqual(status_after["total_counted_pouches"], 20)
        self.assertEqual(status_after["total_counted_crates"], sl.get_active_shift()["total_crates"])

    def test_set_expected_pouches_persists_and_validates(self):
        self.app_mod.auth_manager.set_pin("246810")
        r_unlock = self.client.post("/api/auth/unlock", json={"pin": "246810"}, headers=CSRF_HEADERS)
        self.assertEqual(r_unlock.status_code, 200)

        # Invalid values rejected with 400
        self.assertEqual(
            self.client.post("/api/set_expected_pouches", json={"expected_pouches": 0}, headers=CSRF_HEADERS).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/set_expected_pouches", json={"expected_pouches": 99}, headers=CSRF_HEADERS).status_code,
            400,
        )

        # Valid update -> updates engine, status, and persists in camera_config.json
        r_ok = self.client.post("/api/set_expected_pouches", json={"expected_pouches": 22}, headers=CSRF_HEADERS)
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.get_json()["expected_pouches"], 22)
        self.assertEqual(self.app_mod.counting_engine.expected_pouches, 22)
        self.assertEqual(self.client.get("/api/status").get_json()["expected_pouches"], 22)
        self.assertEqual(self.app_mod._load_expected_pouches(), 22)

    def test_date_time_range_export_routes_open_and_validated(self):
        # Range exports remain accessible without unlocking supervisor session
        r_csv = self.client.get("/api/shift/export.csv?start=2026-12-24T06:00&end=2026-12-28T23:59")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn(b"DATE/TIME RANGE", r_csv.data)

        r_pdf = self.client.get("/api/shift/export.pdf?start=2026-12-24T06:00&end=2026-12-28T23:59")
        self.assertEqual(r_pdf.status_code, 200)
        self.assertTrue(r_pdf.data.startswith(b"%PDF-"))

        # Inverted range returns HTTP 400
        r_bad = self.client.get("/api/shift/export.csv?start=2026-12-28T10:00&end=2026-12-24T10:00")
        self.assertEqual(r_bad.status_code, 400)

    def test_status_contains_no_email_addresses_and_send_test_rejects_invalid_override(self):
        """Issues 4 & 5: /api/status leaks zero email addresses; /api/email/status requires PIN; invalid override -> 400 & no send."""
        import json
        import email_reporter as er

        er.save_email_config(
            {
                "enabled": True,
                "smtp_host": "smtp.secret.example",
                "smtp_port": 587,
                "smtp_user": "sender@example.com",
                "smtp_password": "pw",
                "from_addr": "sender@example.com",
                "recipients": ["manager1@example.com", "manager2@example.com"],
            },
            config_path=self.app_mod.daily_email_reporter.config_path,
        )

        # Unauthenticated GET /api/status must contain NO email addresses or SMTP host
        st = self.client.get("/api/status").get_json()
        raw_status = json.dumps(st)
        self.assertNotIn("@", raw_status)
        self.assertNotIn("manager1", raw_status)
        self.assertNotIn("smtp.secret.example", raw_status)
        self.assertEqual(
            set(st["daily_email"].keys()),
            {"enabled", "configured", "pending_count", "recipient_count", "last_sent_date", "last_sent_at", "has_error"},
        )
        self.assertEqual(st["daily_email"]["recipient_count"], 2)

        # Unlock supervisor session -> GET /api/email/status returns full details
        self.app_mod.auth_manager.set_pin("246810")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "246810"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        adm = self.client.get("/api/email/status", headers=CSRF_HEADERS)
        self.assertEqual(adm.status_code, 200)
        adm_json = adm.get_json()
        self.assertEqual(adm_json["recipients"], ["manager1@example.com", "manager2@example.com"])
        self.assertEqual(adm_json["smtp_host"], "smtp.secret.example")

        # Invalid or missing recipients on /api/email/send_test -> HTTP 400 and smtp_sender NEVER called
        sent = []
        orig_sender = self.app_mod.daily_email_reporter._smtp_sender
        self.app_mod.daily_email_reporter._smtp_sender = lambda msg, cfg: sent.append(msg)
        try:
            for payload in (
                {},
                {"recipients": []},
                {"recipients": ["not-an-email"]},
                {"recipients": ["ok@example.com", "bad-typo"]},
            ):
                r = self.client.post("/api/email/send_test", json=payload, headers=CSRF_HEADERS)
                self.assertEqual(r.status_code, 400, f"Expected 400 for payload {payload!r}")
            self.assertEqual(len(sent), 0)
        finally:
            self.app_mod.daily_email_reporter._smtp_sender = orig_sender

    def test_overlay_details_default_clean_and_display_only_copy(self):
        """Backend overlay defaults to clean, requires supervisor unlock, and draws strictly on a copy."""
        from types import SimpleNamespace
        from unittest import mock
        import numpy as np

        self.assertFalse(self.app_mod.overlay_details)
        st = self.client.get("/api/status").get_json()
        self.assertFalse(st["overlay_details"])

        # Unlock and toggle overlay_details on/off
        self.app_mod.auth_manager.set_pin("246810")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "246810"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        r_on = self.client.post("/api/set_overlay_details", json={"enabled": True}, headers=CSRF_HEADERS)
        self.assertEqual(r_on.status_code, 200)
        self.assertTrue(r_on.get_json()["overlay_details"])
        self.assertTrue(self.app_mod.overlay_details)

        # Verify process_frame_detections never mutates input frame in either mode
        raw = np.full((720, 1280, 3), 40, dtype=np.uint8)
        raw_snapshot = raw.copy()

        fake_boxes = [
            SimpleNamespace(xyxy=[[200, 120, 700, 320]], cls=[0], conf=[0.95]),
            SimpleNamespace(xyxy=[[240, 160, 290, 220]], cls=[3], conf=[0.91]),
        ]

        class _FakeBoxes:
            id = [SimpleNamespace(item=lambda: 1), SimpleNamespace(item=lambda: 2)]
            def __iter__(self):
                return iter(fake_boxes)

        fake_result = SimpleNamespace(boxes=_FakeBoxes())
        fake_model = SimpleNamespace(
            names={0: "crate", 1: "empty_tray", 2: "pouch_green", 3: "pouch_orange", 4: "pouch_purple"},
            track=lambda *a, **kw: [fake_result],
        )

        with mock.patch.object(self.app_mod, "yolo_model", fake_model):
            self.app_mod.overlay_details = False
            clean_out, _ = self.app_mod.process_frame_detections(raw)
            self.assertTrue(np.array_equal(raw, raw_snapshot))

            self.app_mod.overlay_details = True
            detail_out, _ = self.app_mod.process_frame_detections(raw)
            self.assertTrue(np.array_equal(raw, raw_snapshot))
            # Detailed mode draws the top HUD bar; clean mode leaves top bar untouched
            self.assertFalse(np.array_equal(clean_out, detail_out))
            self.assertTrue(np.array_equal(clean_out[:20, :100], raw_snapshot[:20, :100]))
            self.assertFalse(np.array_equal(detail_out[:20, :100], raw_snapshot[:20, :100]))

        # Restore default clean mode
        self.app_mod.overlay_details = False


if __name__ == "__main__":
    unittest.main()

