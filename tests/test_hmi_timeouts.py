#!/usr/bin/env python3
"""
Browser & contract tests for dashboard.js resilience:
  1. 3s AbortController timeout active through body read & JSON parse on /api/status and /api/shift/summary.
  2. Server accepting requests without replying -> 5s "Connection lost" + dimmed numbers + recovery.
  3. Server sending 200 OK headers and stalling midway through the body -> 3s abort & self-resuming polling
     for both /api/status and /api/shift/summary.
  4. /api/shift/summary failing for 10s while /api/status still works -> Last crate card & Last 20 strip
     dimmed, red fault state removed, "Crate results not updating" shown, cleared on next success.
"""

import os
import socket
import threading
import time
import unittest

import pytest
from flask import Flask, Response, jsonify, render_template

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIF_1X1 = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff"
    b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


class TestDashboardTimeoutStaticContract(unittest.TestCase):
    def test_dashboard_uses_abort_controller_3s_timeout_through_json_parse_and_stale_thresholds(self):
        js_path = os.path.join(REPO_ROOT, "static", "js", "dashboard.js")
        with open(js_path, "r", encoding="utf-8") as f:
            js = f.read()
        self.assertIn("new AbortController()", js)
        self.assertIn("FETCH_TIMEOUT_MS = 3000", js)
        self.assertIn("CONNECTION_LOST_MS = 5000", js)
        self.assertIn("SUMMARY_STALE_MS = 10000", js)
        self.assertIn("fetchJsonWithTimeout('/api/status'", js)
        self.assertIn("fetchJsonWithTimeout('/api/shift/summary'", js)
        # Ensure res.json() runs inside the try block before finally clears the timer
        fn_start = js.index("async function fetchJsonWithTimeout")
        fn_snippet = js[fn_start:fn_start + 700]
        self.assertLess(fn_snippet.index("await res.json()"), fn_snippet.index("clearTimeout(timerId)"))


def _make_base_status(total_crates=10, total_pouches=220):
    return {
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
            "total_crates": total_crates,
            "total_pouches": total_pouches,
            "pouches_counted_crates": total_crates,
            "pouches_in_counted_crates": total_pouches,
            "low_confidence_crates": 0,
        },
    }


def _make_summary(crate_seq=10, pouch_count=21, expected=22):
    fs = "FILLED" if pouch_count == expected else ("UNDERFILLED" if pouch_count < expected else "OVERFILLED")
    return {
        "active_shift": {"id": 1, "total_crates": crate_seq, "total_pouches": crate_seq * 22},
        "recent_shifts": [],
        "recent_crates": [{
            "crate_seq": crate_seq,
            "crate_code": f"CRATE-{crate_seq:04d}",
            "pouch_count": pouch_count,
            "expected_pouches": expected,
            "fill_status": fs,
            "low_confidence": 0,
            "pouches_counted": 1,
        }],
    }


def _start_test_server(flask_app):
    try:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
    except PermissionError:
        pytest.skip("Local socket bind blocked in restricted sandbox")

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", port, flask_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def _create_base_flask_app():
    app = Flask(
        __name__,
        template_folder=os.path.join(REPO_ROOT, "templates"),
        static_folder=os.path.join(REPO_ROOT, "static"),
    )

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/video_feed")
    @app.route("/api/frame")
    def fake_frame():
        return Response(GIF_1X1, mimetype="image/gif")

    @app.route("/api/wb/state")
    def wb_state():
        return jsonify({"wb": {"mode": "LOCKED", "badge_level": "ok"}, "profiles": []})

    return app


def test_hung_server_triggers_abort_and_connection_lost_within_5s():
    """
    Server accepts /api/status and /api/shift/summary connections without replying:
    requests abort at 3s and "Connection lost" + dimmed numbers appear at 5s,
    then clear automatically on recovery.
    """
    pw_mod = pytest.importorskip("playwright.sync_api")
    state = {"hang_status": False, "hang_summary": False, "hung_status_requests": 0}
    hang_release = threading.Event()

    flask_app = _create_base_flask_app()

    @flask_app.route("/api/status")
    def api_status():
        if state["hang_status"]:
            state["hung_status_requests"] += 1
            hang_release.wait(timeout=20.0)
        return jsonify(_make_base_status())

    @flask_app.route("/api/shift/summary")
    def api_summary():
        if state["hang_summary"]:
            hang_release.wait(timeout=20.0)
        return jsonify(_make_summary(10, 21, 22))

    server, port = _start_test_server(flask_app)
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

            state["hang_status"] = True
            state["hang_summary"] = True
            t_hang_start = time.monotonic()

            page.wait_for_function(
                "() => document.getElementById('viewMonitor').classList.contains('connection-lost') "
                "&& document.getElementById('systemStatusText').textContent.trim() === 'Connection lost'",
                timeout=8000,
            )
            elapsed = time.monotonic() - t_hang_start
            assert 4.0 <= elapsed <= 7.5, f"Unexpected Connection lost elapsed time: {elapsed:.2f}s"
            assert any("/api/status" in u for u in aborted_urls)
            assert state["hung_status_requests"] >= 1
            assert float(page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity")) < 0.5

            state["hang_status"] = False
            state["hang_summary"] = False
            hang_release.set()

            page.wait_for_function(
                "() => !document.getElementById('viewMonitor').classList.contains('connection-lost') "
                "&& document.getElementById('systemStatusText').textContent.trim() === 'Counting crates and pouches'",
                timeout=6000,
            )
            assert float(page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity")) >= 0.95
            browser.close()
    finally:
        hang_release.set()
        server.shutdown()


def test_midway_stalled_reply_aborts_and_polling_resumes():
    """
    Server sends HTTP 200 headers + partial JSON body and stalls forever midway through
    the response body. Verifies the 3s timeout stays active through res.json() and
    polling resumes by itself for BOTH /api/status and /api/shift/summary.
    """
    pw_mod = pytest.importorskip("playwright.sync_api")
    lock = threading.Lock()
    state = {
        "stall_next_status": 0,
        "stall_next_summary": 0,
        "stalled_status_hits": 0,
        "stalled_summary_hits": 0,
        "total_crates": 10,
        "summary_pouch_count": 21,
    }
    release_stalls = threading.Event()
    flask_app = _create_base_flask_app()

    @flask_app.route("/api/status")
    def api_status():
        with lock:
            should_stall = state["stall_next_status"] > 0
            if should_stall:
                state["stall_next_status"] -= 1
                state["stalled_status_hits"] += 1
            crates_now = state["total_crates"]

        if should_stall:
            def _stalled_status_body():
                # Send partial JSON chunk right away so fetch() resolves with HTTP 200 headers,
                # then stall before completing the body.
                yield '{"camera_connected": true, "active_shift": {"total_crates": '
                release_stalls.wait(timeout=20.0)
            return Response(_stalled_status_body(), status=200, mimetype="application/json")

        return jsonify(_make_base_status(total_crates=crates_now, total_pouches=crates_now * 22))

    @flask_app.route("/api/shift/summary")
    def api_summary():
        with lock:
            should_stall = state["stall_next_summary"] > 0
            if should_stall:
                state["stall_next_summary"] -= 1
                state["stalled_summary_hits"] += 1
            crates_now = state["total_crates"]
            pouch_cnt = state["summary_pouch_count"]

        if should_stall:
            def _stalled_summary_body():
                yield '{"recent_crates": [{"crate_seq": 11, "pouch_count": '
                release_stalls.wait(timeout=20.0)
            return Response(_stalled_summary_body(), status=200, mimetype="application/json")

        return jsonify(_make_summary(crates_now, pouch_cnt, 22))

    server, port = _start_test_server(flask_app)
    try:
        with pw_mod.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_function(
                "() => document.getElementById('shiftCratesBig').textContent.trim() === '10' "
                "&& document.getElementById('lastCrateHeadline').textContent.trim() === 'Short by 1'",
                timeout=5000,
            )

            # 1. Stall /api/status midway after 200 headers; next poll must resume and show 11 crates
            with lock:
                state["stall_next_status"] = 1
                state["total_crates"] = 11
            t0 = time.monotonic()
            page.wait_for_function(
                "() => document.getElementById('shiftCratesBig').textContent.trim() === '11'",
                timeout=7000,
            )
            dt_status = time.monotonic() - t0
            assert state["stalled_status_hits"] == 1
            assert 2.5 <= dt_status <= 6.5, f"Expected ~3s abort then self-resume for /api/status, got {dt_status:.2f}s"

            # 2. Stall /api/shift/summary midway after 200 headers; next poll must resume and show "Full"
            with lock:
                state["stall_next_summary"] = 1
                state["total_crates"] = 12
                state["summary_pouch_count"] = 22
            t1 = time.monotonic()
            page.wait_for_function(
                "() => document.getElementById('lastCrateHeadline').textContent.trim() === 'Full'",
                timeout=9000,
            )
            dt_summary = time.monotonic() - t1
            assert state["stalled_summary_hits"] == 1
            assert 2.5 <= dt_summary <= 8.5, f"Expected ~3s abort then self-resume for /api/shift/summary, got {dt_summary:.2f}s"

            browser.close()
    finally:
        release_stalls.set()
        server.shutdown()


def test_stale_summary_dims_crate_cards_removes_red_and_recovers():
    """
    When /api/shift/summary fails for 10s while /api/status keeps succeeding:
      - Last crate card and Last 20 strip are dimmed
      - Red fault state is removed from both card and tiles
      - "Crate results not updating" is shown
      - /api/status remains live (NOT "Connection lost")
      - Next successful /api/shift/summary clears stale state and restores red verdict.
    """
    pw_mod = pytest.importorskip("playwright.sync_api")
    state = {"fail_summary": False, "summary_pouch_count": 21, "crate_seq": 10}
    flask_app = _create_base_flask_app()

    @flask_app.route("/api/status")
    def api_status():
        return jsonify(_make_base_status(total_crates=state["crate_seq"], total_pouches=state["crate_seq"] * 22))

    @flask_app.route("/api/shift/summary")
    def api_summary():
        if state["fail_summary"]:
            return jsonify({"error": "summary unavailable"}), 503
        return jsonify(_make_summary(state["crate_seq"], state["summary_pouch_count"], 22))

    server, port = _start_test_server(flask_app)
    try:
        with pw_mod.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")

            # Wait for initial underfilled RED fault card & RED tile
            page.wait_for_function(
                "() => document.getElementById('lastCrateCard').classList.contains('state-fault') "
                "&& document.getElementById('lastCrateHeadline').textContent.trim() === 'Short by 1'",
                timeout=5000,
            )
            initial_bg = page.evaluate("() => getComputedStyle(document.getElementById('lastCrateCard')).backgroundColor")
            assert initial_bg == "rgb(196, 40, 28)", f"Expected initial fault red, got {initial_bg}"

            # Now break ONLY /api/shift/summary while /api/status stays 200 OK
            state["fail_summary"] = True
            t_fail = time.monotonic()

            page.wait_for_function(
                "() => document.getElementById('viewMonitor').classList.contains('summary-stale') "
                "&& !document.getElementById('summaryStaleNotice').classList.contains('hidden')",
                timeout=14000,
            )
            elapsed = time.monotonic() - t_fail
            assert 8.5 <= elapsed <= 13.5, f"Expected ~10s stale summary threshold, got {elapsed:.2f}s"

            # /api/status must still be live (not Connection lost)
            assert "connection-lost" not in (page.locator("#viewMonitor").get_attribute("class") or "")
            assert page.locator("#systemStatusText").inner_text().strip() == "Counting crates and pouches"

            # Red state removed from both card and fault tile; dimmed opacity; notice shown
            assert "state-fault" not in (page.locator("#lastCrateCard").get_attribute("class") or "")
            stale_card_bg = page.evaluate("() => getComputedStyle(document.getElementById('lastCrateCard')).backgroundColor")
            assert stale_card_bg != "rgb(196, 40, 28)", f"Expected red removed from card, got {stale_card_bg}"
            stale_tile_bg = page.evaluate("() => getComputedStyle(document.querySelector('.crate-tile.is-fault')).backgroundColor")
            assert stale_tile_bg != "rgb(196, 40, 28)", f"Expected red removed from tile, got {stale_tile_bg}"

            hl_opacity = float(page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity"))
            strip_opacity = float(page.evaluate("() => getComputedStyle(document.getElementById('last20CratesStrip')).opacity"))
            assert hl_opacity < 0.5 and strip_opacity < 0.5
            assert page.locator("#summaryStaleNotice").inner_text().strip() == "Crate results not updating"
            assert page.locator("#last20Sub").inner_text().strip() == "Crate results not updating"

            art_dir = os.environ.get("VISION_TEST_SCREENSHOT_DIR", "")
            if art_dir and os.path.isdir(art_dir):
                page.screenshot(path=os.path.join(art_dir, "fix_stale_summary_1440x900.png"))

            # Recover /api/shift/summary with a new fault crate ("Short by 2") -> clears stale & restores red
            state["crate_seq"] = 11
            state["summary_pouch_count"] = 20
            state["fail_summary"] = False

            page.wait_for_function(
                "() => !document.getElementById('viewMonitor').classList.contains('summary-stale') "
                "&& document.getElementById('lastCrateHeadline').textContent.trim() === 'Short by 2' "
                "&& document.getElementById('lastCrateCard').classList.contains('state-fault')",
                timeout=6000,
            )
            assert "hidden" in (page.locator("#summaryStaleNotice").get_attribute("class") or "")
            assert page.locator("#last20Sub").inner_text().strip() == "Newest at right"
            recovered_bg = page.evaluate("() => getComputedStyle(document.getElementById('lastCrateCard')).backgroundColor")
            assert recovered_bg == "rgb(196, 40, 28)"
            assert float(page.evaluate("() => getComputedStyle(document.getElementById('lastCrateHeadline')).opacity")) >= 0.95

            browser.close()
    finally:
        server.shutdown()
