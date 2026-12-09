#!/usr/bin/env python3
"""
Supervisor PIN Access Control for Vision Industrial HMI.

Design:
  - Single 4-8 digit supervisor PIN stored as a salted PBKDF2-HMAC-SHA256 hash
    in data/auth.json (never ships a default PIN; gitignored; mode 0600).
  - Persistent random Flask SECRET_KEY stored in data/secret.key (gitignored; mode 0600).
  - Live mtime-based reload of auth.json so `python app.py --set-pin` takes effect
    immediately without restarting the systemd service.
  - Sliding inactivity session timeout (default 15 minutes).
  - Per-IP brute-force rate limiting (5 failures -> 60 s lockout) with audit logging.
  - CSRF header enforcement (`X-Requested-With: VisionHMI`) on all protected writes.
"""

from __future__ import annotations

import functools
import getpass
import grp
import hashlib
import hmac
import json
import logging
import os
import pwd
import re
import secrets
import stat
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from flask import Flask, jsonify, request, session

logger = logging.getLogger("MilmaVision.Auth")

CSRF_HEADER_NAME = "X-Requested-With"
CSRF_HEADER_VALUE = "VisionHMI"
PIN_NOT_CONFIGURED_MSG = "Supervisor PIN not configured — run python app.py --set-pin"
PIN_REGEX = re.compile(r"^\d{6,8}$")
DEFAULT_LOCKOUT_SCHEDULE_S: Tuple[int, ...] = (60, 300, 1800)
PBKDF2_ITERATIONS = 200_000
DEFAULT_SYSTEMD_UNIT = "/etc/systemd/system/milma-vision.service"


def _fsync_directory(dir_path: str) -> None:
    try:
        dir_fd = os.open(dir_path or ".", os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _atomic_write_secure(
    path: str,
    content: bytes,
    owner_uid: Optional[int] = None,
    owner_gid: Optional[int] = None,
) -> None:
    """Atomically writes sensitive data with 0600 permissions, fsync, and optional chown."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
        if owner_uid is not None and owner_gid is not None and os.geteuid() == 0:
            try:
                st = os.stat(parent)
                if st.st_uid == 0:
                    os.chown(parent, owner_uid, owner_gid)
            except OSError:
                pass

    tmp_path = f"{path}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)
        if owner_uid is not None and owner_gid is not None and os.geteuid() == 0:
            os.chown(tmp_path, owner_uid, owner_gid)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
        if owner_uid is not None and owner_gid is not None and os.geteuid() == 0:
            os.chown(path, owner_uid, owner_gid)
        _fsync_directory(parent)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise


def detect_service_owner(
    service_unit_path: str = DEFAULT_SYSTEMD_UNIT,
) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """
    When running as root (e.g. via sudo), determines the systemd service's User
    (falling back to SUDO_USER) so auth files remain readable by the service.
    """
    if os.geteuid() != 0:
        return None, None, None

    target_user: Optional[str] = None
    if service_unit_path and os.path.exists(service_unit_path):
        try:
            with open(service_unit_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped.startswith("User="):
                        candidate = stripped.split("=", 1)[1].strip()
                        if candidate:
                            target_user = candidate
                            break
        except OSError as e:
            logger.warning(f"Could not read systemd unit {service_unit_path}: {e}")

    if not target_user:
        sudo_user = os.environ.get("SUDO_USER", "").strip()
        if sudo_user and sudo_user != "root":
            target_user = sudo_user

    if not target_user:
        return None, None, None

    try:
        pw = pwd.getpwnam(target_user)
        return pw.pw_uid, pw.pw_gid, target_user
    except KeyError:
        logger.warning(f"Service user '{target_user}' not found on this system.")
        return None, None, None


def describe_file_ownership(path: str) -> str:
    """Returns a human-readable owner:group and octal mode string for a file."""
    st = os.stat(path)
    try:
        user = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        user = str(st.st_uid)
    try:
        group = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        group = str(st.st_gid)
    mode = stat.S_IMODE(st.st_mode)
    return f"{path}  owner={user}:{group}  mode={mode:04o}"


def hash_pin(pin: str, salt: Optional[bytes] = None, iterations: int = PBKDF2_ITERATIONS) -> Dict[str, Any]:
    """Derives a salted PBKDF2-HMAC-SHA256 hash record for a validated 6-8 digit PIN."""
    if not PIN_REGEX.match(pin):
        raise ValueError("Supervisor PIN must be 6 to 8 numeric digits.")
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt_bytes, iterations)
    return {
        "algorithm": "pbkdf2_hmac_sha256",
        "iterations": int(iterations),
        "salt_hex": salt_bytes.hex(),
        "hash_hex": dk.hex(),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def verify_pin_hash(pin: str, record: Dict[str, Any]) -> bool:
    """Constant-time verification of a PIN against a stored hash record."""
    if not isinstance(pin, str) or not isinstance(record, dict):
        return False
    try:
        salt = bytes.fromhex(str(record["salt_hex"]))
        expected = bytes.fromhex(str(record["hash_hex"]))
        iterations = int(record.get("iterations", PBKDF2_ITERATIONS))
    except (KeyError, ValueError, TypeError):
        return False
    computed = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(computed, expected)


def load_or_create_secret_key(
    secret_path: str = "data/secret.key",
    owner_uid: Optional[int] = None,
    owner_gid: Optional[int] = None,
) -> str:
    """Loads the persisted Flask SECRET_KEY or generates and durably stores a new 256-bit key."""
    if os.path.exists(secret_path):
        try:
            with open(secret_path, "r", encoding="utf-8") as f:
                key = f.read().strip()
            if len(key) >= 32:
                if owner_uid is not None and owner_gid is not None and os.geteuid() == 0:
                    os.chown(secret_path, owner_uid, owner_gid)
                    os.chmod(secret_path, 0o600)
                return key
        except OSError as e:
            logger.warning(f"Could not read {secret_path}: {e}")

    key = secrets.token_hex(32)
    _atomic_write_secure(
        secret_path,
        (key + "\n").encode("utf-8"),
        owner_uid=owner_uid,
        owner_gid=owner_gid,
    )
    return key


class SupervisorAuthManager:
    """
    Thread-safe supervisor PIN authenticator with:
      - Live mtime-based reload of auth.json (no service restart required)
      - Per-IP failure tracking and 60 s lockout after 5 consecutive failures
      - 15-minute sliding inactivity timeout
    """

    def __init__(
        self,
        auth_path: str = "data/auth.json",
        secret_path: str = "data/secret.key",
        session_timeout_s: int = 900,
        max_failures: int = 5,
        lockout_s: int = 60,
        lockout_schedule_s: Tuple[int, ...] = DEFAULT_LOCKOUT_SCHEDULE_S,
        time_fn: Optional[Callable[[], float]] = None,
    ):
        self.auth_path = auth_path
        self.secret_path = secret_path
        self.session_timeout_s = int(session_timeout_s)
        self.max_failures = int(max_failures)
        self.lockout_s = int(lockout_s)
        self.lockout_schedule_s: Tuple[int, ...] = (
            tuple(int(s) for s in lockout_schedule_s) if lockout_schedule_s else (self.lockout_s,)
        )
        # Use wall clock for persistent session timestamps and monotonic clock for in-memory
        # lockouts (immune to NTP steps on Pi 5), while allowing unit tests to inject a single clock.
        self._time: Callable[[], float] = time_fn if time_fn is not None else time.time
        self._mono: Callable[[], float] = time_fn if time_fn is not None else time.monotonic

        self._lock = threading.Lock()
        self._auth_mtime_ns: Optional[int] = None
        self._auth_record: Optional[Dict[str, Any]] = None
        # ip -> {"failures": int, "lockout_count": int, "locked_until": float}
        self._rate_limits: Dict[str, Dict[str, Any]] = {}

        self.secret_key = load_or_create_secret_key(self.secret_path)
        self._reload_if_changed_locked()

    def _reload_if_changed_locked(self) -> Optional[Dict[str, Any]]:
        """Re-reads auth.json automatically whenever its mtime changes or it appears/disappears."""
        try:
            st = os.stat(self.auth_path)
            mtime_ns = st.st_mtime_ns
        except FileNotFoundError:
            self._auth_mtime_ns = None
            self._auth_record = None
            return None
        except OSError as e:
            logger.warning(f"Failed to stat {self.auth_path}: {e}")
            return self._auth_record

        if self._auth_mtime_ns == mtime_ns and self._auth_record is not None:
            return self._auth_record

        try:
            with open(self.auth_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if (
                isinstance(data, dict)
                and data.get("salt_hex")
                and data.get("hash_hex")
            ):
                self._auth_record = data
                self._auth_mtime_ns = mtime_ns
                logger.info(f"Loaded supervisor PIN hash from {self.auth_path} (mtime_ns={mtime_ns})")
            else:
                logger.warning(f"{self.auth_path} is malformed — treating PIN as unconfigured.")
                self._auth_record = None
                self._auth_mtime_ns = mtime_ns
        except Exception as e:
            logger.warning(f"Failed to load {self.auth_path}: {e}")
            self._auth_record = None
            self._auth_mtime_ns = None

        return self._auth_record

    def is_pin_configured(self) -> bool:
        with self._lock:
            return self._reload_if_changed_locked() is not None

    def get_auth_version(self) -> str:
        with self._lock:
            rec = self._reload_if_changed_locked()
            if not rec:
                return ""
            return str(rec.get("hash_hex", ""))[:16]

    def set_pin(
        self,
        pin: str,
        owner_uid: Optional[int] = None,
        owner_gid: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Writes a new salted PBKDF2 hash to auth.json with 0600 permissions."""
        record = hash_pin(pin)
        payload = (json.dumps(record, indent=2) + "\n").encode("utf-8")
        _atomic_write_secure(
            self.auth_path,
            payload,
            owner_uid=owner_uid,
            owner_gid=owner_gid,
        )
        # Ensure secret.key also exists and carries matching owner/0600 permissions
        self.secret_key = load_or_create_secret_key(
            self.secret_path,
            owner_uid=owner_uid,
            owner_gid=owner_gid,
        )
        with self._lock:
            self._auth_mtime_ns = None
            self._reload_if_changed_locked()
        return record

    def get_lockout_remaining(self, client_ip: str) -> int:
        now = self._mono()
        with self._lock:
            entry = self._rate_limits.get(client_ip)
            if not entry:
                return 0
            locked_until = entry.get("locked_until", 0.0)
            if locked_until <= 0.0:
                return 0
            rem = locked_until - now
            if rem <= 0:
                # Clear expired lockout AND reset failure streak so polling /api/status
                # does not leave failures >= max_failures and cause a 1-typo escalation.
                entry["locked_until"] = 0.0
                entry["failures"] = 0
                return 0
            return int(rem + 0.999)

    def verify_and_record_attempt(self, pin: str, client_ip: str) -> Tuple[str, int]:
        """
        Validates a supervisor unlock attempt with brute-force lockout protection.
        Returns (status, lockout_remaining_s) where status is one of:
          - 'NOT_CONFIGURED'
          - 'LOCKED_OUT'
          - 'OK'
          - 'INVALID'
        """
        now = self._mono()
        with self._lock:
            record = self._reload_if_changed_locked()
            if record is None:
                return "NOT_CONFIGURED", 0

            entry = self._rate_limits.setdefault(
                client_ip, {"failures": 0, "lockout_count": 0, "locked_until": 0.0}
            )
            if entry["locked_until"] > now:
                rem = int((entry["locked_until"] - now) + 0.999)
                logger.warning(
                    f"Blocked supervisor unlock attempt from {client_ip}: locked out for {rem}s more."
                )
                return "LOCKED_OUT", rem

            # Lockout expired -> reset failure streak cleanly while preserving lockout_count for escalation
            if entry["locked_until"] > 0.0 and entry["locked_until"] <= now:
                entry["locked_until"] = 0.0
                entry["failures"] = 0

            if verify_pin_hash(str(pin or ""), record):
                entry["failures"] = 0
                entry["lockout_count"] = 0
                entry["locked_until"] = 0.0
                logger.info(f"Supervisor session unlocked from {client_ip}.")
                return "OK", 0

            entry["failures"] += 1
            if entry["failures"] >= self.max_failures:
                tier_idx = min(int(entry.get("lockout_count", 0)), len(self.lockout_schedule_s) - 1)
                duration_s = self.lockout_schedule_s[tier_idx]
                entry["lockout_count"] = int(entry.get("lockout_count", 0)) + 1
                entry["locked_until"] = now + duration_s
                logger.warning(
                    f"Supervisor PIN failed {entry['failures']} times from {client_ip} — "
                    f"escalated lockout #{entry['lockout_count']} for {duration_s}s."
                )
                return "LOCKED_OUT", duration_s

            remaining_tries = self.max_failures - entry["failures"]
            logger.warning(
                f"Failed supervisor PIN attempt from {client_ip} "
                f"({entry['failures']}/{self.max_failures}, {remaining_tries} remaining)."
            )
            return "INVALID", 0

    def is_session_unlocked(self, flask_session: Any, touch: bool = False) -> Tuple[bool, int]:
        """
        Checks whether the current signed Flask session is unlocked and within
        the 15-minute sliding inactivity window. Optionally refreshes last_activity.
        """
        if not self.is_pin_configured():
            return False, 0

        if not flask_session.get("supervisor_unlocked"):
            return False, 0

        # Invalidate old sessions automatically if the PIN hash changed on disk
        if flask_session.get("auth_version") != self.get_auth_version():
            flask_session.pop("supervisor_unlocked", None)
            flask_session.pop("last_activity", None)
            flask_session.pop("auth_version", None)
            return False, 0

        now = self._time()
        last_activity = float(flask_session.get("last_activity", 0.0))
        elapsed = now - last_activity
        if elapsed < 0 or elapsed > self.session_timeout_s:
            flask_session.pop("supervisor_unlocked", None)
            flask_session.pop("last_activity", None)
            flask_session.pop("auth_version", None)
            return False, 0

        if touch:
            flask_session["last_activity"] = now
            return True, self.session_timeout_s

        return True, max(0, int(self.session_timeout_s - elapsed))

    def mark_session_unlocked(self, flask_session: Any) -> None:
        flask_session["supervisor_unlocked"] = True
        flask_session["last_activity"] = self._time()
        flask_session["auth_version"] = self.get_auth_version()

    def clear_session(self, flask_session: Any) -> None:
        flask_session.pop("supervisor_unlocked", None)
        flask_session.pop("last_activity", None)
        flask_session.pop("auth_version", None)

    def get_public_status(self, flask_session: Any, client_ip: str = "") -> Dict[str, Any]:
        configured = self.is_pin_configured()
        unlocked, expires_in = self.is_session_unlocked(flask_session, touch=False)
        lockout_rem = self.get_lockout_remaining(client_ip) if client_ip else 0
        return {
            "pin_configured": configured,
            "unlocked": unlocked,
            "expires_in_s": expires_in if unlocked else 0,
            "session_timeout_s": self.session_timeout_s,
            "locked_out": lockout_rem > 0,
            "lockout_remaining_s": lockout_rem,
            "message": "" if configured else PIN_NOT_CONFIGURED_MSG,
        }

    def require_supervisor(self, fn: Callable) -> Callable:
        """Decorator protecting state-changing POST/DELETE endpoints."""
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not self.is_pin_configured():
                return jsonify({
                    "ok": False,
                    "code": "PIN_NOT_CONFIGURED",
                    "error": PIN_NOT_CONFIGURED_MSG,
                }), 403

            if request.headers.get(CSRF_HEADER_NAME) != CSRF_HEADER_VALUE:
                return jsonify({
                    "ok": False,
                    "code": "CSRF_FAILED",
                    "error": f"Missing or invalid {CSRF_HEADER_NAME} header.",
                }), 403

            unlocked, _ = self.is_session_unlocked(session, touch=True)
            if not unlocked:
                return jsonify({
                    "ok": False,
                    "code": "LOCKED",
                    "error": "Supervisor unlock required.",
                }), 401

            return fn(*args, **kwargs)

        return wrapper


def register_auth_routes(flask_app: Flask, auth_mgr: SupervisorAuthManager) -> None:
    """Registers /api/auth/status, /api/auth/unlock, and /api/auth/lock on a Flask app."""

    @flask_app.route("/api/auth/status", methods=["GET"])
    def api_auth_status():
        client_ip = request.remote_addr or "unknown"
        return jsonify(auth_mgr.get_public_status(session, client_ip=client_ip))

    @flask_app.route("/api/auth/unlock", methods=["POST"])
    def api_auth_unlock():
        if not auth_mgr.is_pin_configured():
            return jsonify({
                "ok": False,
                "code": "PIN_NOT_CONFIGURED",
                "error": PIN_NOT_CONFIGURED_MSG,
            }), 403

        if request.headers.get(CSRF_HEADER_NAME) != CSRF_HEADER_VALUE:
            return jsonify({
                "ok": False,
                "code": "CSRF_FAILED",
                "error": f"Missing or invalid {CSRF_HEADER_NAME} header.",
            }), 403

        data = request.get_json(silent=True) or {}
        pin = str(data.get("pin", "")).strip()
        client_ip = request.remote_addr or "unknown"

        status, lockout_rem = auth_mgr.verify_and_record_attempt(pin, client_ip)
        if status == "NOT_CONFIGURED":
            return jsonify({
                "ok": False,
                "code": "PIN_NOT_CONFIGURED",
                "error": PIN_NOT_CONFIGURED_MSG,
            }), 403
        if status == "LOCKED_OUT":
            return jsonify({
                "ok": False,
                "code": "LOCKED_OUT",
                "error": f"Too many failed attempts. Try again in {lockout_rem}s.",
                "lockout_remaining_s": lockout_rem,
            }), 429
        if status != "OK":
            return jsonify({
                "ok": False,
                "code": "INVALID_PIN",
                "error": "Incorrect supervisor PIN.",
            }), 401

        auth_mgr.mark_session_unlocked(session)
        return jsonify({
            "ok": True,
            "auth": auth_mgr.get_public_status(session, client_ip=client_ip),
        })

    @flask_app.route("/api/auth/lock", methods=["POST"])
    def api_auth_lock():
        if request.headers.get(CSRF_HEADER_NAME) != CSRF_HEADER_VALUE:
            return jsonify({
                "ok": False,
                "code": "CSRF_FAILED",
                "error": f"Missing or invalid {CSRF_HEADER_NAME} header.",
            }), 403

        auth_mgr.clear_session(session)
        client_ip = request.remote_addr or "unknown"
        return jsonify({
            "ok": True,
            "auth": auth_mgr.get_public_status(session, client_ip=client_ip),
        })


def run_set_pin_cli(
    auth_path: str = "data/auth.json",
    secret_path: str = "data/secret.key",
    service_unit_path: str = DEFAULT_SYSTEMD_UNIT,
) -> int:
    """
    Interactive CLI for `python app.py --set-pin`.
    Writes auth.json and secret.key with chmod 600 and chowns to the systemd
    service user when invoked via sudo, printing the resulting ownership and mode.
    """
    print("=== Vision HMI Supervisor PIN Setup ===")
    print("Enter a 6 to 8 digit numeric PIN (no default PIN is ever shipped).")

    try:
        pin1 = getpass.getpass("New supervisor PIN (6-8 digits): ").strip()
        if not PIN_REGEX.match(pin1):
            print("ERROR: PIN must be 6 to 8 numeric digits (0-9).", file=sys.stderr)
            return 1
        pin2 = getpass.getpass("Confirm supervisor PIN: ").strip()
        if pin1 != pin2:
            print("ERROR: PINs do not match. Nothing was changed.", file=sys.stderr)
            return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 1

    owner_uid, owner_gid, owner_name = detect_service_owner(service_unit_path)
    load_or_create_secret_key(secret_path, owner_uid=owner_uid, owner_gid=owner_gid)
    mgr = SupervisorAuthManager(auth_path=auth_path, secret_path=secret_path)
    mgr.set_pin(pin1, owner_uid=owner_uid, owner_gid=owner_gid)

    print("Supervisor PIN updated successfully (active immediately — no service restart required).")
    if owner_name:
        print(f"Applied service ownership for user '{owner_name}':")
    print("  " + describe_file_ownership(auth_path))
    print("  " + describe_file_ownership(secret_path))
    return 0
