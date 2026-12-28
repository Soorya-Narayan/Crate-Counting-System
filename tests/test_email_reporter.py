#!/usr/bin/env python3
"""
Unit tests for Automated Daily 05:00 AM Report Emailer (email_reporter.py).

Covers:
  - Default Milma Kottayam supervisor recipients and chmod 0600 credential storage
  - Environment variable overrides (VISION_SMTP_*)
  - MIME email building (plain-text + HTML KPI summary, PDF attachment, CSV + .csv.gz fallback)
  - Mocked SMTP STARTTLS (587) and SSL (465) transport
  - Persisted retry queue across simulated reboots and idempotent report_date deduplication
"""

import gzip
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_reporter as er
from shift_logger import ShiftLogger


class TestEmailReporter(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "shifts.db")
        self.cfg_path = os.path.join(self.tmpdir.name, "email_config.json")
        self.queue_path = os.path.join(self.tmpdir.name, "pending_email_reports.json")
        self.sl = ShiftLogger(db_path=self.db_path)

        # Seed two audited crates inside operational day 2026-12-27 (05:00 -> next day 04:59:59)
        with self.sl._db() as conn:
            conn.executemany(
                """
                INSERT INTO crate_audits
                    (shift_id, crate_seq, crate_code, timestamp, crate_type,
                     pouch_count, expected_pouches, fill_status, pouch_green, pouch_orange,
                     pouch_purple, track_id, confidence, low_confidence)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (self.sl.active_shift_id, 1, "CRATE-0001", "2026-12-27T08:15:00", "crate", 22, 22, "FILLED", 0, 22, 0, 1, 91.2, 0),
                    (self.sl.active_shift_id, 2, "CRATE-0002", "2026-12-28T03:45:00", "crate", 20, 22, "UNDERFILLED", 20, 0, 0, 2, 87.5, 0),
                    # Outside window (after 05:00 AM next day) — must be excluded
                    (self.sl.active_shift_id, 3, "CRATE-0003", "2026-12-28T06:00:00", "crate", 22, 22, "FILLED", 0, 0, 22, 3, 95.0, 0),
                ],
            )
            conn.commit()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_default_recipients_and_secure_config_save_load(self):
        # Unconfigured by default, but Milma Kottayam recipients are pre-populated
        cfg = er.load_email_config(self.cfg_path)
        self.assertFalse(cfg["configured"])
        self.assertEqual(
            cfg["recipients"],
            [
                "ercmpukdprod@milma.com",
                "ercmpukdplant@milma.com",
                "ercmpukddm@milma.com",
                "surya@goosesolutions.in",
            ],
        )

        er.save_email_config(
            {
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_user": "vision-alerts@goose.example",
                "smtp_password": "app-password-16ch",
                "from_addr": "vision-alerts@goose.example",
            },
            config_path=self.cfg_path,
        )
        mode = stat.S_IMODE(os.stat(self.cfg_path).st_mode)
        self.assertEqual(mode, 0o600)

        loaded = er.load_email_config(self.cfg_path)
        self.assertTrue(loaded["configured"])
        self.assertEqual(loaded["smtp_host"], "smtp.gmail.com")
        self.assertEqual(loaded["smtp_port"], 587)
        self.assertFalse(loaded["use_ssl"])
        self.assertEqual(loaded["recipients"], er.DEFAULT_REPORT_RECIPIENTS)

        # Environment variables override file config
        with mock.patch.dict(
            os.environ,
            {
                "VISION_SMTP_HOST": "mail.milma.internal",
                "VISION_SMTP_PORT": "465",
                "VISION_SMTP_SSL": "true",
            },
        ):
            env_cfg = er.load_email_config(self.cfg_path)
            self.assertEqual(env_cfg["smtp_host"], "mail.milma.internal")
            self.assertEqual(env_cfg["smtp_port"], 465)
            self.assertTrue(env_cfg["use_ssl"])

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
            from_addr="vision@goose.example",
            recipients=er.DEFAULT_REPORT_RECIPIENTS,
            report_date="2026-12-27",
            start_ts="2026-12-27T05:00:00",
            end_ts="2026-12-28T04:59:59",
            summary=summary,
            expected_pouches=22,
            pdf_bytes=b"%PDF-1.4 mock-pdf-content",
            csv_text="header1,header2\nval1,val2\n",
        )
        self.assertIn("2026-12-27", msg["Subject"])
        self.assertIn("ercmpukdprod@milma.com", msg["To"])
        self.assertIn("ercmpukdplant@milma.com", msg["To"])
        self.assertIn("ercmpukddm@milma.com", msg["To"])

        attachments = list(msg.iter_attachments())
        filenames = [a.get_filename() for a in attachments]
        self.assertEqual(
            filenames,
            [
                "vision_daily_report_2026-12-27.pdf",
                "milma_daily_report_2026-12-27.csv",
            ],
        )

        # Oversized CSV falls back to gzip attachment
        with mock.patch.object(er, "MAX_RAW_CSV_ATTACHMENT_BYTES", 10):
            gz_msg = er.build_daily_report_email(
                from_addr="vision@goose.example",
                recipients=er.DEFAULT_REPORT_RECIPIENTS,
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
            from_addr="vision@goose.example",
            recipients=["ercmpukdprod@milma.com"],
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
                    "smtp_host": "smtp.gmail.com",
                    "smtp_port": 587,
                    "use_ssl": False,
                    "smtp_user": "vision@goose.example",
                    "smtp_password": "secret",
                },
            )
            srv = mock_smtp.return_value.__enter__.return_value
            srv.starttls.assert_called_once()
            srv.login.assert_called_once_with("vision@goose.example", "secret")
            srv.send_message.assert_called_once_with(msg)

        with mock.patch("smtplib.SMTP_SSL") as mock_ssl:
            er.send_smtp_message(
                msg,
                {
                    "smtp_host": "smtp.gmail.com",
                    "smtp_port": 465,
                    "use_ssl": True,
                    "smtp_user": "vision@goose.example",
                    "smtp_password": "secret",
                },
            )
            srv = mock_ssl.return_value.__enter__.return_value
            srv.login.assert_called_once_with("vision@goose.example", "secret")
            srv.send_message.assert_called_once_with(msg)

    def test_retry_queue_persists_across_reboot_and_is_idempotent(self):
        er.save_email_config(
            {
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_user": "vision@goose.example",
                "smtp_password": "secret",
                "from_addr": "vision@goose.example",
            },
            config_path=self.cfg_path,
        )

        sent_messages = []

        def flaky_sender(msg, cfg):
            raise ConnectionError("Plant internet temporarily offline")

        reporter1 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            retry_interval_s=300.0,
            smtp_sender=flaky_sender,
        )

        # Enqueue 2026-12-27 report at 05:00 AM boundary on 2026-12-28
        job = reporter1.enqueue_daily_report(
            boundary_dt=datetime(2026, 12, 28, 5, 0, 0),
            expected_pouches=22,
        )
        self.assertIsNotNone(job)
        self.assertEqual(job["report_date"], "2026-12-27")
        self.assertEqual(job["start_ts"], "2026-12-27T05:00:00")
        self.assertEqual(job["end_ts"], "2026-12-28T04:59:59")

        # Duplicate enqueue for same day is ignored
        self.assertIsNone(
            reporter1.enqueue_daily_report(
                boundary_dt=datetime(2026, 12, 28, 5, 0, 0),
                expected_pouches=22,
            )
        )

        # First delivery attempt fails -> stays persisted on disk
        res1 = reporter1.process_pending(now_ts=1000.0)
        self.assertEqual(res1["sent"], 0)
        self.assertEqual(res1["remaining"], 1)
        self.assertIn("offline", reporter1.get_public_status()["last_error"])

        # Simulate Pi reboot: fresh DailyEmailReporter reloads queue from disk
        def working_sender(msg, cfg):
            sent_messages.append(msg)

        reporter2 = er.DailyEmailReporter(
            shift_logger=self.sl,
            config_path=self.cfg_path,
            queue_path=self.queue_path,
            retry_interval_s=300.0,
            smtp_sender=working_sender,
        )
        self.assertEqual(reporter2.get_public_status()["pending_count"], 1)

        # Too early (within 300s backoff) -> waits
        res_wait = reporter2.process_pending(now_ts=1100.0)
        self.assertEqual(res_wait["sent"], 0)
        self.assertEqual(res_wait["remaining"], 1)

        # After backoff -> sends successfully with 2 crates (42 pouches) and PDF+CSV attachments!
        res_ok = reporter2.process_pending(now_ts=1305.0)
        self.assertEqual(res_ok["sent"], 1)
        self.assertEqual(res_ok["remaining"], 0)
        self.assertEqual(len(sent_messages), 1)
        sent = sent_messages[0]
        self.assertIn("2026-12-27", sent["Subject"])
        self.assertIn("ercmpukdprod@milma.com", sent["To"])
        self.assertIn("ercmpukdplant@milma.com", sent["To"])
        self.assertIn("ercmpukddm@milma.com", sent["To"])
        attachments = list(sent.iter_attachments())
        self.assertEqual(len(attachments), 2)
        self.assertTrue(attachments[0].get_payload(decode=True).startswith(b"%PDF-"))
        csv_body = attachments[1].get_payload(decode=True).decode("utf-8")
        self.assertIn("CRATE-0001", csv_body)
        self.assertIn("CRATE-0002", csv_body)
        self.assertNotIn("CRATE-0003", csv_body)

        # Status updated and idempotency blocks re-enqueueing 2026-12-27
        st = reporter2.get_public_status()
        self.assertEqual(st["last_sent_date"], "2026-12-27")
        self.assertEqual(st["last_error"], "")
        self.assertIsNone(
            reporter2.enqueue_daily_report(
                boundary_dt=datetime(2026, 12, 28, 5, 0, 0),
                expected_pouches=22,
            )
        )


if __name__ == "__main__":
    unittest.main()
