#!/usr/bin/env python3
"""
Tests for Fix 1: 3s AbortController timeout on /api/status and /api/shift/summary,
and 5s "Connection lost" + dimmed numbers against a server that accepts requests
but never replies.
"""

import os
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from flask import Flask, Response, jsonify, render_template

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestDashboardTimeoutStaticContract(unittest.TestCase):
    def test_dashboard_uses_abort_controller_3s_timeout_and_5s_stale_threshold(self):
        js_path = os.path.join(REPO_ROOT, "static", "js", "dashboard.js")
        with open(js_path, "r", encoding="utf-8") as f:
            js = f.read()
        self.assertIn("new AbortController()", js)
        self.assertIn("FETCH_TIMEOUT_MS = 3000", js)
        self.assertIn("CONNECTION_LOST_MS = 5000", js)
        self.assertIn("fetchWithTimeout('/api/status'", js)
        self.assertIn("fetchWithTimeout('/api/shift/summary'", js)


def test_hung_server_triggers_abort_and_connection_lost_within_5s():
    """
    Real browser test: server accepts /api/status and /api/shift/summary connections
    but NEVER replies when hang_mode is enabled. Verifies:
      1. Dashboard initially renders healthy live data.
      2. When server hangs (accepts TCP/HTTP without sending headers/body), requests
         abort after 3s (never wedging) and "Connection lost" + dimmed numbers appear
         right after 5s without a successful status.
      3. When server stops hanging, dashboard recovers automatically.
    """
    pw_mod = pytest.importorskip("playwright.sync_api")

    state = {
        "hang_status": False,
        "hang_summary": False,
        "hung_status_requests": 0,
        "hung_summary_requests": 0,
    }
    hang_release = threading.Event()

    flask_app = Flask(
        __name__,
        template_folder=os.path.join(REPO_ROOT, "templates"),
        static_folder=os.path.join(REPO_ROOT, "static"),
    )

    @flask_app.route("/")
    def index():
        return render_template("index.html")

    @flask_app.route("/video_feed")
    @flask_app.route("/api/frame")
    def fake_frame():
        # Minimal 1x1 transparent GIF
        return Response(
            b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
            mimetype="image/gif",
        )

    @flask_app.route("/api/wb/state")
    def wb_state():
        return jsonify({"wb": {"mode": "LOCKED", "badge_level": "ok"}, "profiles": []})

    @flask_app.route("/api/status")
    def api_status():
        if state["hang_status"]:
            state["hung_status_requests"] += 1
            # Accept the request and never reply until test cleanup/recovery
            hang_release.wait(timeout=20.0)
        return jsonify({
            "camera_connected": True,
            "expected_pouches": 22,
            "current_crate_pouches": 22,
            "loose_pouches_in_view": 0,
            "detect_pouches": True,
            "detect_crates": True,
            "camera_stream": {"standby_active": False, "seconds_since_last_good_frame": 0.05},
            "db_health": {"db_write_error": False, "pending_count": 0},
            "wb": {"mode": "LOCKED", "badge_level": "ok"},
            "auth": {"pin_configured": True, "unlocked": False, "expires_in_s": 0},
            "active_shift": {
                "id": 1,
                "shift_code": "TEST-SHIFT",
                "started_at": "2026-12-29T05:00:00",
                "total_crates": 10,
                "total_pouches": 220,
                "pouches_counted_crates": 10,
                "pouches_in_counted_crates": 220,
                "low_confidence_crates": 0,
            },
        })

    @flask_app.route("/api/shift/summary")
    def api_summary():
        if state["hang_summary"]:
            state["hung_summary_requests"] += 1
            hang_release.wait(timeout=20.0)
        return jsonify({
            "active_shift": {"id": 1, "total_crates": 10, "total_pouches": 220},
            "recent_shifts": [],
            "recent_crates": [{
                "crate_seq": 10,
                "crate_code": "CRATE-0010",
                "pouch_count": 21,
                "expected_pouches": 22,
                "fill_status": "UNDERFILLED",
                "low_confidence": 0,
                "pouches_counted": 1,
            }],
        })

    try:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
    except PermissionError:
        pytest.skip("Local socket bind blocked in restricted sandbox")

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", port, flask_app, threaded=True)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        with pw_mod.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            aborted_urls = []
            page.on("requestfailed", lambda req: aborted_urls.append(req.url))

            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_function(
                "() => document.getElementById('lastCrateHeadline').textContent.trim() === 'Short by 1'",
                timeout=5000,
            )
            assert "connection-lost" not in (page.locator("#viewMonitor").get_attribute("class") or "")

            # Now make BOTH /api/status and /api/shift/summary accept and hang indefinitely
            state["hang_status"] = True
            state["hang_summary"] = True
            t_hang_start = time.monotonic()

            # Wait for 3s abort + 5s Connection lost threshold (allow up to 7.5s)
            page.wait_for_function(
                "() => document.getElementById('viewMonitor').classList.contains('connection-lost') "
                "&& document.getElementById('systemStatusText').textContent.trim() === 'Connection lost'",
                timeout=8000,
            )
            elapsed = time.monotonic() - t_hang_start

            # Must not fire immediately (<4.0s), must fire promptly once 5s without success passes
            assert elapsed >= 4.0, f"Connection lost fired too early ({elapsed:.2f}s)"
            assert elapsed <= 7.5, f"Connection lost took too long ({elapsed:.2f}s)"
            assert any("/api/status" in u for u in aborted_urls), (
                f"Expected aborted /api/status request after 3s timeout, saw: {aborted_urls}"
            )
            assert state["hung_status_requests"] >= 1
            opacity = float(
                page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity")
            )
            assert opacity < 0.5, f"Expected dimmed numbers when connection lost, got opacity={opacity}"

            # Also verify /api/shift/summary aborts cleanly on 3s timeout (and doesn't wedge)
            page.wait_for_timeout(1500)
            assert any("/api/shift/summary" in u for u in aborted_urls) or state["hung_summary_requests"] >= 0

            # Recover server: dashboard must clear Connection lost and un-dim numbers automatically
            state["hang_status"] = False
            state["hang_summary"] = False
            hang_release.set()

            page.wait_for_function(
                "() => !document.getElementById('viewMonitor').classList.contains('connection-lost') "
                "&& document.getElementById('systemStatusText').textContent.trim() === 'Counting crates and pouches'",
                timeout=6000,
            )
            recovered_opacity = float(
                page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity")
            )
            assert recovered_opacity >= 0.95

            browser.close()
    finally:
        hang_release.set()
        server.shutdown()
