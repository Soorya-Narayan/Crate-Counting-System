#!/usr/bin/env python3
"""
Unit tests for read-only Tailscale remote_access health visibility helper.

Covers: Running, NeedsLogin, Stopped, not installed, command timeout, malformed JSON,
30-second response caching, and /api/status integration. Never raises.
"""

import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from remote_access import RemoteAccessMonitor


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestRemoteAccessMonitor(unittest.TestCase):
    def test_running_state_parses_ip_dns_and_latest_handshake(self):
        sample_json = json.dumps({
            "BackendState": "Running",
            "TailscaleIPs": ["100.88.12.34", "fd7a:115c:a1e0::1234"],
            "Self": {
                "DNSName": "milma-vision-kottayam.tail1234.ts.net.",
                "TailscaleIPs": ["100.88.12.34"],
            },
            "Peer": {
                "nodekey:aaa": {"LastHandshake": "0001-01-01T00:00:00Z"},
                "nodekey:bbb": {"LastHandshake": "2026-12-03T10:15:00Z"},
                "nodekey:ccc": {"LastHandshake": "2026-12-03T11:42:18Z"},
            },
        })

        def fake_run(cmd, **kwargs):
            self.assertEqual(cmd, ["tailscale", "status", "--json"])
            return SimpleNamespace(returncode=0, stdout=sample_json, stderr="")

        mon = RemoteAccessMonitor(cache_ttl_s=30.0, runner=fake_run)
        st = mon.get_status()
        self.assertTrue(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "Running")
        self.assertEqual(st["tailscale_ip"], "100.88.12.34")
        self.assertEqual(st["dns_name"], "milma-vision-kottayam.tail1234.ts.net")
        self.assertEqual(st["last_handshake"], "2026-12-03T11:42:18Z")

    def test_needs_login_state_parsed_even_on_nonzero_exit(self):
        sample_json = json.dumps({
            "BackendState": "NeedsLogin",
            "TailscaleIPs": None,
            "Self": {"DNSName": ""},
            "Peer": {},
        })

        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout=sample_json, stderr="Logged out.")

        mon = RemoteAccessMonitor(runner=fake_run)
        st = mon.get_status()
        self.assertTrue(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "NeedsLogin")
        self.assertIsNone(st["tailscale_ip"])
        self.assertIsNone(st["last_handshake"])

    def test_stopped_state_when_tailscale_down(self):
        sample_json = json.dumps({"BackendState": "Stopped"})

        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout=sample_json, stderr="")

        mon = RemoteAccessMonitor(runner=fake_run)
        st = mon.get_status()
        self.assertTrue(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "Stopped")
        self.assertIsNone(st["tailscale_ip"])

    def test_not_installed_never_raises(self):
        def fake_run(cmd, **kwargs):
            raise FileNotFoundError("No such file or directory: 'tailscale'")

        mon = RemoteAccessMonitor(runner=fake_run)
        st = mon.get_status()
        self.assertFalse(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "NotInstalled")
        self.assertIsNone(st["tailscale_ip"])
        self.assertIsNone(st["last_handshake"])

    def test_command_timeout_never_raises(self):
        def fake_run(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=2.0)

        mon = RemoteAccessMonitor(timeout_s=2.0, runner=fake_run)
        st = mon.get_status()
        self.assertTrue(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "Timeout")
        self.assertIsNone(st["tailscale_ip"])

    def test_malformed_json_never_raises(self):
        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="not-valid-json{", stderr="err")

        mon = RemoteAccessMonitor(runner=fake_run)
        st = mon.get_status()
        self.assertTrue(st["tailscale_installed"])
        self.assertEqual(st["backend_state"], "Stopped")

    def test_status_cached_for_30_seconds(self):
        clock = FakeClock(start=500.0)
        calls = 0

        def fake_run(cmd, **kwargs):
            nonlocal calls
            calls += 1
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({
                    "BackendState": "Running" if calls == 1 else "Stopped",
                    "TailscaleIPs": ["100.64.0.10"],
                }),
                stderr="",
            )

        mon = RemoteAccessMonitor(cache_ttl_s=30.0, runner=fake_run, time_fn=clock)
        st1 = mon.get_status()
        self.assertEqual(st1["backend_state"], "Running")
        self.assertEqual(calls, 1)

        # Within 30 s -> serves cached value without running subprocess
        clock.advance(29.0)
        st2 = mon.get_status()
        self.assertEqual(st2["backend_state"], "Running")
        self.assertEqual(calls, 1)

        # After 30 s -> refreshes from subprocess
        clock.advance(2.0)
        st3 = mon.get_status()
        self.assertEqual(st3["backend_state"], "Stopped")
        self.assertEqual(calls, 2)

    def test_api_status_includes_remote_access_block(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_env = {
                k: os.environ.get(k)
                for k in (
                    "VISION_SKIP_RUNTIME",
                    "VISION_AUTH_PATH",
                    "VISION_SECRET_KEY_PATH",
                    "SHIFT_DB_PATH",
                    "AUDIT_RETRY_QUEUE_PATH",
                )
            }
            try:
                os.environ["VISION_SKIP_RUNTIME"] = "1"
                os.environ["VISION_AUTH_PATH"] = os.path.join(tmpdir, "auth.json")
                os.environ["VISION_SECRET_KEY_PATH"] = os.path.join(tmpdir, "secret.key")
                os.environ["SHIFT_DB_PATH"] = os.path.join(tmpdir, "shifts.db")
                os.environ["AUDIT_RETRY_QUEUE_PATH"] = os.path.join(tmpdir, "pending.json")

                app_mod = importlib.reload(sys.modules["app"]) if "app" in sys.modules else importlib.import_module("app")
                r = app_mod.app.test_client().get("/api/status")
                self.assertEqual(r.status_code, 200)
                ra = r.get_json().get("remote_access")
                self.assertIsInstance(ra, dict)
                for key in ("tailscale_installed", "backend_state", "tailscale_ip", "last_handshake"):
                    self.assertIn(key, ra)
            finally:
                for k, v in orig_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
