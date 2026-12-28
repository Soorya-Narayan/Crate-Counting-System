#!/usr/bin/env python3
"""
Automated Daily 05:00 AM Shift Report Emailer (SMTP + Persisted Retry Queue)
=============================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Generates the previous 24-hour operational day's production audit report
(05:00 AM -> 04:59:59 AM), attaches the branded PDF and full CSV (gzipped only
if >15 MB), and delivers it via SMTP (STARTTLS or SSL) with a power-cut-safe
persisted retry queue so temporary plant internet drops never lose a report.
"""

from __future__ import annotations

import getpass
import gzip
import json
import logging
import os
import smtplib
import ssl
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("EmailReporter")

DEFAULT_REPORT_RECIPIENTS: List[str] = [
    "ercmpukdprod@milma.com",
    "ercmpukdplant@milma.com",
    "ercmpukddm@milma.com",
    "surya@goosesolutions.in",
]

DEFAULT_EMAIL_CONFIG_PATH = os.environ.get("VISION_EMAIL_CONFIG_PATH", "data/email_config.json")
DEFAULT_EMAIL_QUEUE_PATH = os.environ.get("VISION_EMAIL_QUEUE_PATH", "data/pending_email_reports.json")
MAX_RAW_CSV_ATTACHMENT_BYTES = 15 * 1024 * 1024  # 15 MB raw ceiling before gzip


def _atomic_write_json(path: str, payload: Any, mode: Optional[int] = None) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if mode is not None:
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
    os.replace(tmp_path, path)


def _normalize_recipients(raw: Any) -> List[str]:
    if raw is None:
        return list(DEFAULT_REPORT_RECIPIENTS)
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace(";", ",").split(",")]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw]
    else:
        return list(DEFAULT_REPORT_RECIPIENTS)
    cleaned = [x for x in items if x and "@" in x]
    return cleaned or list(DEFAULT_REPORT_RECIPIENTS)


def load_email_config(config_path: str = DEFAULT_EMAIL_CONFIG_PATH) -> Dict[str, Any]:
    """
    Load SMTP configuration from `data/email_config.json` with environment variable overrides.
    Never ships default credentials.
    """
    file_cfg: Dict[str, Any] = {}
    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    file_cfg = loaded
        except Exception as e:
            logger.warning(f"Could not read {config_path}: {e}")

    smtp_host = (os.environ.get("VISION_SMTP_HOST") or file_cfg.get("smtp_host") or "").strip()
    port_raw = os.environ.get("VISION_SMTP_PORT") or file_cfg.get("smtp_port") or 587
    try:
        smtp_port = int(port_raw)
    except (TypeError, ValueError):
        smtp_port = 587

    use_ssl_env = os.environ.get("VISION_SMTP_SSL")
    if use_ssl_env is not None:
        use_ssl = use_ssl_env.strip().lower() in ("1", "true", "yes")
    else:
        use_ssl = bool(file_cfg.get("use_ssl", smtp_port == 465))

    smtp_user = (os.environ.get("VISION_SMTP_USER") or file_cfg.get("smtp_user") or "").strip()
    smtp_password = os.environ.get("VISION_SMTP_PASSWORD")
    if smtp_password is None:
        smtp_password = str(file_cfg.get("smtp_password") or "")

    from_addr = (
        os.environ.get("VISION_SMTP_FROM")
        or file_cfg.get("from_addr")
        or smtp_user
        or ""
    ).strip()

    recipients_src = os.environ.get("VISION_REPORT_RECIPIENTS")
    if recipients_src is None:
        recipients_src = file_cfg.get("recipients")
    recipients = _normalize_recipients(recipients_src)

    enabled = bool(file_cfg.get("enabled", True))
    configured = bool(smtp_host and from_addr and recipients and (smtp_password or not smtp_user))

    return {
        "enabled": enabled,
        "configured": configured,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "use_ssl": use_ssl,
        "smtp_user": smtp_user,
        "smtp_password": smtp_password,
        "from_addr": from_addr,
        "recipients": recipients,
    }


def save_email_config(
    config: Dict[str, Any],
    config_path: str = DEFAULT_EMAIL_CONFIG_PATH,
    chown_uid: Optional[int] = None,
    chown_gid: Optional[int] = None,
) -> Dict[str, Any]:
    payload = {
        "enabled": bool(config.get("enabled", True)),
        "smtp_host": str(config.get("smtp_host", "")).strip(),
        "smtp_port": int(config.get("smtp_port", 587)),
        "use_ssl": bool(config.get("use_ssl", int(config.get("smtp_port", 587)) == 465)),
        "smtp_user": str(config.get("smtp_user", "")).strip(),
        "smtp_password": str(config.get("smtp_password", "")),
        "from_addr": str(config.get("from_addr") or config.get("smtp_user") or "").strip(),
        "recipients": _normalize_recipients(config.get("recipients")),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    _atomic_write_json(config_path, payload, mode=0o600)
    if chown_uid is not None and chown_gid is not None:
        try:
            os.chown(config_path, chown_uid, chown_gid)
        except OSError:
            pass
    return payload


def build_daily_report_email(
    *,
    from_addr: str,
    recipients: Sequence[str],
    report_date: str,
    start_ts: str,
    end_ts: str,
    summary: Dict[str, Any],
    expected_pouches: int,
    pdf_bytes: bytes,
    csv_text: str,
    is_test: bool = False,
) -> EmailMessage:
    """Build a multipart HTML + plain-text email with PDF and CSV attachments."""
    msg = EmailMessage()
    prefix = "[TEST] " if is_test else ""
    msg["Subject"] = f"{prefix}Milma Kottayam Vision Daily Production Report — {report_date}"
    msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)

    total_crates = int(summary.get("total_crates", 0))
    filled = int(summary.get("filled", 0))
    underfilled = int(summary.get("underfilled", 0))
    overfilled = int(summary.get("overfilled", 0))
    empty = int(summary.get("empty", 0))
    low_conf = int(summary.get("low_confidence", 0))
    total_pouches = int(summary.get("total_pouches", 0))
    green = int(summary.get("pouch_green", 0))
    orange = int(summary.get("pouch_orange", 0))
    purple = int(summary.get("pouch_purple", 0))
    pass_rate = (100.0 * filled / total_crates) if total_crates > 0 else 0.0

    period_from = start_ts.replace("T", " ")
    period_to = end_ts.replace("T", " ")

    plain = (
        f"Milma Kottayam Dairy — Vision Daily Production & Quality Audit Report\n"
        f"Operational Date: {report_date}\n"
        f"Period: {period_from} to {period_to} (IST)\n"
        f"{'-' * 60}\n"
        f"Total Crates Audited : {total_crates:,}\n"
        f"Filled ({expected_pouches}/{expected_pouches})        : {filled:,} ({pass_rate:.1f}%)\n"
        f"Underfilled (<{expected_pouches})    : {underfilled:,}\n"
        f"Overfilled (>{expected_pouches})     : {overfilled:,}\n"
        f"Empty Crates         : {empty:,}\n"
        f"Low Confidence       : {low_conf:,}\n"
        f"Total Pouches        : {total_pouches:,}\n"
        f"  - Green Pouches    : {green:,}\n"
        f"  - Orange Pouches   : {orange:,}\n"
        f"  - Purple Pouches   : {purple:,}\n"
        f"{'-' * 60}\n"
        f"Attached: Branded PDF audit report and full per-crate CSV log.\n"
        f"Developed by Goose Industrial Solutions Pvt Ltd | Powered by MEXai\n"
    )
    msg.set_content(plain)

    html_body = f"""<!doctype html>
<html>
  <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;background:#f8fafc;color:#0f172a;padding:20px;">
    <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #cbd5e1;border-radius:10px;overflow:hidden;">
      <div style="background:#0b1220;color:#ffffff;padding:18px 22px;border-bottom:3px solid #18a8ff;">
        <div style="font-size:18px;font-weight:700;letter-spacing:0.03em;">VISION · DAILY PRODUCTION AUDIT REPORT</div>
        <div style="font-size:12px;color:#94a3b8;margin-top:4px;">Milma Kottayam Dairy &nbsp;|&nbsp; Operational Date: <strong style="color:#2ce6c8;">{report_date}</strong></div>
        <div style="font-size:11px;color:#cbd5e1;margin-top:2px;">Window: {period_from} &rarr; {period_to} (IST)</div>
      </div>
      <div style="padding:20px 22px;">
        <table style="width:100%;border-collapse:collapse;font-size:13px;">
          <tr style="background:#f1f5f9;">
            <th style="text-align:left;padding:8px 10px;border:1px solid #cbd5e1;">Metric</th>
            <th style="text-align:right;padding:8px 10px;border:1px solid #cbd5e1;">Count</th>
          </tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;"><strong>Total Crates Audited</strong></td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;font-weight:700;">{total_crates:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;color:#15803d;">Filled ({expected_pouches}/{expected_pouches})</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;color:#15803d;font-weight:700;">{filled:,} ({pass_rate:.1f}%)</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;color:#b45309;">Underfilled (&lt;{expected_pouches})</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;color:#b45309;">{underfilled:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;color:#be123c;">Overfilled (&gt;{expected_pouches})</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;color:#be123c;">{overfilled:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;">Empty Crates / Low Confidence</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;">{empty:,} / {low_conf:,}</td></tr>
          <tr style="background:#f8fafc;"><td style="padding:8px 10px;border:1px solid #cbd5e1;"><strong>Total Pouches Counted</strong></td><td style="text-align:right;padding:8px 10px;border:1px solid #cbd5e1;font-weight:700;color:#0284c7;">{total_pouches:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;">Green / Orange / Purple Pouches</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;">{green:,} / {orange:,} / {purple:,}</td></tr>
        </table>
        <p style="font-size:12px;color:#475569;margin-top:16px;">
          The branded PDF summary report and complete per-crate CSV audit log for this window are attached.
        </p>
      </div>
      <div style="background:#f1f5f9;padding:10px 22px;font-size:11px;color:#64748b;border-top:1px solid #e2e8f0;">
        Developed by Goose Industrial Solutions Pvt Ltd &nbsp;&bull;&nbsp; Powered by MEXai
      </div>
    </div>
  </body>
</html>"""
    msg.add_alternative(html_body, subtype="html")

    safe_date = report_date.replace("/", "-")
    msg.add_attachment(
        pdf_bytes,
        maintype="application",
        subtype="pdf",
        filename=f"vision_daily_report_{safe_date}.pdf",
    )

    csv_bytes = csv_text.encode("utf-8")
    if len(csv_bytes) > MAX_RAW_CSV_ATTACHMENT_BYTES:
        gz_bytes = gzip.compress(csv_bytes, compresslevel=6)
        msg.add_attachment(
            gz_bytes,
            maintype="application",
            subtype="gzip",
            filename=f"milma_daily_report_{safe_date}.csv.gz",
        )
    else:
        msg.add_attachment(
            csv_bytes,
            maintype="text",
            subtype="csv",
            filename=f"milma_daily_report_{safe_date}.csv",
        )

    return msg


def send_smtp_message(
    msg: EmailMessage,
    cfg: Dict[str, Any],
    timeout_s: float = 25.0,
) -> None:
    """Send an EmailMessage using STARTTLS (port 587) or implicit SSL (port 465)."""
    host = cfg["smtp_host"]
    port = int(cfg["smtp_port"])
    use_ssl = bool(cfg.get("use_ssl", port == 465))
    user = cfg.get("smtp_user") or ""
    password = cfg.get("smtp_password") or ""
    ctx = ssl.create_default_context()

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=timeout_s, context=ctx) as server:
            if user:
                server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout_s) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.ehlo()
            if user:
                server.login(user, password)
            server.send_message(msg)


class DailyEmailReporter:
    """
    Persisted, idempotent daily 05:00 AM report emailer with automatic retry queue.
    Re-reads `data/email_config.json` on each send so credentials updated via
    `python app.py --setup-email` take effect immediately without restarting Vision.
    """

    def __init__(
        self,
        shift_logger,
        config_path: str = DEFAULT_EMAIL_CONFIG_PATH,
        queue_path: str = DEFAULT_EMAIL_QUEUE_PATH,
        logo_paths: Optional[Dict[str, str]] = None,
        retry_interval_s: float = 300.0,
        max_attempts: int = 24,
        smtp_sender=send_smtp_message,
    ) -> None:
        self.shift_logger = shift_logger
        self.config_path = config_path
        self.queue_path = queue_path
        self.logo_paths = dict(logo_paths or {})
        self.retry_interval_s = float(retry_interval_s)
        self.max_attempts = max(1, int(max_attempts))
        self._smtp_sender = smtp_sender
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = {
            "pending": [],
            "last_sent_date": None,
            "last_sent_at": None,
            "last_error": "",
            "last_error_at": None,
        }
        self._load_state()

    def _load_state(self) -> None:
        if not self.queue_path or not os.path.exists(self.queue_path):
            return
        try:
            with open(self.queue_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._state["pending"] = list(data.get("pending") or [])
                self._state["last_sent_date"] = data.get("last_sent_date")
                self._state["last_sent_at"] = data.get("last_sent_at")
                self._state["last_error"] = str(data.get("last_error") or "")
                self._state["last_error_at"] = data.get("last_error_at")
        except Exception as e:
            logger.warning(f"Could not load email queue state {self.queue_path}: {e}")

    def _persist_state_locked(self) -> None:
        if not self.queue_path:
            return
        try:
            _atomic_write_json(self.queue_path, self._state, mode=0o600)
        except Exception as e:
            logger.error(f"Failed persisting email queue state: {e}")

    def get_public_status(self) -> Dict[str, Any]:
        cfg = load_email_config(self.config_path)
        with self._lock:
            return {
                "enabled": cfg["enabled"],
                "configured": cfg["configured"],
                "smtp_host": cfg["smtp_host"],
                "from_addr": cfg["from_addr"],
                "recipients": list(cfg["recipients"]),
                "pending_count": len(self._state["pending"]),
                "last_sent_date": self._state["last_sent_date"],
                "last_sent_at": self._state["last_sent_at"],
                "last_error": self._state["last_error"],
                "last_error_at": self._state["last_error_at"],
            }

    def enqueue_daily_report(
        self,
        *,
        boundary_dt: datetime,
        expected_pouches: int = 22,
    ) -> Optional[Dict[str, Any]]:
        """
        Queue the 24-hour operational day report ending right before `boundary_dt`
        (e.g., boundary 2026-12-29 05:00:00 -> covers 2026-12-28 05:00:00 .. 2026-12-29 04:59:59).
        Idempotent by `report_date`: never queues duplicate emails for the same day.
        """
        start_dt = boundary_dt - timedelta(days=1)
        end_dt = boundary_dt - timedelta(seconds=1)
        report_date = start_dt.strftime("%Y-%m-%d")

        with self._lock:
            if self._state.get("last_sent_date") == report_date:
                return None
            if any(j.get("report_date") == report_date for j in self._state["pending"]):
                return None

            job = {
                "report_date": report_date,
                "start_ts": start_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                "end_ts": end_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                "expected_pouches": int(expected_pouches),
                "attempts": 0,
                "next_attempt_at": 0.0,
                "queued_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._state["pending"].append(job)
            self._persist_state_locked()
            logger.info(
                f"Queued daily 05:00 report email for operational date {report_date} "
                f"({job['start_ts']} -> {job['end_ts']})"
            )
            return dict(job)

    def _compute_range_summary(self, start_ts: str, end_ts: str) -> Dict[str, Any]:
        with self.shift_logger._lock, self.shift_logger._db() as conn:
            crates, _ = self.shift_logger._query_crates_in_range(conn, start_ts=start_ts, end_ts=end_ts)
        cs = self.shift_logger._compute_crate_summary(crates)
        return {
            "total_crates": cs["total_crates"],
            "filled": cs["filled"],
            "underfilled": cs["underfilled"],
            "overfilled": cs["overfilled"],
            "empty": cs["empty"],
            "low_confidence": cs["low_confidence"],
            "total_pouches": cs["crate_pouches_sum"],
            "pouch_green": sum(int(c.get("pouch_green", 0) or 0) for c in crates),
            "pouch_orange": sum(int(c.get("pouch_orange", 0) or 0) for c in crates),
            "pouch_purple": sum(int(c.get("pouch_purple", 0) or 0) for c in crates),
        }

    def send_range_report_now(
        self,
        *,
        start_ts: str,
        end_ts: str,
        report_date: str,
        expected_pouches: int = 22,
        is_test: bool = False,
        recipients_override: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Generate PDF+CSV for [start_ts, end_ts] and send immediately via SMTP."""
        cfg = load_email_config(self.config_path)
        if not cfg["enabled"]:
            raise RuntimeError("Daily report emailer is disabled in email_config.json")
        if not cfg["configured"]:
            raise RuntimeError(
                "SMTP email not configured — run `python app.py --setup-email` on the Pi"
            )
        recipients = _normalize_recipients(recipients_override) if recipients_override else cfg["recipients"]
        summary = self._compute_range_summary(start_ts, end_ts)
        csv_text = self.shift_logger.export_shift_csv(
            expected_pouches=expected_pouches,
            start_ts=start_ts,
            end_ts=end_ts,
        )
        pdf_bytes = self.shift_logger.export_shift_pdf(
            goose_logo_path=self.logo_paths.get("goose", "static/img/goose_brand_logo.png"),
            mexai_logo_path=self.logo_paths.get("mexai", "static/img/mexai_logo.png"),
            client_logo_path=self.logo_paths.get("client", "static/img/milma_client_logo.png"),
            expected_pouches=expected_pouches,
            start_ts=start_ts,
            end_ts=end_ts,
        )
        msg = build_daily_report_email(
            from_addr=cfg["from_addr"],
            recipients=recipients,
            report_date=report_date,
            start_ts=start_ts,
            end_ts=end_ts,
            summary=summary,
            expected_pouches=expected_pouches,
            pdf_bytes=pdf_bytes,
            csv_text=csv_text,
            is_test=is_test,
        )
        self._smtp_sender(msg, cfg)
        return {
            "ok": True,
            "report_date": report_date,
            "recipients": recipients,
            "total_crates": summary["total_crates"],
            "total_pouches": summary["total_pouches"],
        }

    def process_pending(self, now_ts: Optional[float] = None) -> Dict[str, Any]:
        """Attempt delivery of any due queued daily report emails."""
        cur_ts = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            if not self._state["pending"]:
                return {"sent": 0, "remaining": 0}
            job = dict(self._state["pending"][0])

        if cur_ts < float(job.get("next_attempt_at", 0.0)):
            with self._lock:
                return {"sent": 0, "remaining": len(self._state["pending"])}

        try:
            res = self.send_range_report_now(
                start_ts=job["start_ts"],
                end_ts=job["end_ts"],
                report_date=job["report_date"],
                expected_pouches=int(job.get("expected_pouches", 22)),
                is_test=False,
            )
            with self._lock:
                self._state["pending"] = [
                    j for j in self._state["pending"] if j.get("report_date") != job["report_date"]
                ]
                self._state["last_sent_date"] = job["report_date"]
                self._state["last_sent_at"] = datetime.now().isoformat(timespec="seconds")
                self._state["last_error"] = ""
                self._state["last_error_at"] = None
                self._persist_state_locked()
            logger.info(
                f"Daily report email sent for {job['report_date']} to "
                f"{', '.join(res['recipients'])} ({res['total_crates']} crates, {res['total_pouches']} pouches)."
            )
            return {"sent": 1, "remaining": len(self._state["pending"])}
        except Exception as e:
            err_str = str(e)
            with self._lock:
                if self._state["pending"] and self._state["pending"][0].get("report_date") == job["report_date"]:
                    head = self._state["pending"][0]
                    head["attempts"] = int(head.get("attempts", 0)) + 1
                    head["next_attempt_at"] = cur_ts + self.retry_interval_s
                    if head["attempts"] >= self.max_attempts:
                        logger.error(
                            f"Dropping daily email for {job['report_date']} after "
                            f"{head['attempts']} failed attempts: {err_str}"
                        )
                        self._state["pending"].pop(0)
                self._state["last_error"] = err_str
                self._state["last_error_at"] = datetime.now().isoformat(timespec="seconds")
                self._persist_state_locked()
                rem = len(self._state["pending"])
            logger.warning(f"Daily report email deferred ({rem} pending): {err_str}")
            return {"sent": 0, "remaining": rem, "error": err_str}


def run_setup_email_cli(config_path: str = DEFAULT_EMAIL_CONFIG_PATH) -> int:
    """Interactive CLI wizard: `python app.py --setup-email`."""
    print("\n=== Vision Daily 05:00 AM Report Email Setup ===")
    existing = load_email_config(config_path)
    def_host = existing["smtp_host"] or "smtp.gmail.com"
    def_port = existing["smtp_port"] or 587
    def_user = existing["smtp_user"] or ""
    def_from = existing["from_addr"] or def_user
    def_rcpts = ", ".join(existing["recipients"] or DEFAULT_REPORT_RECIPIENTS)

    host = input(f"SMTP Host [{def_host}]: ").strip() or def_host
    port_in = input(f"SMTP Port (587=STARTTLS, 465=SSL) [{def_port}]: ").strip()
    port = int(port_in) if port_in.isdigit() else int(def_port)
    use_ssl = (port == 465)
    user = input(f"SMTP Username / Sender Email [{def_user}]: ").strip() or def_user
    password = getpass.getpass("SMTP Password / App Password (hidden, blank keeps existing): ")
    if not password:
        password = existing.get("smtp_password", "")
    from_addr = input(f"From Address [{def_from or user}]: ").strip() or def_from or user
    rcpts_in = input(f"Recipients [{def_rcpts}]: ").strip() or def_rcpts
    recipients = _normalize_recipients(rcpts_in)

    # Match service user ownership if run under sudo
    uid = gid = None
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and os.geteuid() == 0:
        try:
            import pwd
            pw = pwd.getpwnam(sudo_user)
            uid, gid = pw.pw_uid, pw.pw_gid
        except Exception:
            pass

    save_email_config(
        {
            "enabled": True,
            "smtp_host": host,
            "smtp_port": port,
            "use_ssl": use_ssl,
            "smtp_user": user,
            "smtp_password": password,
            "from_addr": from_addr,
            "recipients": recipients,
        },
        config_path=config_path,
        chown_uid=uid,
        chown_gid=gid,
    )
    print(f"Saved SMTP configuration to {config_path} (chmod 600).")
    print(f"Recipients: {', '.join(recipients)}")
    print("Changes take effect immediately — no service restart required.")
    return 0
