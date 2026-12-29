#!/usr/bin/env python3
"""
Power-Cut Safe SQLite Shift Logger, Per-Crate Auditor & CSV/PDF Report Generator
================================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Persists shift totals, individual crate audit records (CRATE-0001, CRATE-0002, ...)
with pouch counts and fill classification (FILLED / UNDERFILLED / OVERFILLED / EMPTY),
and generates branded CSV & PDF supervisor reports with Goose & MEXai logos.
"""

import contextlib
import csv
import io
import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, Optional, Tuple

from counting import classify_crate_fill

logger = logging.getLogger("ShiftLogger")

EXPECTED_POUCHES_DEFAULT = int(os.environ.get("EXPECTED_POUCHES_PER_CRATE", "22"))


def _parse_single_bound(raw: Optional[str], is_end: bool) -> Optional[str]:
    """Parse an ISO date or date+time string into canonical YYYY-MM-DDTHH:MM:SS."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s_norm = s.replace(" ", "T")
    if len(s_norm) == 10:  # YYYY-MM-DD
        dt = datetime.strptime(s_norm, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%dT23:59:59" if is_end else "%Y-%m-%dT00:00:00")
    if len(s_norm) == 16:  # YYYY-MM-DDTHH:MM
        dt = datetime.strptime(s_norm, "%Y-%m-%dT%H:%M")
        return dt.strftime("%Y-%m-%dT%H:%M:59" if is_end else "%Y-%m-%dT%H:%M:00")
    if len(s_norm) == 19:  # YYYY-MM-DDTHH:MM:SS
        dt = datetime.strptime(s_norm, "%Y-%m-%dT%H:%M:%S")
        return dt.strftime("%Y-%m-%dT%H:%M:%S")
    raise ValueError(
        f"Invalid date/time format '{raw}'. Expected YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]."
    )


def parse_export_range(
    start_raw: Optional[str],
    end_raw: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Validate & normalize optional start/end export query parameters."""
    start_ts = _parse_single_bound(start_raw, is_end=False)
    end_ts = _parse_single_bound(end_raw, is_end=True)
    if start_ts and end_ts and start_ts > end_ts:
        raise ValueError("Start date/time must be earlier than or equal to end date/time.")
    return start_ts, end_ts


def parse_daily_reset_time(spec: Optional[str]) -> Optional[Tuple[int, int]]:
    """
    Parse daily shift auto-reset time string 'HH:MM' (24-hour local time).
    Returns None if disabled ('off', 'none', 'false', '').
    Defaults to (5, 0) if invalid.
    """
    if spec is None:
        return (5, 0)
    s = str(spec).strip().lower()
    if s in ("", "off", "none", "false", "0", "disabled"):
        return None
    parts = s.split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return (h, m)
    raise ValueError(f"Invalid AUTO_SHIFT_RESET_TIME '{spec}'. Expected HH:MM (24h) or 'off'.")


def latest_daily_reset_boundary(now: datetime, hour: int = 5, minute: int = 0) -> datetime:
    """Return the most recent local HH:MM:00 rollover timestamp at or before `now`."""
    today_boundary = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now >= today_boundary:
        return today_boundary
    return today_boundary - timedelta(days=1)


def next_daily_reset_time(now: datetime, hour: int = 5, minute: int = 0) -> datetime:
    """Return the next upcoming local HH:MM:00 rollover timestamp strictly after `now`."""
    today_boundary = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < today_boundary:
        return today_boundary
    return today_boundary + timedelta(days=1)


def should_auto_rotate_shift(
    started_at_iso: Optional[str],
    now: datetime,
    hour: int = 5,
    minute: int = 0,
) -> bool:
    """
    Return True when the active shift started strictly before the most recent daily
    rollover boundary (default 05:00 AM local time). Handles both live 05:00 crossing
    and power-off/reboot recovery across 05:00 without ever double-rotating.
    """
    if not started_at_iso:
        return False
    try:
        started_dt = datetime.fromisoformat(str(started_at_iso).strip().replace(" ", "T"))
    except Exception:
        return False
    boundary = latest_daily_reset_boundary(now, hour=hour, minute=minute)
    return started_dt < boundary


class ShiftLogger:
    def __init__(self, db_path: str = "data/milma_shifts.db"):
        self.db_path = db_path
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()
        self.active_shift_id = self._ensure_active_shift()

    def _connect(self, autocommit: bool = False) -> sqlite3.Connection:
        kwargs: Dict[str, Any] = {"timeout": 10.0}
        if autocommit:
            kwargs["isolation_level"] = None
        conn = sqlite3.connect(self.db_path, **kwargs)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA synchronous=FULL;")
        return conn

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection, commit/rollback on exit, and always close it."""
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _backup_before_migration(self, src_conn: sqlite3.Connection) -> Optional[str]:
        """Create a consistent SQLite online backup in <db_dir>/backups/ prior to schema migration."""
        if not self.db_path or self.db_path == ":memory:" or not os.path.exists(self.db_path):
            return None
        db_dir = os.path.dirname(self.db_path) or "."
        backup_dir = os.path.join(db_dir, "backups")
        os.makedirs(backup_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.splitext(os.path.basename(self.db_path))[0]
        backup_path = os.path.join(backup_dir, f"{base}_pre_migration_{ts}.db")
        dst_conn = sqlite3.connect(backup_path)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
        logger.info(f"Pre-migration DB backup written to {backup_path}")
        return backup_path

    def _init_db(self) -> None:
        with self._lock, self._db() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_code TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    total_pouches INTEGER NOT NULL DEFAULT 0,
                    total_crates INTEGER NOT NULL DEFAULT 0,
                    pouch_green INTEGER NOT NULL DEFAULT 0,
                    pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0,
                    empty_trays INTEGER NOT NULL DEFAULT 0,
                    underfilled_alerts INTEGER NOT NULL DEFAULT 0,
                    overfilled_alerts INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS crossing_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_id INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    class_name TEXT NOT NULL,
                    track_id INTEGER,
                    confidence REAL,
                    audit_status TEXT,
                    FOREIGN KEY (shift_id) REFERENCES shifts(id)
                );

                CREATE TABLE IF NOT EXISTS crate_audits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_id INTEGER NOT NULL,
                    crate_seq INTEGER NOT NULL,
                    crate_code TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    crate_type TEXT NOT NULL,
                    pouch_count INTEGER NOT NULL DEFAULT 0,
                    expected_pouches INTEGER NOT NULL DEFAULT 22,
                    fill_status TEXT NOT NULL,
                    pouch_green INTEGER NOT NULL DEFAULT 0,
                    pouch_orange INTEGER NOT NULL DEFAULT 0,
                    pouch_purple INTEGER NOT NULL DEFAULT 0,
                    track_id INTEGER,
                    confidence REAL,
                    low_confidence INTEGER NOT NULL DEFAULT 0,
                    pouches_counted INTEGER,
                    FOREIGN KEY (shift_id) REFERENCES shifts(id)
                );

                CREATE INDEX IF NOT EXISTS idx_events_shift_id
                    ON crossing_events(shift_id);
                CREATE INDEX IF NOT EXISTS idx_crate_audits_shift_id
                    ON crate_audits(shift_id);
                CREATE INDEX IF NOT EXISTS idx_crate_audits_timestamp
                    ON crate_audits(timestamp);
                """
            )
            # Auto-migrate existing DBs without losing shift data (back up once before altering!)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(crate_audits)").fetchall()}
            need_low_conf = "low_confidence" not in cols
            need_pouches_counted = "pouches_counted" not in cols
            if need_low_conf or need_pouches_counted:
                self._backup_before_migration(conn)
                if need_low_conf:
                    conn.execute("ALTER TABLE crate_audits ADD COLUMN low_confidence INTEGER NOT NULL DEFAULT 0;")
                    logger.info("Migrated crate_audits table: added low_confidence column.")
                if need_pouches_counted:
                    # Leave existing rows as NULL (unknown) for strict backward compatibility
                    conn.execute("ALTER TABLE crate_audits ADD COLUMN pouches_counted INTEGER;")
                    logger.info("Migrated crate_audits table: added pouches_counted column (old rows left NULL/unknown).")
                conn.commit()

    @staticmethod
    def _generate_shift_code() -> str:
        now = datetime.now()
        hour = now.hour
        if 5 <= hour < 14:
            slot = "MORNING"
        elif 14 <= hour < 22:
            slot = "EVENING"
        else:
            slot = "NIGHT"
        return f"MILMA-{now.strftime('%Y%m%d')}-{slot}-{now.strftime('%H%M')}"

    def _ensure_active_shift(self) -> int:
        with self._lock, self._db() as conn:
            row = conn.execute(
                "SELECT id FROM shifts WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                return int(row["id"])
            now_iso = datetime.now().isoformat(timespec="seconds")
            cur = conn.execute(
                "INSERT INTO shifts (shift_code, started_at) VALUES (?, ?)",
                (self._generate_shift_code(), now_iso),
            )
            return int(cur.lastrowid)

    def get_active_shift(self) -> Dict[str, Any]:
        with self._lock, self._db() as conn:
            row = conn.execute(
                "SELECT * FROM shifts WHERE id = ?", (self.active_shift_id,)
            ).fetchone()
            if not row:
                return {}
            d = dict(row)
            stats_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN low_confidence = 1 AND (pouches_counted IS NULL OR pouches_counted != 0) THEN 1 ELSE 0 END), 0) AS low_conf_cnt,
                    COALESCE(SUM(CASE WHEN pouches_counted IS NULL OR pouches_counted != 0 THEN 1 ELSE 0 END), 0) AS counted_crates,
                    COALESCE(SUM(CASE WHEN pouches_counted IS NULL OR pouches_counted != 0 THEN pouch_count ELSE 0 END), 0) AS counted_pouches,
                    COALESCE(SUM(CASE WHEN pouches_counted = 0 THEN 1 ELSE 0 END), 0) AS not_counted_crates
                FROM crate_audits
                WHERE shift_id = ?
                """,
                (self.active_shift_id,),
            ).fetchone()
            d["low_confidence_crates"] = int(stats_row["low_conf_cnt"]) if stats_row else 0
            d["pouches_counted_crates"] = int(stats_row["counted_crates"]) if stats_row else 0
            d["pouches_in_counted_crates"] = int(stats_row["counted_pouches"]) if stats_row else 0
            d["not_counted_crates"] = int(stats_row["not_counted_crates"]) if stats_row else 0
            return d

    def get_last_crate_audit(self, shift_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        target_id = shift_id if shift_id is not None else self.active_shift_id
        with self._lock, self._db() as conn:
            row = conn.execute(
                "SELECT * FROM crate_audits WHERE shift_id = ? ORDER BY crate_seq DESC LIMIT 1",
                (target_id,),
            ).fetchone()
            return dict(row) if row else None

    def record_crossing(
        self,
        event_type: str,
        class_name: str,
        track_id: Optional[int] = None,
        confidence: float = 0.0,
        audit_status: str = "",
    ) -> None:
        """Record a pouch crossing event and update shift pouch counters."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        col_updates = []
        if event_type == "pouch":
            col_updates.append("total_pouches = total_pouches + 1")
            if class_name == "pouch_green":
                col_updates.append("pouch_green = pouch_green + 1")
            elif class_name == "pouch_orange":
                col_updates.append("pouch_orange = pouch_orange + 1")
            elif class_name == "pouch_purple":
                col_updates.append("pouch_purple = pouch_purple + 1")
        elif event_type == "crate":
            col_updates.append("total_crates = total_crates + 1")
            if class_name == "empty_tray":
                col_updates.append("empty_trays = empty_trays + 1")
            if "UNDERFILLED" in audit_status:
                col_updates.append("underfilled_alerts = underfilled_alerts + 1")
            elif "OVERFILLED" in audit_status:
                col_updates.append("overfilled_alerts = overfilled_alerts + 1")

        conf_pct = round(float(confidence) * 100.0, 1) if confidence <= 1.0 else round(float(confidence), 1)
        with self._lock, self._db() as conn:
            conn.execute(
                """
                INSERT INTO crossing_events
                    (shift_id, timestamp, event_type, class_name, track_id, confidence, audit_status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (self.active_shift_id, now_iso, event_type, class_name, track_id, conf_pct, audit_status),
            )
            if col_updates:
                conn.execute(
                    f"UPDATE shifts SET {', '.join(col_updates)} WHERE id = ?",
                    (self.active_shift_id,),
                )

    def record_crate_audit(
        self,
        crate_type: str,
        pouch_count: int,
        pouch_green: int = 0,
        pouch_orange: int = 0,
        pouch_purple: int = 0,
        track_id: Optional[int] = None,
        confidence: float = 0.0,
        expected_pouches: int = EXPECTED_POUCHES_DEFAULT,
        low_confidence: bool = False,
        pouches_counted: Optional[bool] = True,
    ) -> Dict[str, Any]:
        """
        Atomically record a crate crossing with its sequential Crate ID (CRATE-0001, ...),
        contained pouch count, per-color breakdown, fill classification, low_confidence flag,
        and pouches_counted flag inside a single explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK
        transaction.
        """
        now_iso = datetime.now().isoformat(timespec="seconds")
        pouches_counted_val = None if pouches_counted is None else (1 if pouches_counted else 0)
        if pouches_counted is False:
            pouch_count = 0
            pouch_green = 0
            pouch_orange = 0
            pouch_purple = 0
            low_confidence = False
        fill_status = classify_crate_fill(pouch_count, expected_pouches, pouches_counted=pouches_counted)
        conf_pct = round(float(confidence) * 100.0, 1) if confidence <= 1.0 else round(float(confidence), 1)
        low_conf_int = 1 if low_confidence else 0

        col_updates = [
            "total_crates = total_crates + 1",
            "total_pouches = total_pouches + ?",
            "pouch_green = pouch_green + ?",
            "pouch_orange = pouch_orange + ?",
            "pouch_purple = pouch_purple + ?",
        ]
        params: List[Any] = [int(pouch_count), int(pouch_green), int(pouch_orange), int(pouch_purple)]
        if fill_status != "NOT_COUNTED":
            if crate_type == "empty_tray" or fill_status == "EMPTY":
                col_updates.append("empty_trays = empty_trays + 1")
            if fill_status == "UNDERFILLED":
                col_updates.append("underfilled_alerts = underfilled_alerts + 1")
            elif fill_status == "OVERFILLED":
                col_updates.append("overfilled_alerts = overfilled_alerts + 1")
        params.append(self.active_shift_id)

        with self._lock:
            conn = self._connect(autocommit=True)
            try:
                conn.execute("BEGIN IMMEDIATE")
                seq_row = conn.execute(
                    "SELECT COALESCE(MAX(crate_seq), 0) AS max_seq FROM crate_audits WHERE shift_id = ?",
                    (self.active_shift_id,),
                ).fetchone()
                next_seq = int(seq_row["max_seq"]) + 1
                crate_code = f"CRATE-{next_seq:04d}"

                cur = conn.execute(
                    """
                    INSERT INTO crate_audits (
                        shift_id, crate_seq, crate_code, timestamp, crate_type,
                        pouch_count, expected_pouches, fill_status,
                        pouch_green, pouch_orange, pouch_purple, track_id, confidence,
                        low_confidence, pouches_counted
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.active_shift_id,
                        next_seq,
                        crate_code,
                        now_iso,
                        crate_type,
                        int(pouch_count),
                        int(expected_pouches),
                        fill_status,
                        int(pouch_green),
                        int(pouch_orange),
                        int(pouch_purple),
                        track_id,
                        conf_pct,
                        low_conf_int,
                        pouches_counted_val,
                    ),
                )
                if fill_status == "NOT_COUNTED":
                    ev_audit = f"{crate_code}: NOT COUNTED"
                else:
                    lc_tag = " [LOW_CONF]" if low_conf_int else ""
                    ev_audit = f"{crate_code}: {pouch_count}/{expected_pouches} ({fill_status}){lc_tag}"
                conn.execute(
                    """
                    INSERT INTO crossing_events
                        (shift_id, timestamp, event_type, class_name, track_id, confidence, audit_status)
                    VALUES (?, ?, 'crate', ?, ?, ?, ?)
                    """,
                    (
                        self.active_shift_id,
                        now_iso,
                        crate_type,
                        track_id,
                        conf_pct,
                        ev_audit,
                    ),
                )
                conn.execute(
                    f"UPDATE shifts SET {', '.join(col_updates)} WHERE id = ?",
                    tuple(params),
                )
                row = conn.execute("SELECT * FROM crate_audits WHERE id = ?", (cur.lastrowid,)).fetchone()
                conn.execute("COMMIT")
                return dict(row) if row else {}
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def get_crate_audits(
        self,
        shift_id: Optional[int] = None,
        limit: int = 200,
        newest_first: bool = False,
    ) -> List[Dict[str, Any]]:
        target_id = shift_id if shift_id is not None else self.active_shift_id
        order = "DESC" if newest_first else "ASC"
        with self._lock, self._db() as conn:
            rows = conn.execute(
                f"SELECT * FROM crate_audits WHERE shift_id = ? ORDER BY crate_seq {order} LIMIT ?",
                (target_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def start_new_shift(self, notes: str = "") -> Dict[str, Any]:
        """Close the current shift into history and open a clean new shift."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock, self._db() as conn:
            conn.execute(
                "UPDATE shifts SET ended_at = ?, notes = CASE WHEN ? != '' THEN ? ELSE notes END WHERE id = ? AND ended_at IS NULL",
                (now_iso, notes, notes, self.active_shift_id),
            )
            cur = conn.execute(
                "INSERT INTO shifts (shift_code, started_at) VALUES (?, ?)",
                (self._generate_shift_code(), now_iso),
            )
            self.active_shift_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM shifts WHERE id = ?", (self.active_shift_id,)).fetchone()
            return dict(row)

    def reset_all_data(self) -> Dict[str, Any]:
        """Wipe all shift history, crate audits, and crossing events and start fresh from Shift #1 / CRATE-0001."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock, self._db() as conn:
            conn.executescript(
                """
                DELETE FROM crate_audits;
                DELETE FROM crossing_events;
                DELETE FROM shifts;
                DELETE FROM sqlite_sequence WHERE name IN ('shifts', 'crossing_events', 'crate_audits');
                """
            )
            cur = conn.execute(
                "INSERT INTO shifts (shift_code, started_at) VALUES (?, ?)",
                (self._generate_shift_code(), now_iso),
            )
            self.active_shift_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM shifts WHERE id = ?", (self.active_shift_id,)).fetchone()
            return dict(row)

    def get_recent_shifts(self, limit: int = 12) -> List[Dict[str, Any]]:
        with self._lock, self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM shifts ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def _effective_fill_status(c: Dict[str, Any]) -> str:
        pc = c.get("pouches_counted")
        raw_status = str(c.get("fill_status") or "").upper()
        if pc == 0 or raw_status == "NOT_COUNTED":
            return "NOT_COUNTED"
        if int(c.get("pouch_count", 0) or 0) == 0:
            return "EMPTY"
        return raw_status or "UNKNOWN"

    def _compute_crate_summary(self, crates: List[Dict[str, Any]]) -> Dict[str, Any]:
        filled = 0
        underfilled = 0
        overfilled = 0
        empty = 0
        not_counted = 0
        low_conf = 0
        counted_crates = 0
        total_p = 0
        for c in crates:
            st = self._effective_fill_status(c)
            if st == "NOT_COUNTED":
                not_counted += 1
                continue
            counted_crates += 1
            total_p += int(c.get("pouch_count", 0) or 0)
            if st == "FILLED":
                filled += 1
            elif st == "UNDERFILLED":
                underfilled += 1
            elif st == "OVERFILLED":
                overfilled += 1
            elif st == "EMPTY":
                empty += 1
            if int(c.get("low_confidence", 0) or 0) == 1:
                low_conf += 1
        avg_pouches = round(total_p / counted_crates, 1) if counted_crates > 0 else None
        return {
            "total_crates": len(crates),
            "filled": filled,
            "underfilled": underfilled,
            "overfilled": overfilled,
            "empty": empty,
            "not_counted": not_counted,
            "low_confidence": low_conf,
            "pouches_counted_crates": counted_crates,
            "crate_pouches_sum": total_p,
            "avg_pouches_per_crate": avg_pouches,
        }

    @staticmethod
    def _query_crates_in_range(
        conn: sqlite3.Connection,
        start_ts: Optional[str],
        end_ts: Optional[str],
        shift_id: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        clauses = []
        params: List[Any] = []
        if shift_id is not None:
            clauses.append("ca.shift_id = ?")
            params.append(int(shift_id))
        if start_ts is not None:
            clauses.append("ca.timestamp >= ?")
            params.append(start_ts)
        if end_ts is not None:
            clauses.append("ca.timestamp <= ?")
            params.append(end_ts)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"""
            SELECT ca.*, s.shift_code
            FROM crate_audits ca
            LEFT JOIN shifts s ON s.id = ca.shift_id
            {where_sql}
            ORDER BY ca.timestamp ASC, ca.id ASC
            """,
            params,
        ).fetchall()
        crates = [dict(r) for r in rows]
        seen_codes: List[str] = []
        for c in crates:
            sc = c.get("shift_code")
            if sc and sc not in seen_codes:
                seen_codes.append(sc)
        return crates, seen_codes

    def count_crates_in_range(self, start_ts: str, end_ts: str) -> int:
        """Fast count of audited crates inside [start_ts, end_ts] (inclusive)."""
        with self._lock, self._db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM crate_audits WHERE timestamp >= ? AND timestamp <= ?",
                (start_ts, end_ts),
            ).fetchone()
            return int(row[0]) if row else 0

    def export_shift_csv(
        self,
        shift_id: Optional[int] = None,
        scope: str = "single",
        expected_pouches: Optional[int] = None,
        start_ts: Optional[str] = None,
        end_ts: Optional[str] = None,
    ) -> str:
        """
        Generate crate-classified Excel-ready CSV report:
        - start_ts/end_ts set: Date/Time range report across shifts within [start_ts, end_ts]
        - scope='single': Branded header + Shift KPI summary + Crate-by-Crate table (CRATE-0001, ...)
        - scope='all': Summary table of all recorded shifts with Filled/Underfilled/Overfilled breakdowns
        """
        buf = io.StringIO()
        writer = csv.writer(buf)

        with self._lock, self._db() as conn:
            if start_ts is not None or end_ts is not None:
                crates, shift_codes = self._query_crates_in_range(
                    conn, start_ts=start_ts, end_ts=end_ts, shift_id=shift_id
                )
                cs = self._compute_crate_summary(crates)
                exp_target = int(
                    expected_pouches
                    if expected_pouches is not None
                    else (crates[-1]["expected_pouches"] if crates else EXPECTED_POUCHES_DEFAULT)
                )
                green_sum = sum(int(c.get("pouch_green", 0) or 0) for c in crates)
                orange_sum = sum(int(c.get("pouch_orange", 0) or 0) for c in crates)
                purple_sum = sum(int(c.get("pouch_purple", 0) or 0) for c in crates)

                writer.writerow(["VISION - DATE/TIME RANGE PRODUCTION & QUALITY AUDIT REPORT"])
                writer.writerow(["Developed By", "Goose Industrial Solutions Pvt Ltd"])
                writer.writerow(["Powered By", "MEXai"])
                writer.writerow(["Plant", "Milma Kottayam Dairy"])
                writer.writerow(["Period From", (start_ts or "BEGINNING").replace("T", " ")])
                writer.writerow(["Period To", (end_ts or "NOW").replace("T", " ")])
                writer.writerow(["Shifts Covered", ", ".join(shift_codes) if shift_codes else "None"])
                writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
                writer.writerow([])
                writer.writerow(["RANGE SUMMARY", "COUNT"])
                writer.writerow(["Total Crates Audited", cs["total_crates"]])
                writer.writerow([f"Filled Crates ({exp_target}/{exp_target})", cs["filled"]])
                writer.writerow([f"Underfilled Crates (<{exp_target})", cs["underfilled"]])
                writer.writerow([f"Overfilled Crates (>{exp_target})", cs["overfilled"]])
                writer.writerow([f"Empty Crates (0/{exp_target})", cs["empty"]])
                writer.writerow(["Not Counted Crates (Pouch Detection Off)", cs["not_counted"]])
                writer.writerow(["Low Confidence Crates (<3 frames)", cs["low_confidence"]])
                writer.writerow(["Total Pouches Across Crates", cs["crate_pouches_sum"]])
                writer.writerow([
                    "Average Pouches per Crate (Counted Only)",
                    f"{cs['avg_pouches_per_crate']:.1f}" if cs["avg_pouches_per_crate"] is not None else "N/A",
                ])
                writer.writerow(["Green Pouches", green_sum])
                writer.writerow(["Orange Pouches", orange_sum])
                writer.writerow(["Purple Pouches", purple_sum])
                writer.writerow([])
                writer.writerow([
                    "Crate ID",
                    "Shift Code",
                    "Timestamp",
                    "Crate Type",
                    "Pouches Counted",
                    "Expected Pouches",
                    "Fill Status",
                    "Green Pouches",
                    "Orange Pouches",
                    "Purple Pouches",
                    "Confidence (%)",
                    "Low Confidence",
                    "Summary",
                ])

                if not crates:
                    writer.writerow([
                        "--", "--", "--", "--", 0, exp_target,
                        "NO CRATES IN RANGE", 0, 0, 0, 0, "NO",
                        "No crates audited within the selected date/time range",
                    ])
                else:
                    for c in crates:
                        st = self._effective_fill_status(c)
                        if st == "NOT_COUNTED":
                            writer.writerow([
                                c["crate_code"],
                                c.get("shift_code") or "--",
                                (c["timestamp"] or "").replace("T", " "),
                                c["crate_type"],
                                "Not counted",
                                c["expected_pouches"],
                                "Not counted",
                                "--",
                                "--",
                                "--",
                                c["confidence"],
                                "NO",
                                f"In {c['crate_code']}, pouches were not counted (pouch detection off)",
                            ])
                        else:
                            is_lc = int(c.get("low_confidence", 0) or 0) == 1
                            lc_note = " [low confidence]" if is_lc else ""
                            if st == "EMPTY":
                                summary_txt = f"In {c['crate_code']}, crate was empty (0 pouches){lc_note}"
                                status_cell = "Empty"
                            else:
                                summary_txt = f"In {c['crate_code']}, there were {c['pouch_count']} pouches ({st.lower()}){lc_note}"
                                status_cell = st
                            writer.writerow([
                                c["crate_code"],
                                c.get("shift_code") or "--",
                                (c["timestamp"] or "").replace("T", " "),
                                c["crate_type"],
                                c["pouch_count"],
                                c["expected_pouches"],
                                status_cell,
                                c["pouch_green"],
                                c["pouch_orange"],
                                c["pouch_purple"],
                                c["confidence"],
                                "YES" if is_lc else "NO",
                                summary_txt,
                            ])
                return buf.getvalue()

            if scope == "all":
                writer.writerow(["VISION - Crate-Wise Production Audit Report (All Shifts)"])
                writer.writerow(["Developed By", "Goose Industrial Solutions Pvt Ltd"])
                writer.writerow(["Powered By", "MEXai"])
                writer.writerow(["Plant", "Milma Kottayam Dairy"])
                writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
                writer.writerow([])
                writer.writerow([
                    "Shift ID",
                    "Shift Code",
                    "Started At",
                    "Ended At",
                    "Total Crates",
                    "Filled Crates",
                    "Underfilled Crates",
                    "Overfilled Crates",
                    "Empty Crates",
                    "Not Counted Crates",
                    "Avg Pouches/Crate",
                    "Total Pouches",
                    "Green Pouches",
                    "Orange Pouches",
                    "Purple Pouches",
                    "Notes",
                ])
                shifts = conn.execute("SELECT * FROM shifts ORDER BY id DESC").fetchall()
                for s in shifts:
                    audits = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT fill_status, pouch_count, pouches_counted, low_confidence FROM crate_audits WHERE shift_id = ?",
                            (s["id"],),
                        ).fetchall()
                    ]
                    cs = self._compute_crate_summary(audits)
                    avg_str = f"{cs['avg_pouches_per_crate']:.1f}" if cs["avg_pouches_per_crate"] is not None else "N/A"
                    writer.writerow([
                        s["id"],
                        s["shift_code"],
                        s["started_at"],
                        s["ended_at"] or "ACTIVE",
                        max(int(s["total_crates"]), cs["total_crates"]),
                        cs["filled"],
                        max(int(s["underfilled_alerts"]), cs["underfilled"]),
                        max(int(s["overfilled_alerts"]), cs["overfilled"]),
                        max(int(s["empty_trays"]), cs["empty"]),
                        cs["not_counted"],
                        avg_str,
                        s["total_pouches"],
                        s["pouch_green"],
                        s["pouch_orange"],
                        s["pouch_purple"],
                        s["notes"] or "",
                    ])
                return buf.getvalue()

            target_id = shift_id if shift_id is not None else self.active_shift_id
            shift = conn.execute("SELECT * FROM shifts WHERE id = ?", (target_id,)).fetchone()
            if not shift:
                writer.writerow(["No shift found for ID", target_id])
                return buf.getvalue()

            crates = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM crate_audits WHERE shift_id = ? ORDER BY crate_seq ASC",
                    (target_id,),
                ).fetchall()
            ]
            cs = self._compute_crate_summary(crates)
            exp_target = int(
                expected_pouches
                if expected_pouches is not None
                else (crates[-1]["expected_pouches"] if crates else EXPECTED_POUCHES_DEFAULT)
            )

            writer.writerow(["VISION - CRATE-WISE PRODUCTION & QUALITY AUDIT REPORT"])
            writer.writerow(["Developed By", "Goose Industrial Solutions Pvt Ltd"])
            writer.writerow(["Powered By", "MEXai"])
            writer.writerow(["Plant", "Milma Kottayam Dairy"])
            writer.writerow(["Shift Code", shift["shift_code"]])
            writer.writerow(["Shift Started", shift["started_at"]])
            writer.writerow(["Shift Ended", shift["ended_at"] or "ACTIVE"])
            writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
            writer.writerow([])
            writer.writerow(["SHIFT SUMMARY", "COUNT"])
            writer.writerow(["Total Crates Audited", cs["total_crates"]])
            writer.writerow([f"Filled Crates ({exp_target}/{exp_target})", cs["filled"]])
            writer.writerow([f"Underfilled Crates (<{exp_target})", cs["underfilled"]])
            writer.writerow([f"Overfilled Crates (>{exp_target})", cs["overfilled"]])
            writer.writerow([f"Empty Crates (0/{exp_target})", cs["empty"]])
            writer.writerow(["Not Counted Crates (Pouch Detection Off)", cs["not_counted"]])
            writer.writerow(["Low Confidence Crates (<3 frames)", cs["low_confidence"]])
            writer.writerow(["Total Pouches Across Crates", cs["crate_pouches_sum"]])
            writer.writerow([
                "Average Pouches per Crate (Counted Only)",
                f"{cs['avg_pouches_per_crate']:.1f}" if cs["avg_pouches_per_crate"] is not None else "N/A",
            ])
            writer.writerow(["Tripwire Pouches Total", shift["total_pouches"]])
            writer.writerow([])
            writer.writerow([
                "Crate ID",
                "Timestamp",
                "Crate Type",
                "Pouches Counted",
                "Expected Pouches",
                "Fill Status",
                "Green Pouches",
                "Orange Pouches",
                "Purple Pouches",
                "Confidence (%)",
                "Low Confidence",
                "Summary",
            ])

            if not crates:
                writer.writerow(["--", "--", "--", 0, exp_target, "NO CRATES CROSSED YET", 0, 0, 0, 0, "NO", "No crates audited in this shift yet"])
            else:
                for c in crates:
                    st = self._effective_fill_status(c)
                    if st == "NOT_COUNTED":
                        writer.writerow([
                            c["crate_code"],
                            (c["timestamp"] or "").replace("T", " "),
                            c["crate_type"],
                            "Not counted",
                            c["expected_pouches"],
                            "Not counted",
                            "--",
                            "--",
                            "--",
                            c["confidence"],
                            "NO",
                            f"In {c['crate_code']}, pouches were not counted (pouch detection off)",
                        ])
                    else:
                        is_lc = int(c.get("low_confidence", 0) or 0) == 1
                        lc_note = " [low confidence]" if is_lc else ""
                        if st == "EMPTY":
                            summary_txt = f"In {c['crate_code']}, crate was empty (0 pouches){lc_note}"
                            status_cell = "Empty"
                        else:
                            summary_txt = f"In {c['crate_code']}, there were {c['pouch_count']} pouches ({st.lower()}){lc_note}"
                            status_cell = st
                        writer.writerow([
                            c["crate_code"],
                            (c["timestamp"] or "").replace("T", " "),
                            c["crate_type"],
                            c["pouch_count"],
                            c["expected_pouches"],
                            status_cell,
                            c["pouch_green"],
                            c["pouch_orange"],
                            c["pouch_purple"],
                            c["confidence"],
                            "YES" if is_lc else "NO",
                            summary_txt,
                        ])

        return buf.getvalue()

    PDF_MAX_DETAIL_ROWS = 500

    def export_shift_pdf(
        self,
        shift_id: Optional[int] = None,
        goose_logo_path: str = "static/img/goose_brand_logo.png",
        mexai_logo_path: str = "static/img/mexai_logo.png",
        client_logo_path: str = "static/img/milma_client_logo.png",
        expected_pouches: Optional[int] = None,
        max_detail_rows: int = PDF_MAX_DETAIL_ROWS,
        start_ts: Optional[str] = None,
        end_ts: Optional[str] = None,
    ) -> bytes:
        """
        Generate an executive industrial PDF report classified per crate
        (CRATE-0001, CRATE-0002, ...) with Goose Industrial Solutions & MEXai logos.
        """
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            Image as RLImage,
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )

        is_range_mode = (start_ts is not None or end_ts is not None)
        with self._lock, self._db() as conn:
            if is_range_mode:
                crates, shift_codes = self._query_crates_in_range(
                    conn, start_ts=start_ts, end_ts=end_ts, shift_id=shift_id
                )
                shift = None
            else:
                shift_codes = []
                target_id = shift_id if shift_id is not None else self.active_shift_id
                shift = conn.execute("SELECT * FROM shifts WHERE id = ?", (target_id,)).fetchone()
                crates = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM crate_audits WHERE shift_id = ? ORDER BY crate_seq ASC",
                        (target_id,),
                    ).fetchall()
                ] if shift else []

        if is_range_mode:
            shift_label = (
                f"DATE/TIME RANGE ({len(shift_codes)} shift{'s' if len(shift_codes) != 1 else ''})"
                if shift_codes
                else "DATE/TIME RANGE"
            )
            shift_dict = {
                "shift_code": shift_label,
                "started_at": start_ts or "BEGINNING",
                "ended_at": end_ts or "NOW",
                "total_pouches": sum(int(c.get("pouch_count", 0) or 0) for c in crates),
                "total_crates": len(crates),
            }
        else:
            shift_dict = dict(shift) if shift else {
                "shift_code": "N/A",
                "started_at": "--",
                "ended_at": "--",
                "total_pouches": 0,
                "total_crates": 0,
            }
        cs = self._compute_crate_summary(crates)

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=A4,
            leftMargin=14 * mm,
            rightMargin=14 * mm,
            topMargin=14 * mm,
            bottomMargin=16 * mm,
            title=f"Vision Crate Audit Report - {shift_dict['shift_code']}",
            author="Goose Industrial Solutions Pvt Ltd",
        )

        # Brand Colors (Goose Azure/Aqua + MEXai Magenta/Cyan + Industrial Obsidian)
        C_OBSIDIAN = colors.HexColor("#0B1220")
        C_SURFACE = colors.HexColor("#101A2E")
        C_GOOSE_AZURE = colors.HexColor("#18A8FF")
        C_GOOSE_AQUA = colors.HexColor("#2CE6C8")
        C_MEXAI_MAG = colors.HexColor("#D91CFF")
        C_MEXAI_CYAN = colors.HexColor("#00E5FF")
        C_TEXT_DARK = colors.HexColor("#0F172A")
        C_TEXT_MUTED = colors.HexColor("#475569")
        C_BORDER = colors.HexColor("#CBD5E1")
        C_ROW_ALT = colors.HexColor("#F8FAFC")
        C_PASS = colors.HexColor("#15803D")
        C_PASS_BG = colors.HexColor("#DCFCE7")
        C_WARN = colors.HexColor("#B45309")
        C_WARN_BG = colors.HexColor("#FEF3C7")
        C_FAIL = colors.HexColor("#B91C1C")
        C_FAIL_BG = colors.HexColor("#FEE2E2")

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "BrandTitle",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=18,
            textColor=colors.white,
        )
        sub_style = ParagraphStyle(
            "BrandSub",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#CBD5E1"),
        )
        powered_style = ParagraphStyle(
            "PoweredRight",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=10,
            alignment=2,  # right
            textColor=C_MEXAI_CYAN,
        )
        sec_style = ParagraphStyle(
            "SectionHdr",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=14,
            textColor=C_OBSIDIAN,
            spaceBefore=6,
            spaceAfter=4,
        )
        cell_style = ParagraphStyle(
            "CellText",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10,
            textColor=C_TEXT_DARK,
        )

        story = []
        usable_w = A4[0] - 28 * mm

        # 1. Branded Obsidian Header Banner with Goose Logo (left) & MEXai Logo (right)
        def _fit_logo(path: str, max_h: float, max_w: float):
            if not os.path.exists(path):
                return ""
            from PIL import Image as PILImage
            with PILImage.open(path) as im:
                iw, ih = im.size
            scale = min(max_w / iw, max_h / ih)
            return RLImage(path, width=iw * scale, height=ih * scale)

        goose_img = _fit_logo(goose_logo_path, max_h=12 * mm, max_w=18 * mm)
        mexai_img = _fit_logo(mexai_logo_path, max_h=10 * mm, max_w=20 * mm)

        title_block = [
            Paragraph("VISION  |  CRATE PRODUCTION AUDIT REPORT", title_style),
            Paragraph("Developed by Goose Industrial Solutions Pvt Ltd  •  Milma Kottayam Dairy", sub_style),
        ]
        right_block = [Paragraph("POWERED BY", powered_style)]
        if mexai_img:
            right_block.append(Spacer(1, 2))
            right_block.append(mexai_img)

        header_tbl = Table(
            [[goose_img, title_block, right_block]],
            colWidths=[20 * mm, usable_w - 50 * mm, 30 * mm],
        )
        header_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), C_OBSIDIAN),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (0, 0), "CENTER"),
            ("ALIGN", (2, 0), (2, 0), "RIGHT"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ("LINEBELOW", (0, 0), (0, 0), 2.5, C_MEXAI_MAG),
            ("LINEBELOW", (1, 0), (1, 0), 2.5, C_GOOSE_AZURE),
            ("LINEBELOW", (2, 0), (2, 0), 2.5, C_GOOSE_AQUA),
        ]))
        story.append(header_tbl)
        story.append(Spacer(1, 5 * mm))

        # 2. Client & Shift Metadata Strip (with Milma Client Logo)
        client_img = _fit_logo(client_logo_path, max_h=11 * mm, max_w=20 * mm)
        gen_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        meta_tbl = Table(
            [
                [
                    client_img,
                    Paragraph(f"<b>Milma Kottayam Dairy</b><br/><b>Shift Code:</b> {shift_dict['shift_code']}", cell_style),
                    Paragraph(
                        f"<b>Started:</b> {(shift_dict['started_at'] or '--').replace('T', ' ')}<br/>"
                        f"<b>Ended:</b> {(shift_dict['ended_at'] or 'ACTIVE').replace('T', ' ')}  |  <b>Generated:</b> {gen_time}",
                        cell_style,
                    ),
                ],
            ],
            colWidths=[24 * mm, (usable_w - 24 * mm) * 0.44, (usable_w - 24 * mm) * 0.56],
        )
        meta_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), C_ROW_ALT),
            ("BOX", (0, 0), (-1, -1), 0.75, C_BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, C_BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (0, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(meta_tbl)
        story.append(Spacer(1, 4 * mm))

        # 3. KPI Summary Strip
        exp_target = int(
            expected_pouches
            if expected_pouches is not None
            else (crates[-1]["expected_pouches"] if crates else EXPECTED_POUCHES_DEFAULT)
        )
        avg_disp = f"{cs['avg_pouches_per_crate']:.1f}" if cs["avg_pouches_per_crate"] is not None else "N/A"
        kpi_hdr = [
            "TOTAL CRATES",
            f"FILLED ({exp_target})",
            f"UNDER (<{exp_target})",
            f"OVER (>{exp_target})",
            "EMPTY",
            "NOT COUNTED",
            "AVG / CRATE",
            "TOTAL POUCHES",
        ]
        kpi_vals = [
            str(cs["total_crates"]),
            str(cs["filled"]),
            str(cs["underfilled"]),
            str(cs["overfilled"]),
            str(cs["empty"]),
            str(cs["not_counted"]),
            avg_disp,
            str(cs["crate_pouches_sum"] if cs["total_crates"] > 0 else shift_dict.get("total_pouches", 0)),
        ]
        kpi_tbl = Table([kpi_hdr, kpi_vals], colWidths=[usable_w / 8.0] * 8)
        kpi_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), C_SURFACE),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 6.5),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 1), (-1, 1), 12),
            ("TEXTCOLOR", (0, 1), (0, 1), C_OBSIDIAN),
            ("TEXTCOLOR", (1, 1), (1, 1), C_PASS),
            ("TEXTCOLOR", (2, 1), (2, 1), C_WARN),
            ("TEXTCOLOR", (3, 1), (3, 1), C_FAIL),
            ("TEXTCOLOR", (4, 1), (4, 1), C_TEXT_MUTED),
            ("TEXTCOLOR", (5, 1), (5, 1), C_TEXT_MUTED),
            ("TEXTCOLOR", (6, 1), (6, 1), C_OBSIDIAN),
            ("TEXTCOLOR", (7, 1), (7, 1), C_GOOSE_AZURE),
            ("BOX", (0, 0), (-1, -1), 0.75, C_BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, C_BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(kpi_tbl)
        story.append(Spacer(1, 5 * mm))

        # 4. Crate-by-Crate Audit Classification Table (bounded for instant rendering on large shifts)
        story.append(Paragraph("CRATE-BY-CRATE AUDIT CLASSIFICATION", sec_style))
        cap = max(1, int(max_detail_rows))
        if len(crates) > cap:
            display_crates = crates[-cap:]
            trunc_note_style = ParagraphStyle(
                "TruncNote",
                parent=styles["Normal"],
                fontSize=7.5,
                leading=10,
                textColor=C_TEXT_MUTED,
                spaceAfter=4,
            )
            story.append(
                Paragraph(
                    f"Showing latest {cap:,} of {len(crates):,} crates "
                    f"(KPI totals above cover the full shift; use Export CSV for the complete log).",
                    trunc_note_style,
                )
            )
        else:
            display_crates = crates

        table_data = [[
            "Crate ID",
            "Timestamp",
            "Pouches",
            "Fill Status",
            "Green",
            "Orange",
            "Purple",
            "Audit Remark",
        ]]

        row_styles = [
            ("BACKGROUND", (0, 0), (-1, 0), C_OBSIDIAN),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 1), (-1, -1), 8),
            ("ALIGN", (0, 0), (0, -1), "LEFT"),
            ("ALIGN", (2, 0), (6, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BOX", (0, 0), (-1, -1), 0.75, C_BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.35, C_BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]

        remark_style = ParagraphStyle(
            "AuditRemarkCell",
            parent=styles["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=9.5,
            textColor=C_TEXT_DARK,
        )

        if not display_crates:
            empty_msg = (
                "No crates crossed the tripwire within the selected date/time range."
                if is_range_mode
                else "No crates have crossed the tripwire in this shift yet."
            )
            table_data.append(["--", "--", f"0/{exp_target}", "PENDING", "0", "0", "0", Paragraph(empty_msg, remark_style)])
        else:
            for idx, c in enumerate(display_crates, start=1):
                st = self._effective_fill_status(c)
                is_lc = int(c.get("low_confidence", 0) or 0) == 1
                ts_short = (c["timestamp"] or "").replace("T", " ")
                if st == "NOT_COUNTED":
                    table_data.append([
                        c["crate_code"],
                        ts_short,
                        "Not counted",
                        "Not counted",
                        "-",
                        "-",
                        "-",
                        Paragraph("Pouches not counted (detection off)", remark_style),
                    ])
                elif st == "EMPTY":
                    lc_suffix = " [LOW CONF]" if is_lc else ""
                    table_data.append([
                        c["crate_code"],
                        ts_short,
                        f"0 / {c['expected_pouches']}",
                        "Empty*" if is_lc else "Empty",
                        "0",
                        "0",
                        "0",
                        Paragraph(f"Empty crate (0 pouches){lc_suffix}", remark_style),
                    ])
                else:
                    lc_suffix = " [LOW CONF]" if is_lc else ""
                    remark = f"{c['pouch_count']}/{c['expected_pouches']} pouches ({st.lower()}){lc_suffix}"
                    table_data.append([
                        c["crate_code"],
                        ts_short,
                        f"{c['pouch_count']} / {c['expected_pouches']}",
                        f"{st}*" if is_lc else st,
                        str(c["pouch_green"]),
                        str(c["pouch_orange"]),
                        str(c["pouch_purple"]),
                        Paragraph(remark, remark_style),
                    ])
                if idx % 2 == 0:
                    row_styles.append(("BACKGROUND", (0, idx), (-1, idx), C_ROW_ALT))
                if st == "FILLED":
                    row_styles.append(("BACKGROUND", (3, idx), (3, idx), C_PASS_BG))
                    row_styles.append(("TEXTCOLOR", (3, idx), (3, idx), C_PASS))
                    row_styles.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))
                elif st == "UNDERFILLED":
                    row_styles.append(("BACKGROUND", (3, idx), (3, idx), C_WARN_BG))
                    row_styles.append(("TEXTCOLOR", (3, idx), (3, idx), C_WARN))
                    row_styles.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))
                elif st == "OVERFILLED":
                    row_styles.append(("BACKGROUND", (3, idx), (3, idx), C_FAIL_BG))
                    row_styles.append(("TEXTCOLOR", (3, idx), (3, idx), C_FAIL))
                    row_styles.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))
                else:
                    row_styles.append(("TEXTCOLOR", (3, idx), (3, idx), C_TEXT_MUTED))
                    row_styles.append(("FONTNAME", (3, idx), (3, idx), "Helvetica-Bold"))

        col_w = [21 * mm, 29 * mm, 19 * mm, 24 * mm, 11 * mm, 13 * mm, 12 * mm, usable_w - 129 * mm]
        crate_tbl = Table(table_data, colWidths=col_w, repeatRows=1)
        crate_tbl.setStyle(TableStyle(row_styles))
        story.append(crate_tbl)
        story.append(Spacer(1, 8 * mm))

        # 5. Supervisor Sign-Off Footer Block
        sign_tbl = Table(
            [[
                Paragraph("<b>QA Supervisor Sign-Off:</b> ________________________", cell_style),
                Paragraph("<b>Shift In-Charge:</b> ________________________", cell_style),
            ]],
            colWidths=[usable_w * 0.5, usable_w * 0.5],
        )
        sign_tbl.setStyle(TableStyle([
            ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("LINEABOVE", (0, 0), (-1, -1), 0.6, C_BORDER),
        ]))
        story.append(sign_tbl)

        def _draw_page_footer(canvas, doc_obj):
            canvas.saveState()
            canvas.setFont("Helvetica", 7.5)
            canvas.setFillColor(C_TEXT_MUTED)
            canvas.drawString(
                14 * mm,
                9 * mm,
                "Developed by Goose Industrial Solutions Pvt Ltd  |  Milma Kottayam Dairy",
            )
            canvas.drawRightString(A4[0] - 14 * mm, 9 * mm, f"Page {doc_obj.page}")
            canvas.restoreState()

        doc.build(story, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
        return buf.getvalue()


class CrateAuditRetryQueue:
    """
    Bounded, power-cut-safe persistent retry queue for failed `record_crate_audit()` writes.

    - Persists pending crate audit payloads to a JSON file using atomic write + fsync +
      os.replace + directory fsync so queued audits survive power cuts and service restarts.
    - Drained FIFO every 5 seconds by the background retry worker; persists after every
      committed item so a crash mid-drain never double-writes an already committed crate.
    """

    def __init__(
        self,
        queue_path: str = "data/pending_crate_audits.json",
        max_size: int = 500,
    ) -> None:
        self.queue_path = queue_path
        self.max_size = max(1, int(max_size))
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._next_qid: int = 1
        self._items: List[Dict[str, Any]] = []
        self._dropped_count: int = 0
        self._last_error: str = ""
        self._last_error_at: Optional[str] = None
        self._load()

    def _fsync_dir(self, dir_path: str) -> None:
        try:
            dfd = os.open(dir_path or ".", os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass

    def _persist_locked(self) -> None:
        parent = os.path.dirname(os.path.abspath(self.queue_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{self.queue_path}.tmp.{os.getpid()}"
        payload = json.dumps(self._items, indent=2)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.queue_path)
        self._fsync_dir(parent)

    def _load(self) -> None:
        if not os.path.exists(self.queue_path):
            return
        try:
            with open(self.queue_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                loaded = [dict(it) for it in data if isinstance(it, dict)][: self.max_size]
                for it in loaded:
                    it["_qid"] = self._next_qid
                    self._next_qid += 1
                self._items = loaded
                if self._items:
                    self._last_error = "Pending crate audits recovered from disk — retrying DB write"
                    self._last_error_at = datetime.now().isoformat(timespec="seconds")
                    logger.warning(
                        f"Recovered {len(self._items)} pending crate audit(s) from {self.queue_path}"
                    )
        except Exception as e:
            logger.error(f"Failed to load pending crate audit queue {self.queue_path}: {e}")

    def enqueue(self, event: Dict[str, Any], error_msg: str = "") -> Dict[str, Any]:
        """Enqueue a failed crate audit payload and fsync the queue to disk."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        record = {
            "crate_type": str(event.get("crate_type", "crate")),
            "pouch_count": int(event.get("pouch_count", 0)),
            "pouch_green": int(event.get("pouch_green", 0)),
            "pouch_orange": int(event.get("pouch_orange", 0)),
            "pouch_purple": int(event.get("pouch_purple", 0)),
            "track_id": event.get("track_id"),
            "confidence": float(event.get("confidence", 0.0)),
            "expected_pouches": int(event.get("expected_pouches", EXPECTED_POUCHES_DEFAULT)),
            "low_confidence": bool(event.get("low_confidence", False)),
            "pouches_counted": event.get("pouches_counted", True),
            "queued_at": now_iso,
            "attempts": int(event.get("attempts", 1)),
        }
        with self._lock:
            record["_qid"] = self._next_qid
            self._next_qid += 1
            if len(self._items) >= self.max_size:
                self._items.pop(0)
                self._dropped_count += 1
                logger.error(
                    f"CrateAuditRetryQueue full ({self.max_size}); dropped oldest pending audit "
                    f"(total dropped: {self._dropped_count})."
                )
            self._items.append(record)
            self._last_error = str(error_msg or "SQLite write failed")
            self._last_error_at = now_iso
            try:
                self._persist_locked()
            except Exception as persist_err:
                logger.error(f"Failed to persist retry queue {self.queue_path}: {persist_err}")
                self._last_error = f"{self._last_error} (queue fsync failed: {persist_err})"
            return self._status_locked()

    def flush(self, shift_logger: ShiftLogger) -> Dict[str, Any]:
        """
        Attempt to write all queued crate audits to SQLite in FIFO order.
        Serialized via _flush_lock so concurrent callers (background retry worker +
        /api/shift/new + clear()) can never double-write or pop the wrong item.
        """
        flushed = 0
        last_saved: Optional[Dict[str, Any]] = None
        with self._flush_lock:
            while True:
                with self._lock:
                    if not self._items:
                        self._last_error = ""
                        self._last_error_at = None
                        return {
                            "ok": True,
                            "flushed": flushed,
                            "remaining": 0,
                            "last_saved_audit": last_saved,
                            "error": "",
                        }
                    head = dict(self._items[0])
                    head_qid = head.get("_qid")

                try:
                    saved = shift_logger.record_crate_audit(
                        crate_type=head["crate_type"],
                        pouch_count=head["pouch_count"],
                        pouch_green=head["pouch_green"],
                        pouch_orange=head["pouch_orange"],
                        pouch_purple=head["pouch_purple"],
                        track_id=head.get("track_id"),
                        confidence=head.get("confidence", 0.0),
                        expected_pouches=head.get("expected_pouches", EXPECTED_POUCHES_DEFAULT),
                        low_confidence=bool(head.get("low_confidence", False)),
                        pouches_counted=head.get("pouches_counted", True),
                    )
                    last_saved = saved
                    flushed += 1
                    with self._lock:
                        if self._items and self._items[0].get("_qid") == head_qid:
                            self._items.pop(0)
                        if not self._items:
                            self._last_error = ""
                            self._last_error_at = None
                        try:
                            self._persist_locked()
                        except Exception as persist_err:
                            logger.error(f"Failed to update retry queue after flush: {persist_err}")
                except Exception as err:
                    err_str = str(err)
                    now_iso = datetime.now().isoformat(timespec="seconds")
                    with self._lock:
                        if self._items and self._items[0].get("_qid") == head_qid:
                            self._items[0]["attempts"] = int(self._items[0].get("attempts", 0)) + 1
                        self._last_error = err_str
                        self._last_error_at = now_iso
                        try:
                            self._persist_locked()
                        except Exception:
                            pass
                        rem = len(self._items)
                    logger.warning(f"DB retry flush deferred ({rem} pending): {err_str}")
                    return {
                        "ok": False,
                        "flushed": flushed,
                        "remaining": rem,
                        "last_saved_audit": last_saved,
                        "error": err_str,
                    }

    def clear(self) -> None:
        with self._flush_lock, self._lock:
            self._items.clear()
            self._last_error = ""
            self._last_error_at = None
            try:
                self._persist_locked()
            except Exception as e:
                logger.warning(f"Could not persist cleared retry queue: {e}")

    def _status_locked(self) -> Dict[str, Any]:
        pending_count = len(self._items)
        pending_pouches = sum(int(it.get("pouch_count", 0)) for it in self._items)
        return {
            "db_write_error": pending_count > 0 or bool(self._last_error),
            "pending_count": pending_count,
            "pending_pouches": pending_pouches,
            "dropped_count": self._dropped_count,
            "last_error": self._last_error,
            "last_error_at": self._last_error_at,
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return self._status_locked()
