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

    def test_csrf_header_required_and_session_inactivity_timeout(self):
        self.mgr.set_pin("4829")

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
            "/api/auth/unlock", json={"pin": "4829"}, headers=CSRF_HEADERS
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
        self.mgr.set_pin("1357")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "1357"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/api/auth/lock", headers=CSRF_HEADERS).status_code, 200
        )
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 401
        )

    def test_rate_limit_five_failures_locks_out_for_60s(self):
        self.mgr.set_pin("90210")

        for attempt in range(4):
            r = self.client.post(
                "/api/auth/unlock", json={"pin": "00000"}, headers=CSRF_HEADERS
            )
            self.assertEqual(r.status_code, 401, f"Attempt {attempt + 1} should return 401")

        # 5th failure triggers 60s lockout
        r5 = self.client.post(
            "/api/auth/unlock", json={"pin": "00000"}, headers=CSRF_HEADERS
        )
        self.assertEqual(r5.status_code, 429)
        self.assertEqual(r5.get_json()["code"], "LOCKED_OUT")
        self.assertGreaterEqual(r5.get_json()["lockout_remaining_s"], 59)

        # Even the right PIN is blocked during the 60s lockout
        self.clock.advance(30)
        r_blocked = self.client.post(
            "/api/auth/unlock", json={"pin": "90210"}, headers=CSRF_HEADERS
        )
        self.assertEqual(r_blocked.status_code, 429)

        # After 60s elapses, right PIN succeeds
        self.clock.advance(31)
        r_ok = self.client.post(
            "/api/auth/unlock", json={"pin": "90210"}, headers=CSRF_HEADERS
        )
        self.assertEqual(r_ok.status_code, 200)

    def test_live_pin_reload_on_mtime_change_without_restart(self):
        self.mgr.set_pin("1111")
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "1111"}, headers=CSRF_HEADERS).status_code,
            200,
        )

        # Simulate external `python app.py --set-pin` writing a new hash to auth.json
        ext_mgr = SupervisorAuthManager(
            auth_path=self.auth_path,
            secret_path=self.secret_path,
            time_fn=self.clock,
        )
        ext_mgr.set_pin("9999")
        # Guarantee distinct mtime_ns even on fast filesystems
        st = os.stat(self.auth_path)
        os.utime(self.auth_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

        # Existing session from old PIN is invalidated without restart
        self.assertEqual(
            self.client.post("/api/protected", headers=CSRF_HEADERS).status_code, 401
        )
        # Old PIN is rejected; new PIN unlocks immediately
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "1111"}, headers=CSRF_HEADERS).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/auth/unlock", json={"pin": "9999"}, headers=CSRF_HEADERS).status_code,
            200,
        )


class TestAppRouteProtectionSweep(unittest.TestCase):
    """Imports real Flask app with VISION_SKIP_RUNTIME=1 and sweeps all open & protected routes."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls._orig_env = {
            k: os.environ.get(k)
            for k in ("VISION_SKIP_RUNTIME", "VISION_AUTH_PATH", "VISION_SECRET_KEY_PATH", "SHIFT_DB_PATH")
        }
        os.environ["VISION_SKIP_RUNTIME"] = "1"
        os.environ["VISION_AUTH_PATH"] = os.path.join(cls.tmpdir.name, "auth.json")
        os.environ["VISION_SECRET_KEY_PATH"] = os.path.join(cls.tmpdir.name, "secret.key")
        os.environ["SHIFT_DB_PATH"] = os.path.join(cls.tmpdir.name, "shifts.db")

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
            ("POST", "/api/reset_tripwire", {}),
            ("POST", "/api/shift/new", {}),
            ("POST", "/api/shift/reset_all", {}),
        ]
        self.assertEqual(len(protected_routes), 18)

        # 1. Before PIN is configured: every protected route returns 403 PIN_NOT_CONFIGURED
        for method, path, body in protected_routes:
            r = self.client.open(path, method=method, json=body, headers=CSRF_HEADERS)
            self.assertEqual(
                r.status_code, 403, f"{method} {path} should return 403 without PIN configured"
            )
            self.assertEqual(r.get_json()["error"], PIN_NOT_CONFIGURED_MSG)

        # 2. Configure PIN; while locked, every protected route returns 401
        self.app_mod.auth_manager.set_pin("5678")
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
            self.client.post("/api/auth/unlock", json={"pin": "5678"}, headers=CSRF_HEADERS).status_code,
            200,
        )
        r_ok = self.client.post("/api/toggle_roi", json={"enabled": True}, headers=CSRF_HEADERS)
        self.assertEqual(r_ok.status_code, 200)


if __name__ == "__main__":
    unittest.main()
