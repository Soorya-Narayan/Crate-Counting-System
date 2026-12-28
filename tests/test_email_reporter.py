#!/usr/bin/env python3
"""
Unit tests for Automated Daily 05:00 AM Report Emailer (email_reporter.py).

Covers:
  - No hardcoded recipients; missing recipients treated as unconfigured with warning
  - Strict recipient validation (never falls back to real managers on typos)
  - --setup-email CLI re-prompting on invalid addresses
  - MIME email building (plain-text + HTML KPI summary, PDF + CSV / .csv.gz)
  - Mocked SMTP STARTTLS (587) and SSL (465) transport
  - 3-day SMTP outage with exponential backoff (5m -> 60m) and full recovery
  - 14-day expiration (never drops by attempt count) and non-blocking parallel jobs
  - SMTP unconfigured/disabled for 24h (0 attempt increments), then configured -> sends
  - Power-off Saturday 20:00 -> Monday 06:00 multi-day catch-up (skips empty older days,
    always queues latest day; first run after upgrade does not email old history)
  - Restart after queueing and restart after sending -> zero duplicates
  - Backwards-compatible loading of legacy pending_email_reports.json
  - Public status omits email addresses/hosts; admin status exposes full details
"""

import gzip
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_reporter as er
from shift_logger import ShiftLogger


TEST_RECIPIENTS = ["supervisor1@example.com", "plantmgr@example.com"]


class TestEmailReporter(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "shifts.db")
        self.cfg_path = os.path.join(self.tmpdir.name, "email_config.json")
        self.queue_path = os.path.join(self.tmpdir.name, "pending_email_reports.json")
        self.sl = ShiftLogger(db_path=self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def _seed_crates(self, timestamps):
        with self.sl._db() as conn:
            for idx, ts in enumerate(timestamps, 1):
                conn.execute(
                    """
                    INSERT INTO crate_audits
                        (shift_id, crate_seq, crate_code, timestamp, crate_type,
                         pouch_count, expected_pouches, fill_status, pouch_green, pouch_orange,
                         pouch_purple, track_id, confidence, low_confidence)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.sl.active_shift_id,
                        idx,
                        f"CRATE-{idx:04d}",
                        ts,
                        "crate",
                        22,
                        22,
                        "FILLED",
                        0,
                        22,
                        0,
                        idx,
                        92.0,
                        0,
                    ),
                )
            conn.commit()

    def _write_valid_config(self, recipients=None, enabled=True):
        er.save_email_config(
            {
                "enabled": enabled,
                "smtp_host": "smtp.example.com",
                "smtp_port": 587,
                "smtp_user": "vision@example.com",
                "smtp_password": "secret-app-password",
                "from_addr": "vision@example.com",
                "recipients": recipients if recipients is not None else list(TEST_RECIPIENTS),
            },
            config_path=self.cfg_path,
        )

    def test_no_hardcoded_recipients_and_missing_recipients_warns_and_unconfigured(self):
        # No hardcoded addresses exist in module defaults; unconfigured by default
        with self.assertLogs("EmailReporter", level="WARNING") as cm:
            cfg = er.load_email_config(self.cfg_path)
        self.assertFalse(cfg["configured"])
        self.assertEqual(cfg["recipients"], [])
        self.assertTrue(any("no recipients" in m.lower() for m in cm.output))

        # Even if SMTP host/user/password are set via env, missing recipients -> NOT configured
        with mock.patch.dict(
            os.environ,
            {
                "VISION_SMTP_HOST": "smtp.example.com",
                "VISION_SMTP_USER": "vision@example.com",
                "VISION_SMTP_PASSWORD": "pw",
            },
        ):
            with self.assertLogs("EmailReporter", level="WARNING"):
                cfg_no_rcpts = er.load_email_config(self.cfg_path)
            self.assertFalse(cfg_no_rcpts["configured"])
            self.assertEqual(cfg_no_rcpts["recipients"], [])

        # Save valid config -> chmod 0600 and configured=True
        self._write_valid_config()
        mode = stat.S_IMODE(os.stat(self.cfg_path).st_mode)
        self.assertEqual(mode, 0o600)

        loaded = er.load_email_config(self.cfg_path)
        self.assertTrue(loaded["configured"])
        self.assertEqual(loaded["smtp_host"], "smtp.example.com")
        self.assertEqual(loaded["smtp_port"], 587)
        self.assertFalse(loaded["use_ssl"])
        self.assertEqual(loaded["recipients"], TEST_RECIPIENTS)

        # Environment variables override file config
        with mock.patch.dict(
            os.environ,
            {
                "VISION_SMTP_HOST": "mail.override.example",
                "VISION_SMTP_PORT": "465",
                "VISION_SMTP_SSL": "true",
                "VISION_REPORT_RECIPIENTS": "ops@example.com, qa@example.com",
            },
        ):
            env_cfg = er.load_email_config(self.cfg_path)
            self.assertEqual(env_cfg["smtp_host"], "mail.override.example")
            self.assertEqual(env_cfg["smtp_port"], 465)
            self.assertTrue(env_cfg["use_ssl"])
            self.assertEqual(env_cfg["recipients"], ["ops@example.com", "qa@example.com"])

    def test_recipient_validation_rejects_typos_and_test_requires_explicit_recipients(self):
        self._write_valid_config()
        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )

        # is_test=True without explicit recipients -> ValueError, never calls sender
        with self.assertRaises(ValueError):
            reporter.send_range_report_now(
                start_ts="2026-12-27T05:00:00",
                end_ts="2026-12-28T04:59:59",
                report_date="2026-12-27",
                is_test=True,
                recipients_override=None,
            )

        # Empty or partially invalid override -> ValueError, never falls back or sends
        for bad in ([], "", ["not-an-email"], ["valid@example.com", "typo@bad"], ["a@b"]):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                reporter.send_range_report_now(
                    start_ts="2026-12-27T05:00:00",
                    end_ts="2026-12-28T04:59:59",
                    report_date="2026-12-27",
                    is_test=True,
                    recipients_override=bad,
                )
        self.assertEqual(len(sent), 0)

        # Valid explicit override sends ONLY to that override
        res = reporter.send_range_report_now(
            start_ts="2026-12-27T05:00:00",
            end_ts="2026-12-28T04:59:59",
            report_date="2026-12-27",
            is_test=True,
            recipients_override=["tester@example.com"],
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["To"], "tester@example.com")

    def test_setup_email_cli_reprompts_on_invalid_recipients(self):
        inputs = iter([
            "smtp.example.com",       # host
            "587",                    # port
            "sender@example.com",     # user
            "sender@example.com",     # from
            "not-an-email",           # invalid attempt 1
            "ok@example.com, bad@",   # invalid attempt 2 (contains invalid)
            "mgr1@example.com, mgr2@example.com",  # valid attempt 3
        ])
        with mock.patch("builtins.input", side_effect=lambda _p="": next(inputs)), \
             mock.patch("getpass.getpass", return_value="pw123"):
            rc = er.run_setup_email_cli(config_path=self.cfg_path)
        self.assertEqual(rc, 0)
        cfg = er.load_email_config(self.cfg_path)
        self.assertEqual(cfg["recipients"], ["mgr1@example.com", "mgr2@example.com"])

    def test_build_daily_report_email_attachments_and_gzip_fallback(self):
        summary = {
            "total_crates": 2,
            "filled": 1,
            "underfilled": 1,
            "overfilled": 0,
            "empty": 0,
            "low_confidence": 0,
            "total_pouches": 42,
            "pouch_green": 20,
            "pouch_orange": 22,
            "pouch_purple": 0,
        }
        msg = er.build_daily_report_email(
            from_addr="vision@example.com",
            recipients=TEST_RECIPIENTS,
            report_date="2026-12-27",
            start_ts="2026-12-27T05:00:00",
            end_ts="2026-12-28T04:59:59",
            summary=summary,
            expected_pouches=22,
            pdf_bytes=b"%PDF-1.4 mock-pdf-content",
            csv_text="header1,header2\nval1,val2\n",
        )
        self.assertIn("2026-12-27", msg["Subject"])
        self.assertIn("supervisor1@example.com", msg["To"])
        self.assertIn("plantmgr@example.com", msg["To"])

        attachments = list(msg.iter_attachments())
        self.assertEqual(
            [a.get_filename() for a in attachments],
            ["vision_daily_report_2026-12-27.pdf", "milma_daily_report_2026-12-27.csv"],
        )

        with mock.patch.object(er, "MAX_RAW_CSV_ATTACHMENT_BYTES", 10):
            gz_msg = er.build_daily_report_email(
                from_addr="vision@example.com",
                recipients=TEST_RECIPIENTS,
                report_date="2026-12-27",
                start_ts="2026-12-27T05:00:00",
                end_ts="2026-12-28T04:59:59",
                summary=summary,
                expected_pouches=22,
                pdf_bytes=b"%PDF-1.4 mock",
                csv_text="col1,col2\n" + ("1234567890,abcdefghij\n" * 5),
                is_test=True,
            )
        self.assertTrue(gz_msg["Subject"].startswith("[TEST] "))
        gz_attachments = list(gz_msg.iter_attachments())
        self.assertEqual(gz_attachments[1].get_filename(), "milma_daily_report_2026-12-27.csv.gz")
        raw_csv = gzip.decompress(gz_attachments[1].get_payload(decode=True)).decode("utf-8")
        self.assertIn("1234567890", raw_csv)

    def test_send_smtp_message_starttls_and_ssl(self):
        msg = er.build_daily_report_email(
            from_addr="vision@example.com",
            recipients=["ops@example.com"],
            report_date="2026-12-27",
            start_ts="2026-12-27T05:00:00",
            end_ts="2026-12-28T04:59:59",
            summary={},
            expected_pouches=22,
            pdf_bytes=b"%PDF-1.4",
            csv_text="a,b\n",
        )
        with mock.patch("smtplib.SMTP") as mock_smtp:
            er.send_smtp_message(
                msg,
                {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": 587,
                    "use_ssl": False,
                    "smtp_user": "vision@example.com",
                    "smtp_password": "secret",
                },
            )
            srv = mock_smtp.return_value.__enter__.return_value
            srv.starttls.assert_called_once()
            srv.login.assert_called_once_with("vision@example.com", "secret")
            srv.send_message.assert_called_once_with(msg)

        with mock.patch("smtplib.SMTP_SSL") as mock_ssl:
            er.send_smtp_message(
                msg,
                {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": 465,
                    "use_ssl": True,
                    "smtp_user": "vision@example.com",
                    "smtp_password": "secret",
                },
            )
            srv = mock_ssl.return_value.__enter__.return_value
            srv.login.assert_called_once_with("vision@example.com", "secret")
            srv.send_message.assert_called_once_with(msg)

    def test_three_day_smtp_outage_exponential_backoff_then_recovery_sends_all_once(self):
        """Issue 1: A 3-day SMTP outage (>72 attempts) drops ZERO reports, backs off 5m->60m, and recovers cleanly."""
        self._write_valid_config()
        self._seed_crates([
            "2026-12-25T10:00:00",
            "2026-12-26T10:00:00",
            "2026-12-27T10:00:00",
        ])

        online = {"up": False}
        sent_subjects = []

        def flaky_sender(msg, cfg):
            if not online["up"]:
                raise ConnectionError("SMTP unreachable")
            sent_subjects.append(msg["Subject"])

        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            retry_interval_s=300.0,
            max_retry_interval_s=3600.0,
            max_age_days=14,
            smtp_sender=flaky_sender,
        )

        # Day 1 (Dec 26 05:00): enqueue Dec 25 report; check backoff schedule 300, 600, 1200, 2400, 3600, 3600
        t = datetime(2026, 12, 26, 5, 0, 10)
        reporter.enqueue_missing_daily_reports(now=t)
        expected_backoffs = [300, 600, 1200, 2400, 3600, 3600]
        cur = t
        for exp_delay in expected_backoffs:
            reporter.process_pending(now_dt=cur)
            job = reporter._state["pending"][0]
            actual_delay = round(job["next_attempt_at"] - cur.timestamp())
            self.assertEqual(actual_delay, exp_delay)
            cur += timedelta(seconds=exp_delay + 1)

        # Simulate 3 full days offline while Dec 26 and Dec 27 reports also queue up
        while cur < datetime(2026, 12, 29, 6, 0, 0):
            reporter.enqueue_missing_daily_reports(now=cur)
            reporter.process_pending(now_dt=cur)
            cur += timedelta(minutes=30)

        # After 3 full days offline (Dec 26 05:00 -> Dec 29 06:00, 4 daily rollovers, >70 attempts on Dec 25),
        # ZERO reports were dropped — all 4 operational days remain queued!
        self.assertEqual(len(sent_subjects), 0)
        pending_dates = [j["report_date"] for j in reporter._state["pending"]]
        self.assertEqual(pending_dates, ["2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"])
        self.assertGreater(reporter._state["pending"][0]["attempts"], 30)

        # Internet recovers -> jump past max backoff -> all 4 reports delivered exactly once
        online["up"] = True
        cur += timedelta(hours=2)
        res = reporter.process_pending(now_dt=cur)
        self.assertEqual(res["sent"], 4)
        self.assertEqual(res["remaining"], 0)
        self.assertEqual(len(sent_subjects), 4)
        for d_str in ("2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"):
            self.assertTrue(any(d_str in s for s in sent_subjects))

        # Running again sends nothing more
        res2 = reporter.process_pending(now_dt=cur + timedelta(hours=1))
        self.assertEqual(res2["sent"], 0)
        self.assertEqual(len(sent_subjects), 4)

    def test_job_expires_only_after_14_days_and_failing_job_does_not_block_other_jobs(self):
        """Issue 1: Jobs expire only when report_date > 14 days old; one failing job never blocks others."""
        self._write_valid_config()
        sent_dates = []

        def selective_sender(msg, cfg):
            if "2026-12-26" in msg["Subject"]:
                raise RuntimeError("Transient error on Dec 26 report")
            sent_dates.append(msg["Subject"])

        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            max_age_days=14,
            smtp_sender=selective_sender,
        )
        reporter.enqueue_daily_report(boundary_dt=datetime(2026, 12, 27, 5, 0, 0))  # 2026-12-26 (fails)
        reporter.enqueue_daily_report(boundary_dt=datetime(2026, 12, 28, 5, 0, 0))  # 2026-12-27 (succeeds)

        # Even though Dec 26 is first in queue and fails, Dec 27 still sends in the SAME pass!
        res = reporter.process_pending(now_dt=datetime(2026, 12, 28, 5, 1, 0))
        self.assertEqual(res["sent"], 1)
        self.assertEqual(res["remaining"], 1)
        self.assertEqual(len(sent_dates), 1)
        self.assertIn("2026-12-27", sent_dates[0])

        # Day 14 (2027-01-09 -> 14 days after 2026-12-26): NOT expired yet
        res14 = reporter.process_pending(now_dt=datetime(2027, 1, 9, 12, 0, 0))
        self.assertEqual(res14["expired"], 0)
        self.assertEqual(res14["remaining"], 1)

        # Day 15 (2027-01-10 -> 15 days > 14): expires and logs an ERROR
        with self.assertLogs("EmailReporter", level="ERROR") as cm:
            res15 = reporter.process_pending(now_dt=datetime(2027, 1, 10, 12, 0, 0))
        self.assertEqual(res15["expired"], 1)
        self.assertEqual(res15["remaining"], 0)
        self.assertTrue(any("2026-12-26" in m and "expiring" in m.lower() for m in cm.output))

    def test_unconfigured_for_24h_keeps_attempts_zero_then_sends_after_setup(self):
        """Issue 1: Unconfigured SMTP for 24h keeps job queued with attempts=0; sends right after setup without restart."""
        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        t0 = datetime(2026, 12, 28, 5, 0, 10)
        reporter.enqueue_missing_daily_reports(now=t0)
        self.assertEqual(len(reporter._state["pending"]), 1)

        # Run worker ticks for 24 hours while SMTP is unconfigured
        cur = t0
        for _ in range(48):
            res = reporter.process_pending(now_dt=cur)
            self.assertEqual(res["sent"], 0)
            self.assertEqual(res["remaining"], 1)
            self.assertEqual(res.get("deferred_reason"), "unconfigured")
            self.assertEqual(reporter._state["pending"][0]["attempts"], 0)
            self.assertEqual(reporter._state["pending"][0]["next_attempt_at"], 0.0)
            cur += timedelta(minutes=30)

        # Also stays untouched when disabled
        self._write_valid_config(enabled=False)
        res_dis = reporter.process_pending(now_dt=cur)
        self.assertEqual(res_dis.get("deferred_reason"), "disabled")
        self.assertEqual(reporter._state["pending"][0]["attempts"], 0)

        # Operator runs setup (writes enabled email_config.json) -> sends on very next tick without restart!
        self._write_valid_config(enabled=True)
        res_ok = reporter.process_pending(now_dt=cur + timedelta(seconds=15))
        self.assertEqual(res_ok["sent"], 1)
        self.assertEqual(res_ok["remaining"], 0)
        self.assertEqual(len(sent), 1)
        self.assertIn("2026-12-27", sent[0]["Subject"])

    def test_power_off_saturday_2000_to_monday_0600_queues_saturday_and_sunday(self):
        """
        Issue 2: Power-off Sat 20:00 -> Mon 06:00 queues Saturday (has crates) and Sunday (latest day, even empty),
        while skipping older empty missed days and NOT spamming old history on first run after upgrade.
        """
        self._write_valid_config()
        # Seed historical crates (Dec 10) + Friday (Dec 25) + Saturday (Dec 26); Sunday (Dec 27) has 0 crates
        self._seed_crates([
            "2026-12-10T09:00:00",
            "2026-12-25T11:00:00",
            "2026-12-26T14:30:00",
            "2026-12-26T19:45:00",
        ])

        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )

        # Saturday 05:00:10 (first run after upgrade): ONLY queues Friday (2026-12-25), NOT Dec 10!
        q_sat_am = reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 26, 5, 0, 10))
        self.assertEqual([j["report_date"] for j in q_sat_am], ["2026-12-25"])
        reporter.process_pending(now_dt=datetime(2026, 12, 26, 5, 0, 15))
        self.assertEqual(len(sent), 1)

        # Pi runs through Saturday 20:00, then powers off until Monday 2026-12-28 06:00!
        # Simulate reboot by creating a brand-new reporter instance from persisted queue file
        reporter_after_boot = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        q_mon = reporter_after_boot.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 6, 0, 0))
        # Must queue BOTH Saturday (2026-12-26, has 2 crates) AND Sunday (2026-12-27, latest day even with 0 crates)
        self.assertEqual([j["report_date"] for j in q_mon], ["2026-12-26", "2026-12-27"])

        # Also verify empty older missed days ARE skipped: jump 4 days ahead (Fri Jan 1 06:00) with crates only on Tue Dec 29
        self._seed_crates(["2026-12-29T10:00:00"])
        q_later = reporter_after_boot.enqueue_missing_daily_reports(now=datetime(2027, 1, 1, 6, 0, 0))
        # Dec 28 (0 crates) skipped, Dec 29 (1 crate) queued, Dec 30 (0 crates) skipped, Dec 31 (latest day, 0 crates) queued!
        self.assertEqual([j["report_date"] for j in q_later], ["2026-12-29", "2026-12-31"])

    def test_restart_after_queueing_and_after_sending_produces_no_duplicates(self):
        """Issue 2: Persisted handled_dates/sent_dates prevent duplicates across restarts before AND after sending."""
        self._write_valid_config()
        self._seed_crates(["2026-12-27T10:00:00"])
        sent = []

        # 1. Queue on instance 1, then simulate restart BEFORE sending
        r1 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        q1 = r1.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 5, 0, 10))
        self.assertEqual([j["report_date"] for j in q1], ["2026-12-27"])

        # 2. Restart before send -> instance 2 must NOT re-queue 2026-12-27; sends it once
        r2 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        self.assertEqual(r2.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 5, 1, 0)), [])
        self.assertEqual(len(r2._state["pending"]), 1)
        res = r2.process_pending(now_dt=datetime(2026, 12, 28, 5, 1, 5))
        self.assertEqual(res["sent"], 1)
        self.assertEqual(len(sent), 1)

        # 3. Restart AFTER sending -> instance 3 must NOT re-queue or re-send 2026-12-27
        r3 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        self.assertEqual(r3.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 8, 0, 0)), [])
        self.assertEqual(r3.process_pending(now_dt=datetime(2026, 12, 28, 8, 0, 5))["sent"], 0)
        self.assertEqual(len(sent), 1)

    def test_old_format_queue_file_loads_without_losing_jobs(self):
        """Issue 2: Legacy pending_email_reports.json (without sent_dates/handled_dates) loads cleanly."""
        self._write_valid_config()
        legacy_payload = {
            "pending": [
                {
                    "report_date": "2026-12-27",
                    "start_ts": "2026-12-27T05:00:00",
                    "end_ts": "2026-12-28T04:59:59",
                    "expected_pouches": 22,
                    "attempts": 3,
                    "next_attempt_at": 0.0,
                    "queued_at": "2026-12-28T05:00:05",
                }
            ],
            "last_sent_date": "2026-12-26",
            "last_sent_at": "2026-12-27T05:00:12",
            "last_error": "temporary timeout",
            "last_error_at": "2026-12-28T05:15:00",
        }
        with open(self.queue_path, "w", encoding="utf-8") as f:
            json.dump(legacy_payload, f)

        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        self.assertEqual(len(reporter._state["pending"]), 1)
        self.assertEqual(reporter._state["pending"][0]["report_date"], "2026-12-27")
        self.assertIn("2026-12-26", reporter._state["sent_dates"])
        self.assertIn("2026-12-27", reporter._state["handled_dates"])
        self.assertEqual(reporter._state["last_handled_date"], "2026-12-27")

        # Must NOT duplicate 2026-12-27 on catch-up pass, and delivers the loaded pending job
        self.assertEqual(reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 6, 0, 0)), [])
        res = reporter.process_pending(now_dt=datetime(2026, 12, 28, 6, 0, 5))
        self.assertEqual(res["sent"], 1)
        self.assertEqual(len(sent), 1)
        self.assertIn("2026-12-27", sent[0]["Subject"])

    def test_public_status_hides_pii_and_admin_status_shows_details(self):
        """Issue 5: get_public_status exposes only safe fields; get_admin_status has full details."""
        self._write_valid_config()
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
        )
        pub = reporter.get_public_status()
        self.assertEqual(
            set(pub.keys()),
            {"enabled", "configured", "pending_count", "recipient_count", "last_sent_date", "last_sent_at", "has_error"},
        )
        self.assertEqual(pub["recipient_count"], 2)
        self.assertFalse(pub["has_error"])
        self.assertNotIn("@", json.dumps(pub))
        self.assertNotIn("smtp.example.com", json.dumps(pub))

        adm = reporter.get_admin_status()
        self.assertEqual(adm["recipients"], TEST_RECIPIENTS)
        self.assertEqual(adm["from_addr"], "vision@example.com")
        self.assertEqual(adm["smtp_host"], "smtp.example.com")

    def test_clock_jump_to_future_then_return_queues_current_and_next_day_without_deleting_state(self):
        """
        Issue 2 (clock jump without restart):
          - Clock jumps to 2027-06-01 (records 2027-05-31 in state & pending), then returns to
            2026-12-29 05:01.
          - Future-dated pending job (2027-05-31) is NOT sent and NOT deleted, attempts stay 0.
          - 2026-12-28 report IS queued and sent, and next day (2026-12-29) is queued & sent as normal.
          - Future-date warning logs once, not on every 15s pass.
        """
        self._write_valid_config()
        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )

        # Clock jumps to 2027-06-01 05:01 -> queues 2027-05-31 (stays pending before SMTP runs)
        q_future = reporter.enqueue_missing_daily_reports(now=datetime(2027, 6, 1, 5, 1, 0))
        self.assertEqual([j["report_date"] for j in q_future], ["2027-05-31"])
        self.assertEqual(reporter._state["last_handled_date"], "2027-05-31")

        # Clock returns to 2026-12-29 05:01 -> warning logged ONCE, 2026-12-28 queued & sent,
        # while 2027-05-31 stays queued (not sent, not deleted, attempts == 0)
        with self.assertLogs("EmailReporter", level="WARNING") as cm:
            q_dec28 = reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 29, 5, 1, 0))
            res_dec28 = reporter.process_pending(now_dt=datetime(2026, 12, 29, 5, 1, 0))
            # Repeated 15s passes must NOT spam warnings
            reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 29, 5, 1, 15))
            reporter.process_pending(now_dt=datetime(2026, 12, 29, 5, 1, 15))
            reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 29, 5, 1, 30))
            reporter.process_pending(now_dt=datetime(2026, 12, 29, 5, 1, 30))

        future_warnings = [m for m in cm.output if "future" in m.lower()]
        self.assertEqual(len(future_warnings), 1)
        self.assertEqual([j["report_date"] for j in q_dec28], ["2026-12-28"])
        self.assertEqual(res_dec28["sent"], 1)
        self.assertEqual(len(sent), 1)
        self.assertIn("2026-12-28", sent[0]["Subject"])

        # Future date preserved in state and pending job kept with attempts == 0
        self.assertIn("2027-05-31", reporter._state["handled_dates"])
        self.assertEqual([j["report_date"] for j in reporter._state["pending"]], ["2027-05-31"])
        self.assertEqual(reporter._state["pending"][0]["attempts"], 0)

        # Next day (2026-12-30 05:01): 2026-12-29 is queued and sent normally
        q_dec29 = reporter.enqueue_missing_daily_reports(now=datetime(2026, 12, 30, 5, 1, 0))
        self.assertEqual([j["report_date"] for j in q_dec29], ["2026-12-29"])
        res_dec29 = reporter.process_pending(now_dt=datetime(2026, 12, 30, 5, 1, 0))
        self.assertEqual(res_dec29["sent"], 1)
        self.assertEqual(len(sent), 2)
        self.assertIn("2026-12-29", sent[1]["Subject"])

    def test_clock_jump_to_future_with_restart_in_between(self):
        """Issue 2: Clock jumps to 2027-06-01, process restarts, clock returns to 2026-12-29 05:01 -> recovers cleanly."""
        self._write_valid_config()
        sent = []

        # Process 1 sees future clock 2027-06-01 and even sends/persists 2027-05-31
        r1 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        r1.enqueue_missing_daily_reports(now=datetime(2027, 6, 1, 5, 1, 0))
        r1.process_pending(now_dt=datetime(2027, 6, 1, 5, 1, 5))
        self.assertEqual(len(sent), 1)
        self.assertIn("2027-05-31", sent[0]["Subject"])

        # Restart with real clock 2026-12-29 05:01
        r2 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        q1 = r2.enqueue_missing_daily_reports(now=datetime(2026, 12, 29, 5, 1, 0))
        self.assertEqual([j["report_date"] for j in q1], ["2026-12-28"])
        r2.process_pending(now_dt=datetime(2026, 12, 29, 5, 1, 5))
        self.assertEqual(len(sent), 2)
        self.assertIn("2026-12-28", sent[1]["Subject"])

        # Restart again before next day -> 2026-12-29 queues and sends normally; 2027-05-31 still preserved
        r3 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        self.assertIn("2027-05-31", r3._state["handled_dates"])
        q2 = r3.enqueue_missing_daily_reports(now=datetime(2026, 12, 30, 5, 1, 0))
        self.assertEqual([j["report_date"] for j in q2], ["2026-12-29"])
        r3.process_pending(now_dt=datetime(2026, 12, 30, 5, 1, 5))
        self.assertEqual(len(sent), 3)
        self.assertIn("2026-12-29", sent[2]["Subject"])

    def test_clock_boots_several_days_behind_then_corrects_sends_no_duplicates(self):
        """Safety test: Booting with clock behind (before NTP sync), then syncing forward, never duplicates emails."""
        self._write_valid_config()
        sent = []
        r1 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        # Normal operation for Dec 24, Dec 25, Dec 26, Dec 27
        for day in (25, 26, 27, 28):
            dt = datetime(2026, 12, day, 5, 1, 0)
            r1.enqueue_missing_daily_reports(now=dt)
            r1.process_pending(now_dt=dt)
        self.assertEqual(len(sent), 4)

        # Pi reboots with clock stuck 3 days behind (Dec 25 06:00) before NTP sync
        r_behind = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        self.assertEqual(r_behind.enqueue_missing_daily_reports(now=datetime(2026, 12, 25, 6, 0, 0)), [])
        self.assertEqual(r_behind.process_pending(now_dt=datetime(2026, 12, 25, 6, 0, 5))["sent"], 0)
        # Real handled/sent dates (Dec 25, Dec 26, Dec 27) MUST still be intact on disk!
        for d in ("2026-12-25", "2026-12-26", "2026-12-27"):
            self.assertIn(d, r_behind._state["handled_dates"])
            self.assertIn(d, r_behind._state["sent_dates"])

        # NTP corrects clock back to Dec 28 06:05 -> zero duplicate emails!
        self.assertEqual(r_behind.enqueue_missing_daily_reports(now=datetime(2026, 12, 28, 6, 5, 0)), [])
        self.assertEqual(r_behind.process_pending(now_dt=datetime(2026, 12, 28, 6, 5, 5))["sent"], 0)
        self.assertEqual(len(sent), 4)

    def test_normal_daily_operation_sends_one_report_per_day_once(self):
        """Safety test: Over 5 consecutive normal days with repeated 15s ticks, exactly 1 report per day is sent."""
        self._write_valid_config()
        sent = []
        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            smtp_sender=lambda msg, cfg: sent.append(msg),
        )
        for day in range(25, 30):
            # Multiple passes before 05:00 and after 05:00 each day
            for hh, mm, ss in ((4, 59, 45), (5, 0, 5), (5, 0, 20), (12, 0, 0)):
                dt = datetime(2026, 12, day, hh, mm, ss)
                reporter.enqueue_missing_daily_reports(now=dt)
                reporter.process_pending(now_dt=dt)

        # Dec 25 04:59:45 triggers initial latest completed day (Dec 23), then Dec 24..Dec 28 -> 6 unique days, 0 duplicates
        subjects = [m["Subject"] for m in sent]
        self.assertEqual(len(subjects), len(set(subjects)))
        self.assertEqual(len(subjects), 6)
        for expected_d in ("2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"):
            self.assertTrue(any(expected_d in s for s in subjects))

    def test_failed_send_while_clock_5_days_ahead_retries_immediately_when_clock_returns(self):
        """If next_attempt_at is > max_retry_interval_s ahead of current time, treat job as due now."""
        self._write_valid_config()
        should_fail = {"flag": True}
        sent = []

        def flaky_sender(msg, cfg):
            if should_fail["flag"]:
                raise ConnectionError("SMTP down during clock jump")
            sent.append(msg)

        reporter = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            retry_interval_s=300.0,
            max_retry_interval_s=3600.0,
            smtp_sender=flaky_sender,
        )
        reporter.enqueue_daily_report(boundary_dt=datetime(2026, 12, 28, 5, 0, 0))  # 2026-12-27

        # Send fails while clock is 5 days ahead (2027-01-02 05:05) -> next_attempt_at is ~5 days in the future
        res_fail = reporter.process_pending(now_dt=datetime(2027, 1, 2, 5, 5, 0))
        self.assertEqual(res_fail["sent"], 0)
        self.assertEqual(res_fail["remaining"], 1)
        self.assertGreater(
            reporter._state["pending"][0]["next_attempt_at"] - datetime(2026, 12, 28, 5, 6, 0).timestamp(),
            3600.0,
        )

        # Clock returns to normal (2026-12-28 05:06) and SMTP recovers -> sent immediately on next pass!
        should_fail["flag"] = False
        res_ok = reporter.process_pending(now_dt=datetime(2026, 12, 28, 5, 6, 0))
        self.assertEqual(res_ok["sent"], 1)
        self.assertEqual(res_ok["remaining"], 0)
        self.assertEqual(len(sent), 1)
        self.assertIn("2026-12-27", sent[0]["Subject"])


if __name__ == "__main__":
    unittest.main()
