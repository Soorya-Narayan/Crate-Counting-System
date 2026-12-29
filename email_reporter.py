#!/usr/bin/env python3
"""
Automated Daily 05:00 AM Shift Report Emailer (SMTP + Persisted Retry Queue)
=============================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Generates each completed 24-hour operational day's production audit report
(05:00 AM -> 04:59:59 AM), attaches the branded PDF and full CSV (gzipped only
if >15 MB), and delivers it via SMTP (STARTTLS or SSL) with a power-cut-safe
persisted retry queue, exponential backoff (5 min -> 60 min), 14-day expiration,
and multi-day power-off catch-up.
"""

from __future__ import annotations

import getpass
import gzip
import json
import logging
import os
import re
import smtplib
import ssl
import threading
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Sequence

from shift_logger import latest_daily_reset_boundary

logger = logging.getLogger("EmailReporter")

DEFAULT_EMAIL_CONFIG_PATH = os.environ.get("VISION_EMAIL_CONFIG_PATH", "data/email_config.json")
DEFAULT_EMAIL_QUEUE_PATH = os.environ.get("VISION_EMAIL_QUEUE_PATH", "data/pending_email_reports.json")
MAX_RAW_CSV_ATTACHMENT_BYTES = 15 * 1024 * 1024  # 15 MB raw ceiling before gzip
DEFAULT_MAX_AGE_DAYS = 14
DEFAULT_RETRY_INTERVAL_S = 300.0        # 5 minutes initial backoff
DEFAULT_MAX_RETRY_INTERVAL_S = 3600.0   # 60 minutes maximum backoff
_MAX_TRACKED_DATES = 90

_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]{2,}$")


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


def is_valid_email_address(addr: str) -> bool:
    return bool(isinstance(addr, str) and _EMAIL_RE.match(addr.strip()))


def parse_and_validate_recipients(raw: Any) -> List[str]:
    """
    Strictly parse and validate recipient email addresses.
    Accepts a comma/semicolon-separated string or a sequence of strings.
    Raises ValueError if empty or if ANY address is invalid (never falls back).
    """
    if raw is None:
        raise ValueError("Recipients must be provided (at least one valid email address).")
    if isinstance(raw, str):
        tokens = [x.strip() for x in raw.replace(";", ",").split(",")]
        # Reject trailing/empty tokens if input had non-whitespace text like "a@b.com, "
        items = [t for t in tokens if t]
    elif isinstance(raw, (list, tuple, set)):
        items = []
        for x in raw:
            if not isinstance(x, str):
                raise ValueError(f"Invalid recipient email address: {x!r}")
            s = x.strip()
            if not s:
                raise ValueError("Recipient list contains an empty address.")
            items.append(s)
    else:
        raise ValueError("Recipients must be a list of email addresses or comma-separated string.")

    if not items:
        raise ValueError("At least one valid recipient email address is required.")

    invalid = [x for x in items if not is_valid_email_address(x)]
    if invalid:
        raise ValueError(f"Invalid recipient email address(es): {', '.join(invalid)}")

    deduped: List[str] = []
    seen = set()
    for addr in items:
        key = addr.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(addr)
    return deduped


def load_email_config(
    config_path: str = DEFAULT_EMAIL_CONFIG_PATH,
    *,
    warn_on_missing_recipients: bool = True,
) -> Dict[str, Any]:
    """
    Load SMTP configuration from `data/email_config.json` with environment variable overrides.
    Never ships default credentials or hardcoded recipient addresses.
    If no valid recipients are configured, treats email as not configured and logs a warning.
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

    recipients: List[str] = []
    if recipients_src is not None and recipients_src != "" and recipients_src != []:
        try:
            recipients = parse_and_validate_recipients(recipients_src)
        except ValueError as e:
            if warn_on_missing_recipients:
                logger.warning(
                    f"Invalid email recipients configuration ({e}) — treating email as not configured."
                )
            recipients = []
    elif warn_on_missing_recipients:
        logger.warning(
            "Daily report emailer has no recipients configured — set recipients in "
            f"{config_path} (via `python app.py --setup-email`) or VISION_REPORT_RECIPIENTS."
        )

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
    recipients = parse_and_validate_recipients(config.get("recipients"))
    payload = {
        "enabled": bool(config.get("enabled", True)),
        "smtp_host": str(config.get("smtp_host", "")).strip(),
        "smtp_port": int(config.get("smtp_port", 587)),
        "use_ssl": bool(config.get("use_ssl", int(config.get("smtp_port", 587)) == 465)),
        "smtp_user": str(config.get("smtp_user", "")).strip(),
        "smtp_password": str(config.get("smtp_password", "")),
        "from_addr": str(config.get("from_addr") or config.get("smtp_user") or "").strip(),
        "recipients": recipients,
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
    not_counted = int(summary.get("not_counted", 0))
    low_conf = int(summary.get("low_confidence", 0))
    total_pouches = int(summary.get("total_pouches", 0))
    green = int(summary.get("pouch_green", 0))
    orange = int(summary.get("pouch_orange", 0))
    purple = int(summary.get("pouch_purple", 0))
    counted_crates = int(summary.get("pouches_counted_crates", max(0, total_crates - not_counted)))
    pass_rate = (100.0 * filled / counted_crates) if counted_crates > 0 else 0.0
    avg_val = summary.get("avg_pouches_per_crate")
    if avg_val is None and counted_crates > 0:
        avg_val = round(total_pouches / counted_crates, 1)
    avg_disp = f"{float(avg_val):.1f} of {expected_pouches}" if avg_val is not None else "N/A"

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
        f"Not Counted (Off)    : {not_counted:,}\n"
        f"Low Confidence       : {low_conf:,}\n"
        f"Average / Crate      : {avg_disp}\n"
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
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;">Empty Crates / Not Counted (Off)</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;">{empty:,} / {not_counted:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;">Low Confidence Crates</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;">{low_conf:,}</td></tr>
          <tr><td style="padding:7px 10px;border:1px solid #e2e8f0;">Average Pouches / Counted Crate</td><td style="text-align:right;padding:7px 10px;border:1px solid #e2e8f0;font-weight:600;">{avg_disp}</td></tr>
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


def _parse_iso_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


class DailyEmailReporter:
    """
    Persisted, idempotent daily 05:00 AM report emailer with:
      - Exponential backoff retries (5 min doubling up to 60 min)
      - Age-based expiration (default 14 days; never drops on attempt count)
      - Independent per-job retry scheduling (one failing job never blocks others)
      - Multi-day power-off catch-up (skips empty missed days; always queues latest day)
      - Hot-reloading of `data/email_config.json` without restarting Vision
    """

    def __init__(
        self,
        shift_logger,
        config_path: str = DEFAULT_EMAIL_CONFIG_PATH,
        queue_path: str = DEFAULT_EMAIL_QUEUE_PATH,
        logo_paths: Optional[Dict[str, str]] = None,
        retry_interval_s: float = DEFAULT_RETRY_INTERVAL_S,
        max_retry_interval_s: float = DEFAULT_MAX_RETRY_INTERVAL_S,
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        smtp_sender=send_smtp_message,
    ) -> None:
        self.shift_logger = shift_logger
        self.config_path = config_path
        self.queue_path = queue_path
        self.logo_paths = dict(logo_paths or {})
        self.retry_interval_s = max(1.0, float(retry_interval_s))
        self.max_retry_interval_s = max(self.retry_interval_s, float(max_retry_interval_s))
        self.max_age_days = max(1, int(max_age_days))
        self._smtp_sender = smtp_sender
        self._lock = threading.Lock()
        self._warned_no_recipients = False
        self._warned_future_dates = False
        self._state: Dict[str, Any] = {
            "pending": [],
            "sent_dates": [],
            "handled_dates": [],
            "last_handled_date": None,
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
            if not isinstance(data, dict):
                return
            pending = [dict(j) for j in (data.get("pending") or []) if isinstance(j, dict)]
            last_sent_date = data.get("last_sent_date")

            sent_set = {str(d) for d in (data.get("sent_dates") or []) if d}
            if last_sent_date:
                sent_set.add(str(last_sent_date))

            handled_set = {str(d) for d in (data.get("handled_dates") or []) if d}
            handled_set.update(sent_set)
            for j in pending:
                if j.get("report_date"):
                    handled_set.add(str(j["report_date"]))

            last_handled_date = data.get("last_handled_date")
            if not last_handled_date and handled_set:
                last_handled_date = max(handled_set)

            self._state["pending"] = pending
            self._state["sent_dates"] = sorted(sent_set)[-_MAX_TRACKED_DATES:]
            self._state["handled_dates"] = sorted(handled_set)[-_MAX_TRACKED_DATES:]
            self._state["last_handled_date"] = last_handled_date
            self._state["last_sent_date"] = last_sent_date
            self._state["last_sent_at"] = data.get("last_sent_at")
            self._state["last_error"] = str(data.get("last_error") or "")
            self._state["last_error_at"] = data.get("last_error_at")
        except Exception as e:
            logger.warning(f"Could not load email queue state {self.queue_path}: {e}")

    def _persist_state_locked(self) -> None:
        if not self.queue_path:
            return
        # Keep tracked date lists bounded
        self._state["sent_dates"] = sorted(set(self._state["sent_dates"]))[-_MAX_TRACKED_DATES:]
        self._state["handled_dates"] = sorted(set(self._state["handled_dates"]))[-_MAX_TRACKED_DATES:]
        try:
            _atomic_write_json(self.queue_path, self._state, mode=0o600)
        except Exception as e:
            logger.error(f"Failed persisting email queue state: {e}")

    def _load_cfg_for_runtime(self) -> Dict[str, Any]:
        # Log missing-recipients warning once per unconfigured streak rather than every 15s
        cfg = load_email_config(self.config_path, warn_on_missing_recipients=False)
        if not cfg["recipients"]:
            if not self._warned_no_recipients:
                logger.warning(
                    "Daily report emailer has no recipients configured — set recipients in "
                    f"{self.config_path} (via `python app.py --setup-email`) or VISION_REPORT_RECIPIENTS."
                )
                self._warned_no_recipients = True
        else:
            self._warned_no_recipients = False
        return cfg

    def get_public_status(self) -> Dict[str, Any]:
        """Unauthenticated summary for /api/status — never exposes addresses, hosts, or raw SMTP errors."""
        cfg = self._load_cfg_for_runtime()
        with self._lock:
            return {
                "enabled": cfg["enabled"],
                "configured": cfg["configured"],
                "pending_count": len(self._state["pending"]),
                "recipient_count": len(cfg["recipients"]),
                "last_sent_date": self._state["last_sent_date"],
                "last_sent_at": self._state["last_sent_at"],
                "has_error": bool(self._state["last_error"]),
            }

    def get_admin_status(self) -> Dict[str, Any]:
        """Full emailer diagnostics for Supervisor-authenticated GET /api/email/status."""
        cfg = self._load_cfg_for_runtime()
        with self._lock:
            return {
                "enabled": cfg["enabled"],
                "configured": cfg["configured"],
                "smtp_host": cfg["smtp_host"],
                "smtp_port": cfg["smtp_port"],
                "use_ssl": cfg["use_ssl"],
                "from_addr": cfg["from_addr"],
                "recipients": list(cfg["recipients"]),
                "recipient_count": len(cfg["recipients"]),
                "pending_count": len(self._state["pending"]),
                "pending_dates": [j.get("report_date") for j in self._state["pending"]],
                "last_sent_date": self._state["last_sent_date"],
                "last_sent_at": self._state["last_sent_at"],
                "last_handled_date": self._state["last_handled_date"],
                "has_error": bool(self._state["last_error"]),
                "last_error": self._state["last_error"],
                "last_error_at": self._state["last_error_at"],
            }

    def _record_handled_date_locked(self, report_date: str) -> None:
        if report_date not in self._state["handled_dates"]:
            self._state["handled_dates"].append(report_date)
        cur = self._state.get("last_handled_date")
        if cur is None or report_date > cur:
            self._state["last_handled_date"] = report_date

    def _is_date_already_handled_locked(self, report_date: str) -> bool:
        if report_date in self._state["handled_dates"]:
            return True
        if report_date in self._state["sent_dates"]:
            return True
        if self._state.get("last_sent_date") == report_date:
            return True
        if any(j.get("report_date") == report_date for j in self._state["pending"]):
            return True
        return False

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
            if self._is_date_already_handled_locked(report_date):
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
            self._record_handled_date_locked(report_date)
            self._persist_state_locked()
            logger.info(
                f"Queued daily report email for operational date {report_date} "
                f"({job['start_ts']} -> {job['end_ts']})"
            )
            return dict(job)

    def enqueue_missing_daily_reports(
        self,
        *,
        now: Optional[datetime] = None,
        reset_hour: int = 5,
        reset_minute: int = 0,
        expected_pouches: int = 22,
    ) -> List[Dict[str, Any]]:
        """
        Queue every completed operational day (reset_hour:reset_minute -> next day - 1s)
        since the last handled day, up to `max_age_days` (default 14) back:
          - On first run with no prior state (`last_handled_date` and `last_sent_date` both None),
            evaluates ONLY the latest completed day so historical DB rows are never spammed.
          - Skips older missed days with 0 crates, but ALWAYS queues the most recent
            completed day even if it had 0 crates.
          - Persists every evaluated/queued date in `handled_dates` so restarts never duplicate.
        """
        ref_now = now or datetime.now()
        latest_boundary = latest_daily_reset_boundary(ref_now, hour=reset_hour, minute=reset_minute)
        latest_report_date = (latest_boundary - timedelta(days=1)).date()

        with self._lock:
            recorded_strs = set(self._state["handled_dates"]) | set(self._state["sent_dates"])
            all_parsed = [d for d in (_parse_iso_date(s) for s in recorded_strs) if d is not None]
            future_dates = [d for d in all_parsed if d > latest_report_date]
            # Also notice if last_handled_date / last_sent_date are in the future
            for k in ("last_handled_date", "last_sent_date"):
                kd = _parse_iso_date(self._state.get(k))
                if kd is not None and kd > latest_report_date:
                    future_dates.append(kd)

            eligible_dates = [d for d in all_parsed if d <= latest_report_date]
            anchor_date = max(eligible_dates) if eligible_dates else None

            if future_dates:
                if not self._warned_future_dates:
                    max_fut = max(future_dates).isoformat()
                    logger.warning(
                        f"Future report date(s) detected in email state (latest={max_fut}, "
                        f"current completed day={latest_report_date.isoformat()}) — ignoring "
                        f"future dates for anchor calculation without deleting them."
                    )
                    self._warned_future_dates = True
            else:
                self._warned_future_dates = False

        if anchor_date is None:
            candidate_dates = [latest_report_date]
        else:
            if anchor_date >= latest_report_date:
                return []
            earliest_allowed = ref_now.date() - timedelta(days=self.max_age_days)
            start_date = max(anchor_date + timedelta(days=1), earliest_allowed)
            if start_date > latest_report_date:
                return []
            candidate_dates = []
            cur_d = start_date
            while cur_d <= latest_report_date:
                candidate_dates.append(cur_d)
                cur_d += timedelta(days=1)

        queued_jobs: List[Dict[str, Any]] = []
        changed = False

        for d in candidate_dates:
            d_str = d.strftime("%Y-%m-%d")
            day_start_dt = datetime(d.year, d.month, d.day, reset_hour, reset_minute, 0)
            day_end_dt = day_start_dt + timedelta(days=1) - timedelta(seconds=1)
            start_ts = day_start_dt.strftime("%Y-%m-%dT%H:%M:%S")
            end_ts = day_end_dt.strftime("%Y-%m-%dT%H:%M:%S")
            is_latest = (d == latest_report_date)

            with self._lock:
                already = self._is_date_already_handled_locked(d_str)
            if already:
                continue

            should_queue = is_latest
            if not is_latest:
                crate_count = self.shift_logger.count_crates_in_range(start_ts, end_ts)
                should_queue = crate_count > 0

            with self._lock:
                if self._is_date_already_handled_locked(d_str):
                    continue
                if should_queue:
                    job = {
                        "report_date": d_str,
                        "start_ts": start_ts,
                        "end_ts": end_ts,
                        "expected_pouches": int(expected_pouches),
                        "attempts": 0,
                        "next_attempt_at": 0.0,
                        "queued_at": ref_now.isoformat(timespec="seconds"),
                    }
                    self._state["pending"].append(job)
                    queued_jobs.append(dict(job))
                    logger.info(
                        f"Queued daily report email for operational date {d_str} "
                        f"({start_ts} -> {end_ts})"
                    )
                else:
                    logger.info(
                        f"Skipped empty missed operational date {d_str} (0 crates audited)."
                    )
                self._record_handled_date_locked(d_str)
                changed = True

        if changed:
            with self._lock:
                self._persist_state_locked()

        return queued_jobs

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
            "not_counted": cs["not_counted"],
            "low_confidence": cs["low_confidence"],
            "pouches_counted_crates": cs["pouches_counted_crates"],
            "avg_pouches_per_crate": cs["avg_pouches_per_crate"],
            "total_pouches": cs["crate_pouches_sum"],
            "pouch_green": sum(int(c.get("pouch_green", 0) or 0) for c in crates if c.get("pouches_counted") != 0),
            "pouch_orange": sum(int(c.get("pouch_orange", 0) or 0) for c in crates if c.get("pouches_counted") != 0),
            "pouch_purple": sum(int(c.get("pouch_purple", 0) or 0) for c in crates if c.get("pouches_counted") != 0),
        }

    def send_range_report_now(
        self,
        *,
        start_ts: str,
        end_ts: str,
        report_date: str,
        expected_pouches: int = 22,
        is_test: bool = False,
        recipients_override: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Generate PDF+CSV for [start_ts, end_ts] and send immediately via SMTP."""
        if is_test and recipients_override is None:
            raise ValueError("Test emails require an explicit 'recipients' list.")

        validated_override: Optional[List[str]] = None
        if recipients_override is not None:
            validated_override = parse_and_validate_recipients(recipients_override)

        cfg = self._load_cfg_for_runtime()
        if not cfg["enabled"]:
            raise RuntimeError("Daily report emailer is disabled in email_config.json")
        if validated_override is not None:
            # For an explicit override (e.g. test send), SMTP host/from/auth must be configured
            smtp_ready = bool(
                cfg["smtp_host"]
                and cfg["from_addr"]
                and (cfg["smtp_password"] or not cfg["smtp_user"])
            )
            if not smtp_ready:
                raise RuntimeError(
                    "SMTP email not configured — run `python app.py --setup-email` on the Pi"
                )
            recipients = validated_override
        else:
            if not cfg["configured"]:
                raise RuntimeError(
                    "SMTP email not configured — run `python app.py --setup-email` on the Pi"
                )
            recipients = cfg["recipients"]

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

    def _is_job_expired(self, report_date: str, ref_dt: datetime) -> bool:
        rep_d = _parse_iso_date(report_date)
        if rep_d is None:
            return False
        return (ref_dt.date() - rep_d).days > self.max_age_days

    @staticmethod
    def _is_job_in_future(job: Dict[str, Any], ref_dt: datetime) -> bool:
        """Return True if the job's operational day has not ended yet according to `ref_dt`."""
        end_ts = job.get("end_ts")
        if end_ts:
            try:
                end_dt = datetime.fromisoformat(str(end_ts).strip().replace(" ", "T"))
                return ref_dt <= end_dt
            except ValueError:
                pass
        rep_d = _parse_iso_date(job.get("report_date"))
        if rep_d is not None:
            return ref_dt.date() <= rep_d
        return False

    def _compute_backoff_s(self, attempts: int) -> float:
        exp = max(0, int(attempts) - 1)
        return min(self.retry_interval_s * (2 ** exp), self.max_retry_interval_s)

    def process_pending(
        self,
        now_ts: Optional[float] = None,
        now_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Attempt delivery of ALL due queued daily report emails:
          - Never drops a job by attempt count; expires jobs strictly when `report_date`
            is older than `max_age_days` (default 14 days), logging an error.
          - Uses exponential backoff: 5 min doubling up to 60 min per job.
          - When SMTP is unconfigured or email is disabled, keeps jobs queued without
            incrementing attempts or setting long backoffs, so setup takes effect on
            the very next tick without a restart.
          - One failing job never blocks other due jobs.
        """
        if now_dt is not None and now_ts is None:
            cur_ts = now_dt.timestamp()
        else:
            cur_ts = time.time() if now_ts is None else float(now_ts)

        if now_dt is not None:
            ref_dt = now_dt
        elif cur_ts >= 946684800.0:  # >= 2000-01-01 Unix epoch
            ref_dt = datetime.fromtimestamp(cur_ts)
        else:
            ref_dt = datetime.now()

        # 1. Expire jobs whose report_date is older than max_age_days
        expired_count = 0
        with self._lock:
            if not self._state["pending"]:
                return {"sent": 0, "remaining": 0, "expired": 0}
            kept: List[Dict[str, Any]] = []
            for j in self._state["pending"]:
                rdate = str(j.get("report_date") or "")
                if self._is_job_expired(rdate, ref_dt):
                    logger.error(
                        f"Expiring undelivered daily report email for {rdate}: "
                        f"older than {self.max_age_days} days (after {j.get('attempts', 0)} attempts)."
                    )
                    if rdate:
                        self._record_handled_date_locked(rdate)
                    expired_count += 1
                else:
                    kept.append(j)
            if expired_count:
                self._state["pending"] = kept
                self._persist_state_locked()
            if not self._state["pending"]:
                return {"sent": 0, "remaining": 0, "expired": expired_count}

        # 2. Check config before attempting delivery (keep jobs queued & attempts untouched)
        cfg = self._load_cfg_for_runtime()
        if not cfg["enabled"] or not cfg["configured"]:
            reason = "disabled" if not cfg["enabled"] else "unconfigured"
            with self._lock:
                rem = len(self._state["pending"])
            return {"sent": 0, "remaining": rem, "expired": expired_count, "deferred_reason": reason}

        # 3. Snapshot all due jobs whose operational day has ended (skip future-dated jobs cleanly)
        with self._lock:
            due_jobs = []
            future_pending = []
            for j in self._state["pending"]:
                if self._is_job_in_future(j, ref_dt):
                    future_pending.append(str(j.get("report_date") or j.get("end_ts") or ""))
                    continue
                next_at = float(j.get("next_attempt_at", 0.0))
                if cur_ts >= next_at or (next_at - cur_ts) > self.max_retry_interval_s:
                    due_jobs.append(dict(j))
            if future_pending and not self._warned_future_dates:
                logger.warning(
                    f"Deferring future-dated pending report(s) {future_pending} until "
                    f"their operational day ends (current clock={ref_dt.isoformat(timespec='seconds')})."
                )
                self._warned_future_dates = True

        sent_count = 0
        last_err_str = ""
        for job in due_jobs:
            rdate = str(job["report_date"])
            try:
                res = self.send_range_report_now(
                    start_ts=job["start_ts"],
                    end_ts=job["end_ts"],
                    report_date=rdate,
                    expected_pouches=int(job.get("expected_pouches", 22)),
                    is_test=False,
                )
                with self._lock:
                    self._state["pending"] = [
                        j for j in self._state["pending"] if j.get("report_date") != rdate
                    ]
                    if rdate not in self._state["sent_dates"]:
                        self._state["sent_dates"].append(rdate)
                    self._record_handled_date_locked(rdate)
                    prev_sent = self._state.get("last_sent_date")
                    if prev_sent is None or rdate >= prev_sent:
                        self._state["last_sent_date"] = rdate
                    self._state["last_sent_at"] = ref_dt.isoformat(timespec="seconds")
                    if not last_err_str and not self._state["pending"]:
                        self._state["last_error"] = ""
                        self._state["last_error_at"] = None
                    self._persist_state_locked()
                sent_count += 1
                logger.info(
                    f"Daily report email sent for {rdate} to {len(res['recipients'])} recipient(s) "
                    f"({res['total_crates']} crates, {res['total_pouches']} pouches)."
                )
            except Exception as e:
                last_err_str = str(e)
                with self._lock:
                    for item in self._state["pending"]:
                        if item.get("report_date") == rdate:
                            item["attempts"] = int(item.get("attempts", 0)) + 1
                            backoff_s = self._compute_backoff_s(item["attempts"])
                            item["next_attempt_at"] = cur_ts + backoff_s
                            break
                    self._state["last_error"] = last_err_str
                    self._state["last_error_at"] = ref_dt.isoformat(timespec="seconds")
                    self._persist_state_locked()
                    rem = len(self._state["pending"])
                logger.warning(
                    f"Daily report email for {rdate} deferred ({rem} pending, next retry in "
                    f"{int(self._compute_backoff_s(job.get('attempts', 0) + 1))}s): {last_err_str}"
                )

        with self._lock:
            remaining = len(self._state["pending"])
            if sent_count > 0 and not last_err_str and remaining == 0:
                self._state["last_error"] = ""
                self._state["last_error_at"] = None
                self._persist_state_locked()

        out: Dict[str, Any] = {"sent": sent_count, "remaining": remaining, "expired": expired_count}
        if last_err_str:
            out["error"] = last_err_str
        return out


def run_setup_email_cli(config_path: str = DEFAULT_EMAIL_CONFIG_PATH) -> int:
    """Interactive CLI wizard: `python app.py --setup-email`."""
    print("\n=== Vision Daily 05:00 AM Report Email Setup ===")
    existing = load_email_config(config_path, warn_on_missing_recipients=False)
    def_host = existing["smtp_host"] or "smtp.gmail.com"
    def_port = existing["smtp_port"] or 587
    def_user = existing["smtp_user"] or ""
    def_from = existing["from_addr"] or def_user
    def_rcpts = ", ".join(existing["recipients"])

    host = input(f"SMTP Host [{def_host}]: ").strip() or def_host
    port_in = input(f"SMTP Port (587=STARTTLS, 465=SSL) [{def_port}]: ").strip()
    port = int(port_in) if port_in.isdigit() else int(def_port)
    use_ssl = (port == 465)
    user = input(f"SMTP Username / Sender Email [{def_user}]: ").strip() or def_user
    password = getpass.getpass("SMTP Password / App Password (hidden, blank keeps existing): ")
    if not password:
        password = existing.get("smtp_password", "")
    from_addr = input(f"From Address [{def_from or user}]: ").strip() or def_from or user

    while True:
        prompt = f"Recipients (comma-separated) [{def_rcpts}]: " if def_rcpts else "Recipients (comma-separated): "
        rcpts_in = input(prompt).strip() or def_rcpts
        try:
            recipients = parse_and_validate_recipients(rcpts_in)
            break
        except ValueError as e:
            print(f"  Error: {e} Please re-enter valid recipient email address(es).")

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
    print(f"Recipients ({len(recipients)}): {', '.join(recipients)}")
    print("Changes take effect immediately — no service restart required.")
    return 0
