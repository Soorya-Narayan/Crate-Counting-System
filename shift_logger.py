#!/usr/bin/env python3
"""
Power-Cut Safe SQLite Shift Logger & CSV Report Generator
=========================================================
Client: Milma Kottayam Dairy | Goose Industrial Solutions

Persists shift counts and individual pouch/crate crossing events using SQLite
in WAL (Write-Ahead Logging) mode so sudden factory power outages never wipe
shift totals.
"""

import csv
import io
import os
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional


class ShiftLogger:
    def __init__(self, db_path: str = "data/milma_shifts.db"):
        self.db_path = db_path
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()
        self.active_shift_id = self._ensure_active_shift()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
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

                CREATE INDEX IF NOT EXISTS idx_events_shift_id
                    ON crossing_events(shift_id);
                """
            )

    @staticmethod
    def _generate_shift_code() -> str:
        now = datetime.now()
        hour = now.hour
        if 6 <= hour < 14:
            slot = "MORNING"
        elif 14 <= hour < 22:
            slot = "EVENING"
        else:
            slot = "NIGHT"
        return f"MILMA-{now.strftime('%Y%m%d')}-{slot}-{now.strftime('%H%M')}"

    def _ensure_active_shift(self) -> int:
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shifts WHERE id = ?", (self.active_shift_id,)
            ).fetchone()
            return dict(row) if row else {}

    def record_crossing(
        self,
        event_type: str,
        class_name: str,
        track_id: Optional[int] = None,
        confidence: float = 0.0,
        audit_status: str = "",
    ) -> None:
        """Atomically record a pouch or crate crossing and increment shift counters."""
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

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO crossing_events
                    (shift_id, timestamp, event_type, class_name, track_id, confidence, audit_status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.active_shift_id,
                    now_iso,
                    event_type,
                    class_name,
                    track_id,
                    round(float(confidence) * 100.0, 1) if confidence <= 1.0 else round(float(confidence), 1),
                    audit_status,
                ),
            )
            if col_updates:
                sql = f"UPDATE shifts SET {', '.join(col_updates)} WHERE id = ?"
                conn.execute(sql, (self.active_shift_id,))

    def start_new_shift(self, notes: str = "") -> Dict[str, Any]:
        """Close the current shift into history and open a clean new shift."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE shifts SET ended_at = ?, notes = CASE WHEN ? != '' THEN ? ELSE notes END WHERE id = ? AND ended_at IS NULL",
                (now_iso, notes, notes, self.active_shift_id),
            )
            cur = conn.execute(
                "INSERT INTO shifts (shift_code, started_at) VALUES (?, ?)",
                (self._generate_shift_code(), now_iso),
            )
            self.active_shift_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM shifts WHERE id = ?", (self.active_shift_id,)
            ).fetchone()
            return dict(row)

    def get_recent_shifts(self, limit: int = 12) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM shifts ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def export_shift_csv(self, shift_id: Optional[int] = None, scope: str = "single") -> str:
        """
        Generate an Excel-ready CSV report for either:
        - scope='single' (default): Shift summary header + every timestamped crossing event
        - scope='all': Summary table of all recorded shifts
        """
        buf = io.StringIO()
        writer = csv.writer(buf)

        with self._lock, self._connect() as conn:
            if scope == "all":
                writer.writerow(["Milma Kottayam Dairy - Goose Vision AI All-Shifts Production Report"])
                writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
                writer.writerow([])
                writer.writerow([
                    "Shift ID",
                    "Shift Code",
                    "Started At",
                    "Ended At",
                    "Total Crates",
                    "Total Pouches",
                    "Green Pouches",
                    "Orange Pouches",
                    "Purple Pouches",
                    "Empty Trays",
                    "Underfilled Alerts",
                    "Overfilled Alerts",
                    "Notes",
                ])
                rows = conn.execute("SELECT * FROM shifts ORDER BY id DESC").fetchall()
                for r in rows:
                    writer.writerow([
                        r["id"],
                        r["shift_code"],
                        r["started_at"],
                        r["ended_at"] or "ACTIVE",
                        r["total_crates"],
                        r["total_pouches"],
                        r["pouch_green"],
                        r["pouch_orange"],
                        r["pouch_purple"],
                        r["empty_trays"],
                        r["underfilled_alerts"],
                        r["overfilled_alerts"],
                        r["notes"] or "",
                    ])
                return buf.getvalue()

            target_id = shift_id if shift_id is not None else self.active_shift_id
            shift = conn.execute("SELECT * FROM shifts WHERE id = ?", (target_id,)).fetchone()
            if not shift:
                writer.writerow(["No shift found for ID", target_id])
                return buf.getvalue()

            writer.writerow(["Milma Kottayam Dairy - Goose Vision AI Shift Production Report"])
            writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
            writer.writerow(["Shift Code", shift["shift_code"]])
            writer.writerow(["Started At", shift["started_at"]])
            writer.writerow(["Ended At", shift["ended_at"] or "ACTIVE"])
            writer.writerow([])
            writer.writerow(["Metric", "Count"])
            writer.writerow(["Total Crates Counted", shift["total_crates"]])
            writer.writerow(["Total Pouches Counted", shift["total_pouches"]])
            writer.writerow(["Green Pouches", shift["pouch_green"]])
            writer.writerow(["Orange Pouches", shift["pouch_orange"]])
            writer.writerow(["Purple Pouches", shift["pouch_purple"]])
            writer.writerow(["Empty Trays", shift["empty_trays"]])
            writer.writerow(["Underfilled Alerts", shift["underfilled_alerts"]])
            writer.writerow(["Overfilled Alerts", shift["overfilled_alerts"]])
            writer.writerow([])
            writer.writerow(["Event ID", "Timestamp", "Event Type", "Class", "Track ID", "Confidence (%)", "Audit Status"])

            events = conn.execute(
                "SELECT * FROM crossing_events WHERE shift_id = ? ORDER BY id ASC",
                (target_id,),
            ).fetchall()
            for ev in events:
                writer.writerow([
                    ev["id"],
                    ev["timestamp"],
                    ev["event_type"],
                    ev["class_name"],
                    ev["track_id"] if ev["track_id"] is not None else "",
                    ev["confidence"],
                    ev["audit_status"] or "",
                ])

        return buf.getvalue()
