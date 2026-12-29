#!/usr/bin/env python3
"""
Goose Industrial Solutions - Vision AI Object & Color Classifier
Milma Kottayam Dairy Project
Baumer GigE Machine Vision Camera + Ultralytics YOLOv8 + Lens ISP Pipeline
"""

import os
import sys

# Handle CLI setup commands BEFORE importing/initializing Hailo, YOLO, or camera threads
if __name__ == "__main__" and "--set-pin" in sys.argv:
    from auth import run_set_pin_cli
    sys.exit(
        run_set_pin_cli(
            auth_path=os.environ.get("VISION_AUTH_PATH", "data/auth.json"),
            secret_path=os.environ.get("VISION_SECRET_KEY_PATH", "data/secret.key"),
        )
    )
if __name__ == "__main__" and "--setup-email" in sys.argv:
    from email_reporter import run_setup_email_cli
    sys.exit(
        run_setup_email_cli(
            config_path=os.environ.get("VISION_EMAIL_CONFIG_PATH", "data/email_config.json"),
        )
    )

import signal
import time
import json
import queue
import logging
import threading
from datetime import datetime
from typing import Dict, Any, List, Tuple, Optional

import cv2
import numpy as np
from flask import Flask, render_template, Response, jsonify, request, session
from ultralytics import YOLO

from auth import PIN_NOT_CONFIGURED_MSG, SupervisorAuthManager, register_auth_routes
from baumer_camera import BaumerCamera
from counting import CrateCountingEngine
from dataset_collector import DatasetFrameCollector
from email_reporter import DailyEmailReporter
from remote_access import RemoteAccessMonitor
from shift_logger import (
    CrateAuditRetryQueue,
    ShiftLogger,
    next_daily_reset_time,
    parse_daily_reset_time,
    parse_export_range,
    should_auto_rotate_shift,
)
from hailo_detector import HailoYOLODetector, is_hailo_available
from white_balance import (
    BUILTIN_PROFILES,
    ColorPipelineLUT,
    WhiteBalanceStore,
    analyze_pouch_hsv,
    apply_temp_tint_to_gains,
    compute_wb_gains_from_patches,
    estimate_shades_of_grey,
    extract_patch,
    measure_tile_drift,
    normalize_gains,
    smooth_gains_ema,
)

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("MilmaVision")

app = Flask(__name__)

# Supervisor PIN Access Control (salted PBKDF2 hash + persisted secret key + live mtime reload)
AUTH_FILE_PATH = os.environ.get("VISION_AUTH_PATH", "data/auth.json")
SECRET_KEY_PATH = os.environ.get("VISION_SECRET_KEY_PATH", "data/secret.key")
auth_manager = SupervisorAuthManager(
    auth_path=AUTH_FILE_PATH,
    secret_path=SECRET_KEY_PATH,
)
app.secret_key = auth_manager.secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
require_supervisor = auth_manager.require_supervisor
register_auth_routes(app, auth_manager)

if not auth_manager.is_pin_configured():
    logger.warning("=" * 76)
    logger.warning("SECURITY WARNING: %s", PIN_NOT_CONFIGURED_MSG)
    logger.warning("All state-changing API endpoints will return HTTP 403 until a PIN is set.")
    logger.warning("=" * 76)

# ==============================================================================
# GLOBAL CONFIGURATION & TUNING PARAMETERS
# ==============================================================================
# Power-Cut Safe SQLite Shift Logger (WAL mode) & Independent White Balance Store
SHIFT_DB_PATH = os.environ.get("SHIFT_DB_PATH", "data/milma_shifts.db")
AUDIT_RETRY_QUEUE_PATH = os.environ.get(
    "AUDIT_RETRY_QUEUE_PATH",
    os.path.join(os.path.dirname(SHIFT_DB_PATH) or "data", "pending_crate_audits.json"),
)
shift_logger = ShiftLogger(SHIFT_DB_PATH)
audit_retry_queue = CrateAuditRetryQueue(queue_path=AUDIT_RETRY_QUEUE_PATH)
_restored_shift = shift_logger.get_active_shift()

wb_store = WhiteBalanceStore(SHIFT_DB_PATH)
color_pipeline_lut = ColorPipelineLUT()
wb_lock = threading.Lock()
wb_state = wb_store.get_state()
wb_auto_gains: Tuple[float, float, float] = (1.0, 1.0, 1.0)
wb_drift_status: Dict[str, Any] = {"valid": False, "drifted": False}
wb_last_drift_check = 0.0

# Thread-safe multi-frame pre-WB patch collector for Reference Calibration
_calib_lock = threading.Lock()
_calib_job: Optional[Dict[str, Any]] = None

# YOLO Model (auto-selects fastest available runtime:
#   1. MODEL_PATH env var
#   2. milma_best.hef on Hailo-8L 13 TOPS NPU (~58 FPS)
#   3. milma_best_ncnn_model on ARM64 NEON (~6.3 FPS)
#   4. milma_best.pt PyTorch)
inference_engine = "PYTORCH"
custom_weights = None
env_model = os.environ.get("MODEL_PATH")

if env_model and os.path.exists(env_model):
    custom_weights = env_model
elif os.path.exists("milma_best.hef") and is_hailo_available():
    custom_weights = "milma_best.hef"
elif os.path.isdir("milma_best_ncnn_model"):
    custom_weights = "milma_best_ncnn_model"
elif os.path.exists("milma_best.pt"):
    custom_weights = "milma_best.pt"
else:
    custom_weights = "yolov8n.pt"

_SKIP_RUNTIME = os.environ.get("VISION_SKIP_RUNTIME", "0") == "1"

if _SKIP_RUNTIME:
    yolo_model = None
    inference_engine = "TEST_STUB"
else:
    print(f"Loading custom Milma YOLO model from: {custom_weights}...")
    if custom_weights.endswith(".hef"):
        try:
            yolo_model = HailoYOLODetector(custom_weights)
            inference_engine = "HAILO-8L NPU"
        except Exception as hailo_err:
            logger.warning(f"Hailo-8L NPU init failed ({hailo_err}); failing over cleanly to NCNN/PyTorch so dashboard stays online!")
            fallback_weights = "milma_best_ncnn_model" if os.path.isdir("milma_best_ncnn_model") else ("milma_best.pt" if os.path.exists("milma_best.pt") else "yolov8n.pt")
            yolo_model = YOLO(fallback_weights, task="detect")
            inference_engine = "NCNN ARM64 (FAILOVER)" if fallback_weights.endswith("_ncnn_model") else "PYTORCH (FAILOVER)"
    else:
        yolo_model = YOLO(custom_weights, task="detect")
        inference_engine = "NCNN ARM64" if custom_weights.endswith("_ncnn_model") else "PYTORCH"
    print(f"✓ Milma YOLO model ready [{inference_engine}] ({len(yolo_model.names)} classes: {list(yolo_model.names.values())}).")

_shutdown_event = threading.Event()
_shutdown_pipe_r, _shutdown_pipe_w = os.pipe()
_shutdown_signaled = False


def _perform_graceful_shutdown(signum: int) -> None:
    """Run in normal thread context (never directly inside a POSIX signal handler)."""
    logger.info(f"Received signal {signum} — draining DB writer queue & releasing hardware cleanly...")
    _shutdown_event.set()
    try:
        if video_thread is not None and video_thread.is_alive():
            video_thread.join(timeout=1.0)
    except Exception:
        pass
    try:
        db_writer.shutdown(timeout_s=5.0)
    except Exception as e:
        logger.warning(f"Error draining DB writer on shutdown: {e}")
    try:
        if baumer_cam is not None:
            baumer_cam.disconnect()
    except Exception:
        pass
    try:
        if hasattr(yolo_model, "close"):
            yolo_model.close()
    except Exception:
        pass
    os._exit(0)


def _shutdown_watcher_thread() -> None:
    try:
        data = os.read(_shutdown_pipe_r, 1)
        sig = data[0] if data else signal.SIGTERM
    except OSError:
        sig = signal.SIGTERM
    _perform_graceful_shutdown(sig)


def _graceful_shutdown(signum, frame):
    """Async-signal-safe POSIX signal handler: wakes watcher thread via self-pipe without locks."""
    global _shutdown_signaled
    if _shutdown_signaled:
        return
    _shutdown_signaled = True
    try:
        os.write(_shutdown_pipe_w, bytes([int(signum) & 0xFF]))
    except OSError:
        os._exit(0)


signal.signal(signal.SIGTERM, _graceful_shutdown)
signal.signal(signal.SIGINT, _graceful_shutdown)

# Detection cutoff (tuned for zero duplicate count on shingled pouches)
confidence_cutoff = 0.25

# Hardware Camera & Lens ISP Settings
baumer_cam: Optional[BaumerCamera] = None
baumer_connected = False
camera_source = os.environ.get("CAMERA_SOURCE", "simulated")  # 'simulated', 'webcam', or 'baumer'
baumer_exposure_ms = 5.0

# Persistent Camera Orientation (0, 90, 180, 270 deg) — defaults to 180° for inverted overhead mount
CAMERA_CONFIG_PATH = os.environ.get("CAMERA_CONFIG_PATH", "data/camera_config.json")


def _normalize_rotation(deg: Any) -> int:
    try:
        val = int(round(float(deg))) % 360
    except Exception:
        return 180
    return val if val in (0, 90, 180, 270) else 180


_camera_config_lock = threading.Lock()


def _read_camera_config_unlocked() -> Dict[str, Any]:
    try:
        if os.path.exists(CAMERA_CONFIG_PATH):
            with open(CAMERA_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.warning(f"Could not read {CAMERA_CONFIG_PATH}: {e}")
    return {}


def _read_camera_config() -> Dict[str, Any]:
    with _camera_config_lock:
        return _read_camera_config_unlocked()


def _write_camera_config(patch: Dict[str, Any]) -> None:
    with _camera_config_lock:
        try:
            cfg_dir = os.path.dirname(CAMERA_CONFIG_PATH) or "."
            os.makedirs(cfg_dir, exist_ok=True)
            cfg = _read_camera_config_unlocked()
            cfg.update(patch)
            tmp_path = f"{CAMERA_CONFIG_PATH}.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, CAMERA_CONFIG_PATH)
            try:
                dir_fd = os.open(cfg_dir, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except Exception as e:
            logger.warning(f"Could not persist {CAMERA_CONFIG_PATH}: {e}")


def _load_camera_rotation() -> int:
    default_rot = _normalize_rotation(os.environ.get("CAMERA_ROTATION", "180"))
    cfg = _read_camera_config()
    if "rotation" in cfg:
        return _normalize_rotation(cfg["rotation"])
    return default_rot


def _save_camera_rotation(deg: int) -> None:
    _write_camera_config({"rotation": int(deg)})


def apply_frame_orientation(frame: np.ndarray, rotation_deg: int) -> np.ndarray:
    """Fast SIMD cv2.rotate (~0.4ms on 1280x960) preserving Bayer-debayered color fidelity."""
    if frame is None or rotation_deg == 0:
        return frame
    if rotation_deg == 180:
        return cv2.rotate(frame, cv2.ROTATE_180)
    if rotation_deg == 90:
        return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    if rotation_deg == 270:
        return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return frame


camera_rotation = _load_camera_rotation()
logger.info(f"Camera orientation initialized to {camera_rotation}°")

# Live Lens ISP & Colour Correction Settings (persisted across reboots in camera_config.json)
DEFAULT_LENS_SETTINGS: Dict[str, Any] = {
    "brightness": 3,        # -50 to +50 (Kottayam plant calibrated)
    "contrast": 1.00,       # 0.50 to 2.00
    "saturation": 1.15,     # 0.00 to 2.50
    "gamma": 1.17,          # 0.40 to 2.00 (lifts crate shadows without clipping pouches)
    "auto_wb": False,       # Production uses LOCKED WB profile
    "red_gain": 1.00,       # 0.50 to 2.00
    "green_gain": 1.00,     # 0.50 to 2.00
    "blue_gain": 1.00,      # 0.50 to 2.00
    "temperature": 0,       # -50 (cool) to +50 (warm)
    "tint": 0,              # -50 (green) to +50 (magenta)
    "hue_shift": 0          # -30 to +30 degrees
}


def _load_lens_settings() -> Dict[str, Any]:
    merged = dict(DEFAULT_LENS_SETTINGS)
    cfg = _read_camera_config()
    saved = cfg.get("lens_settings")
    if isinstance(saved, dict):
        for k, default_v in DEFAULT_LENS_SETTINGS.items():
            if k in saved:
                merged[k] = bool(saved[k]) if isinstance(default_v, bool) else float(saved[k])
    return merged


def _load_exposure_ms() -> float:
    cfg = _read_camera_config()
    if "exposure_ms" in cfg:
        try:
            return max(1.0, min(100.0, float(cfg["exposure_ms"])))
        except Exception:
            pass
    return 5.0


def _load_camera_fps() -> float:
    cfg = _read_camera_config()
    if "camera_fps" in cfg:
        try:
            return max(1.0, min(60.0, float(cfg["camera_fps"])))
        except Exception:
            pass
    return 15.0


def _load_expected_pouches() -> int:
    default_exp = int(os.environ.get("EXPECTED_POUCHES_PER_CRATE", "22"))
    cfg = _read_camera_config()
    if "expected_pouches" in cfg:
        try:
            return max(1, min(50, int(cfg["expected_pouches"])))
        except Exception:
            pass
    return max(1, min(50, default_exp))


def _load_confidence_cutoff() -> float:
    cfg = _read_camera_config()
    if "confidence_cutoff" in cfg:
        try:
            return max(0.05, min(0.95, float(cfg["confidence_cutoff"])))
        except Exception:
            pass
    return 0.25


lens_settings = _load_lens_settings()
baumer_exposure_ms = _load_exposure_ms()
baumer_target_fps = _load_camera_fps()
expected_pouches_per_crate = _load_expected_pouches()
confidence_cutoff = _load_confidence_cutoff()

# Conveyor ROI & ByteTrack Tripwire State
roi_settings = {
    "enabled": True,
    "ymin": 0.04,
    "xmin": 0.04,
    "ymax": 0.96,
    "xmax": 0.96
}
tripwire_settings = {
    "enabled": True,
    "y_norm": 0.48
}
# Detection and Counting Engine Filters
detection_filters = {
    "detect_pouches": True,
    "detect_crates": True
}

counting_lock = threading.Lock()
shift_rotation_lock = threading.Lock()
_committed_state_lock = threading.Lock()
_restored_last_crate = shift_logger.get_last_crate_audit()
_last_committed_shift: Dict[str, Any] = dict(_restored_shift)
_last_committed_crate: Optional[Dict[str, Any]] = dict(_restored_last_crate) if _restored_last_crate else None


def _get_committed_snapshot() -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    with _committed_state_lock:
        return dict(_last_committed_shift), (dict(_last_committed_crate) if _last_committed_crate else None)


counting_engine = CrateCountingEngine(
    expected_pouches=expected_pouches_per_crate,
    initial_total_crates=int(_restored_shift.get("total_crates", 0)),
    initial_total_pouches=int(_restored_shift.get("total_pouches", 0)),
    initial_last_crate=_restored_last_crate,
)

tracker_state = {
    "total_counted_pouches": int(_restored_shift.get("total_pouches", 0)),
    "total_counted_crates": int(_restored_shift.get("total_crates", 0)),
    "pulse_frames": 0,
    "last_audit_status": counting_engine.last_audit_status,
    "last_audit_class": counting_engine.last_audit_class,
    "current_crate_pouches": None,
    "loose_pouches_in_view": 0,
    "current_crates_count": 0
}


def reconcile_totals_from_db() -> Dict[str, Any]:
    """
    Reconcile live counting_engine / tracker_state / telemetry totals strictly against
    SQLite's committed shift record (falling back to last committed snapshot if DB is down).
    """
    global _last_committed_shift, _last_committed_crate
    try:
        db_shift = shift_logger.get_active_shift()
        db_last = shift_logger.get_last_crate_audit()
        with _committed_state_lock:
            if db_shift:
                _last_committed_shift = dict(db_shift)
            _last_committed_crate = dict(db_last) if db_last else None
    except Exception as e:
        logger.warning(f"Could not read active shift from SQLite during reconciliation: {e}")

    shift_snap, crate_snap = _get_committed_snapshot()
    c_crates = int(shift_snap.get("total_crates", 0))
    c_pouches = int(shift_snap.get("total_pouches", 0))
    c_low_conf = int(shift_snap.get("low_confidence_crates", 0))

    with counting_lock:
        counting_engine.sync_committed_totals(
            total_crates=c_crates,
            total_pouches=c_pouches,
            last_crate=crate_snap,
        )
        if crate_snap is None:
            counting_engine.last_audit_status = "AWAITING CRATE"
            counting_engine.last_audit_class = "badge-warn"
        audit_status = counting_engine.last_audit_status
        audit_class = counting_engine.last_audit_class

    tracker_state["total_counted_crates"] = c_crates
    tracker_state["total_counted_pouches"] = c_pouches
    tracker_state["last_audit_status"] = audit_status
    tracker_state["last_audit_class"] = audit_class

    with frame_cond:
        latest_telemetry["active_shift"] = dict(shift_snap)
        latest_telemetry["total_counted_crates"] = c_crates
        latest_telemetry["total_counted_pouches"] = c_pouches
        latest_telemetry["low_confidence_crates"] = c_low_conf
        latest_telemetry["last_audit_status"] = audit_status
        latest_telemetry["last_audit_class"] = audit_class
        latest_telemetry["db_health"] = get_db_health_status()

    return dict(shift_snap)


def persist_crossed_crate_event(ev: Dict[str, Any]) -> bool:
    """
    Persist a crate crossing audit to SQLite.
    On failure, enqueue into the fsync'd retry queue and roll back on-screen totals to
    match the DB so displayed counts are always reconcilable with SQLite.
    """
    try:
        shift_logger.record_crate_audit(
            crate_type=ev["crate_type"],
            pouch_count=ev["pouch_count"],
            pouch_green=ev["pouch_green"],
            pouch_orange=ev["pouch_orange"],
            pouch_purple=ev["pouch_purple"],
            track_id=ev["track_id"],
            confidence=ev["confidence"],
            expected_pouches=ev["expected_pouches"],
            low_confidence=ev["low_confidence"],
            pouches_counted=ev.get("pouches_counted", True),
        )
        reconcile_totals_from_db()
        return True
    except Exception as e:
        logger.error(f"DB WRITE ERROR in record_crate_audit (queued for 5s retry): {e}")
        audit_retry_queue.enqueue(ev, error_msg=str(e))
        reconcile_totals_from_db()
        return False


class CrateAuditAsyncWriter:
    """
    Dedicated single-thread background DB writer fed by a queue.Queue.
    Keeps SQLite synchronous=FULL + fsync completely off the video thread while
    guaranteeing each crossed-crate event is persisted at most once and drained on
    shutdown / shift boundaries.
    """

    def __init__(self, persist_fn) -> None:
        self._persist_fn = persist_fn
        self._queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._write_lock = threading.Lock()
        self._state_cond = threading.Condition()
        self._pending_count: int = 0
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False

    def start(self) -> None:
        with self._state_cond:
            if self._thread is not None and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._worker_loop, name="CrateAuditDBWriter", daemon=True
            )
            self._thread.start()

    def enqueue(self, ev: Dict[str, Any]) -> None:
        """Non-blocking enqueue from the video thread (never blocks on disk I/O)."""
        payload = dict(ev)
        with self._state_cond:
            self._pending_count += 1
        self._queue.put_nowait(payload)

    def pending_count(self) -> int:
        with self._state_cond:
            return self._pending_count

    def _process_one(self, payload: Dict[str, Any]) -> None:
        with self._write_lock:
            try:
                self._persist_fn(payload)
            except Exception as e:
                logger.error(f"Unexpected DB writer error: {e}")

    def _worker_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                self._process_one(item)
            finally:
                self._queue.task_done()
                with self._state_cond:
                    if item is not None:
                        self._pending_count = max(0, self._pending_count - 1)
                    self._state_cond.notify_all()

    def drain(self, timeout_s: float = 5.0) -> bool:
        """
        Wait until all currently queued events have been written (bounded by timeout_s).
        If the worker thread is not running (e.g. unit-test mode), drains inline under _write_lock.
        """
        with self._state_cond:
            worker_alive = self._thread is not None and self._thread.is_alive()

        if not worker_alive:
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    return True
                try:
                    if item is not None:
                        self._process_one(item)
                finally:
                    self._queue.task_done()
                    with self._state_cond:
                        if item is not None:
                            self._pending_count = max(0, self._pending_count - 1)
                        self._state_cond.notify_all()

        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._state_cond:
            while self._pending_count > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._state_cond.wait(timeout=min(0.25, remaining))
            return True

    def shutdown(self, timeout_s: float = 5.0) -> bool:
        """Drain queued events and stop the worker thread cleanly (bounded by timeout_s)."""
        drained = self.drain(timeout_s=timeout_s)
        with self._state_cond:
            t = self._thread
            self._running = False
        if t is not None and t.is_alive():
            self._queue.put_nowait(None)
            t.join(timeout=min(2.0, max(0.2, float(timeout_s))))
        return drained


db_writer = CrateAuditAsyncWriter(persist_fn=persist_crossed_crate_event)


def get_db_health_status() -> Dict[str, Any]:
    st = audit_retry_queue.get_status()
    st["in_flight_writes"] = db_writer.pending_count()
    return st


def flush_pending_crate_audits() -> Dict[str, Any]:
    """Drain any queued crate audits into SQLite and reconcile displayed totals."""
    res = audit_retry_queue.flush(shift_logger)
    if res.get("flushed", 0) > 0:
        logger.info(
            f"Flushed {res['flushed']} queued crate audit(s) to SQLite "
            f"({res['remaining']} remaining)."
        )
        reconcile_totals_from_db()
    else:
        with frame_cond:
            latest_telemetry["db_health"] = get_db_health_status()
    return res


def audit_retry_worker() -> None:
    """Background worker retrying persisted failed DB crate audits every 5 seconds."""
    # Attempt immediate recovery of any pending audits left over from before a reboot
    if audit_retry_queue.get_status()["pending_count"] > 0:
        flush_pending_crate_audits()
    while True:
        time.sleep(5.0)
        try:
            if audit_retry_queue.get_status()["pending_count"] > 0:
                flush_pending_crate_audits()
        except Exception as e:
            logger.warning(f"audit_retry_worker loop error: {e}")


# Daily Automatic Shift Reset Schedule (default: 05:00 AM local time; set AUTO_SHIFT_RESET_TIME=off to disable)
try:
    _AUTO_SHIFT_RESET_HM = parse_daily_reset_time(os.environ.get("AUTO_SHIFT_RESET_TIME", "05:00"))
except ValueError as _e:
    logger.warning(f"{_e} — falling back to daily 05:00 AM auto-shift reset.")
    _AUTO_SHIFT_RESET_HM = (5, 0)

daily_email_reporter = DailyEmailReporter(
    shift_logger=shift_logger,
    config_path=os.environ.get("VISION_EMAIL_CONFIG_PATH", "data/email_config.json"),
    queue_path=os.environ.get("VISION_EMAIL_QUEUE_PATH", "data/pending_email_reports.json"),
    logo_paths={
        "goose": os.path.join(app.root_path, "static", "img", "goose_brand_logo.png"),
        "mexai": os.path.join(app.root_path, "static", "img", "mexai_logo.png"),
        "client": os.path.join(app.root_path, "static", "img", "milma_client_logo.png"),
    },
)

dataset_collector = DatasetFrameCollector(
    output_dir=os.environ.get("VISION_DATASET_CAPTURE_DIR", "data/dataset_capture"),
)


def get_auto_shift_reset_status(now: Optional[datetime] = None) -> Dict[str, Any]:
    if _AUTO_SHIFT_RESET_HM is None:
        return {"enabled": False, "time": None, "next_reset_at": None}
    h, m = _AUTO_SHIFT_RESET_HM
    ref_now = now or datetime.now()
    nxt = next_daily_reset_time(ref_now, hour=h, minute=m)
    return {
        "enabled": True,
        "time": f"{h:02d}:{m:02d}",
        "next_reset_at": nxt.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def _rotate_to_new_shift_locked(notes: str = "") -> Dict[str, Any]:
    """Caller MUST hold `shift_rotation_lock`."""
    global tracker_state, _last_committed_shift, _last_committed_crate
    db_writer.drain(timeout_s=5.0)
    if audit_retry_queue.get_status()["pending_count"] > 0:
        flush_pending_crate_audits()
    new_shift = shift_logger.start_new_shift(notes=notes)
    new_shift.setdefault("low_confidence_crates", 0)
    with _committed_state_lock:
        _last_committed_shift = dict(new_shift)
        _last_committed_crate = None
    with counting_lock:
        counting_engine.reset_shift(0, 0, last_crate=None)
        audit_status = counting_engine.last_audit_status
        audit_class = counting_engine.last_audit_class
    tracker_state["total_counted_pouches"] = 0
    tracker_state["total_counted_crates"] = 0
    tracker_state["current_crate_pouches"] = None
    tracker_state["loose_pouches_in_view"] = 0
    tracker_state["last_audit_status"] = audit_status
    tracker_state["last_audit_class"] = audit_class
    with frame_cond:
        latest_telemetry["active_shift"] = dict(new_shift)
        latest_telemetry["total_counted_crates"] = 0
        latest_telemetry["total_counted_pouches"] = 0
        latest_telemetry["low_confidence_crates"] = 0
        latest_telemetry["current_crate_pouches"] = None
        latest_telemetry["loose_pouches_in_view"] = 0
        latest_telemetry["last_audit_status"] = audit_status
        latest_telemetry["last_audit_class"] = audit_class
        latest_telemetry["db_health"] = get_db_health_status()
    return new_shift


def check_and_apply_daily_shift_reset(now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """
    Archive the active shift and open a fresh one if the active shift started before
    the most recent scheduled daily reset boundary (default 05:00 AM local time).
    Safe to call repeatedly; never double-rotates for the same day.
    Setting AUTO_SHIFT_RESET_TIME=off disables both daily rotation and scheduled emails.
    """
    if _AUTO_SHIFT_RESET_HM is None:
        return None
    h, m = _AUTO_SHIFT_RESET_HM
    ref_now = now or datetime.now()
    shift_snap, _ = _get_committed_snapshot()
    if not should_auto_rotate_shift(shift_snap.get("started_at"), ref_now, hour=h, minute=m):
        return None

    with shift_rotation_lock:
        # Re-check inside lock so concurrent manual / scheduled rotation can never double-rotate
        shift_snap2, _ = _get_committed_snapshot()
        if not should_auto_rotate_shift(shift_snap2.get("started_at"), ref_now, hour=h, minute=m):
            return None
        old_code = shift_snap2.get("shift_code", "unknown")
        new_shift = _rotate_to_new_shift_locked(
            notes=f"Auto-rotated at daily {h:02d}:{m:02d} schedule"
        )
        logger.info(
            f"Daily {h:02d}:{m:02d} auto-shift rollover: closed {old_code} -> started {new_shift['shift_code']}"
        )
        return new_shift


def check_and_enqueue_daily_reports(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """
    Queue any completed, unhandled operational days (up to 14 days back), independent
    of whether a shift rotation occurred (so a manual shift reset just after 05:00
    never loses the daily report). Disabled when AUTO_SHIFT_RESET_TIME=off.
    """
    if _AUTO_SHIFT_RESET_HM is None:
        return []
    h, m = _AUTO_SHIFT_RESET_HM
    return daily_email_reporter.enqueue_missing_daily_reports(
        now=now,
        reset_hour=h,
        reset_minute=m,
        expected_pouches=expected_pouches_per_crate,
    )


def run_daily_rollover_pass(now: Optional[datetime] = None) -> None:
    """
    Run one daily shift-rollover, report-queueing, and pending-email delivery pass.
    Each step runs in its own try/except so a failure in one step never blocks later
    steps; a failed shift rotation is automatically retried on the next 15s pass.
    """
    try:
        check_and_apply_daily_shift_reset(now=now)
    except Exception:
        logger.exception("Daily shift rotation step failed; will retry on next pass.")

    try:
        check_and_enqueue_daily_reports(now=now)
    except Exception:
        logger.exception("Daily report queueing step failed; will retry on next pass.")

    try:
        daily_email_reporter.process_pending(now_dt=now)
    except Exception:
        logger.exception("Daily pending email delivery step failed; will retry on next pass.")


def daily_shift_rollover_worker() -> None:
    """Background scheduler checking every 15s for the daily 05:00 AM shift rollover & email delivery."""
    # Catch missed 05:00 AM rollover & reports immediately on boot (e.g. Pi was powered off overnight)
    try:
        run_daily_rollover_pass()
    except Exception as e:
        logger.warning(f"Startup daily shift rollover check error: {e}")

    while not _shutdown_event.is_set():
        if _shutdown_event.wait(timeout=15.0):
            break
        try:
            run_daily_rollover_pass()
        except Exception as e:
            logger.warning(f"daily_shift_rollover_worker loop error: {e}")

# Stream Frame & Telemetry State
latest_jpeg_frame: Optional[bytes] = None
latest_telemetry: Dict[str, Any] = {
    "camera_source": camera_source,
    "camera_connected": False,
    "inference_engine": inference_engine,
    "active_shift": _restored_shift,
    "fps": 0.0,
    "exposure_ms": baumer_exposure_ms,
    "camera_rotation": camera_rotation,
    "lens_settings": lens_settings,
    "detected_objects": [],
    "color_distribution": {},
    "total_detections": 0,
    "roi_enabled": True,
    "detect_pouches": True,
    "detect_crates": True,
    "overlay_details": False,
    "total_counted_pouches": int(_restored_shift.get("total_pouches", 0)),
    "total_counted_crates": int(_restored_shift.get("total_crates", 0)),
    "current_crate_pouches": None,
    "loose_pouches_in_view": 0,
    "low_confidence_crates": int(_restored_shift.get("low_confidence_crates", 0)),
    "current_crates_count": 0,
    "last_audit_status": counting_engine.last_audit_status,
    "last_audit_class": counting_engine.last_audit_class
}

frame_cond = threading.Condition()
latest_frame_id = 0
# Display-only stream overlay mode: False = clean (crate outline, pouch dots, count line);
# True = detailed (individual boxes, track IDs, confidences, ROI, HUD bar). Shared across viewers.
overlay_details: bool = False

# ==============================================================================
# WHITE BALANCE & LINEAR-LIGHT LENS ISP ENGINE
# ==============================================================================
def _resolve_wb_gains_locked() -> Tuple[float, float, float]:
    """Resolve effective normalised (R, 1.0, B) WB gains for active mode (caller holds wb_lock)."""
    mode = wb_state.get("mode", "LOCKED")
    if mode == "LOCKED":
        prof = wb_state.get("active_profile")
        if prof:
            return normalize_gains(prof["r_gain"], prof.get("g_gain", 1.0), prof["b_gain"])
        return (1.0, 1.0, 1.0)
    if mode == "AUTO":
        return normalize_gains(*wb_auto_gains)
    # MANUAL mode: user RGB gains + Temperature/Tint offsets, normalised G=1.0
    return apply_temp_tint_to_gains(
        lens_settings.get("red_gain", 1.0),
        lens_settings.get("green_gain", 1.0),
        lens_settings.get("blue_gain", 1.0),
        lens_settings.get("temperature", 0.0),
        lens_settings.get("tint", 0.0),
    )


def _get_wb_badge_summary() -> Dict[str, Any]:
    with wb_lock:
        mode = wb_state.get("mode", "LOCKED")
        prof = wb_state.get("active_profile")
        gains = _resolve_wb_gains_locked()
        drift = dict(wb_drift_status)
        legacy = bool(wb_state.get("legacy_pipeline", False))
        auto_roi = wb_state.get("auto_roi")
        drift_enabled = bool(wb_state.get("drift_enabled", False))
        drift_roi = wb_state.get("drift_roi")
        drift_thresh = float(wb_state.get("drift_threshold_pct", 8.0))
        auto_g = list(wb_auto_gains)

    if mode == "LOCKED":
        if prof:
            badge_text = f"WB: LOCKED · {prof['name']}"
            badge_level = "warn" if (drift_enabled and drift.get("drifted")) else "ok"
            calibrated = True
        else:
            badge_text = "WB: NOT CALIBRATED"
            badge_level = "uncalibrated"
            calibrated = False
    elif mode == "MANUAL":
        badge_text = "WB: MANUAL"
        badge_level = "manual"
        calibrated = prof is not None
    else:
        badge_text = "WB: AUTO (ASSIST)"
        badge_level = "auto"
        calibrated = prof is not None

    return {
        "mode": mode,
        "calibrated": calibrated,
        "badge_text": badge_text,
        "badge_level": badge_level,
        "active_profile": prof,
        "effective_gains": [gains[0], gains[1], gains[2]],
        "auto_gains": [round(auto_g[0], 4), 1.0, round(auto_g[2], 4)],
        "legacy_pipeline": legacy,
        "auto_roi": auto_roi,
        "drift_enabled": drift_enabled,
        "drift_roi": drift_roi,
        "drift_threshold_pct": drift_thresh,
        "drift_status": drift,
    }


def _feed_pre_wb_frame(raw_bgr: np.ndarray, is_linear_input: bool) -> None:
    """
    Hook called on every raw pre-WB frame (after resize & orientation, before enhance_lens_frame):
      1. Feeds active multi-frame calibration job (guarantees unity-gain sampling, zero compounding).
      2. Updates AUTO mode Shades-of-Grey (p=6) + EMA (alpha=0.05) gains.
      3. Periodically checks fixed reference tile drift in LOCKED mode (warn-only, every 5s).
    """
    global wb_auto_gains, wb_drift_status, wb_last_drift_check

    # 1. Calibration collector
    with _calib_lock:
        job = _calib_job
        if job is not None and not job["event"].is_set():
            patch = extract_patch(raw_bgr, job["roi"]).copy()
            job["patches"].append(patch)
            job["is_linear_input"] = is_linear_input
            if len(job["patches"]) >= job["target_frames"]:
                job["event"].set()

    # 2. AUTO mode (assist only): Shades-of-Grey p=6 with EMA smoothing
    with wb_lock:
        mode = wb_state.get("mode", "LOCKED")
        auto_roi = wb_state.get("auto_roi")
        drift_enabled = bool(wb_state.get("drift_enabled", False))
        drift_roi = wb_state.get("drift_roi")
        drift_thresh = float(wb_state.get("drift_threshold_pct", 8.0))
        prof = wb_state.get("active_profile")
        locked_gains = _resolve_wb_gains_locked()

    if mode == "AUTO":
        est = estimate_shades_of_grey(raw_bgr, is_linear_input=is_linear_input, p=6, roi_norm=auto_roi)
        if est is not None:
            with wb_lock:
                wb_auto_gains = smooth_gains_ema(wb_auto_gains, est, alpha=0.05)

    # 3. Reference-tile drift monitoring in LOCKED mode (warn-only, never adjusts gains)
    if mode == "LOCKED" and drift_enabled and drift_roi:
        now_m = time.monotonic()
        if now_m - wb_last_drift_check >= 5.0:
            wb_last_drift_check = now_m
            ref_lin = prof.get("ref_linear_rgb") if prof else None
            drift_res = measure_tile_drift(
                raw_bgr,
                tile_roi_norm=drift_roi,
                ref_linear_rgb=ref_lin,
                r_gain=locked_gains[0],
                g_gain=locked_gains[1],
                b_gain=locked_gains[2],
                is_linear_input=is_linear_input,
                warn_threshold_pct=drift_thresh,
            )
            with wb_lock:
                wb_drift_status = drift_res


def enhance_lens_frame(frame: np.ndarray, is_linear_input: bool = True) -> np.ndarray:
    """
    Fast SIMD-vectorized linear-light ISP (~0.3ms on 1280x960 via cached 256x3 uint8 LUT):
      Order: WB gains (normalised G=1.0, linear light) -> gamma -> contrast -> brightness -> sat/hue.
    Preserves exact output tone/brightness at neutral (1,1,1); supports legacy_pipeline fallback flag.
    """
    if frame is None or frame.size == 0:
        return frame

    with wb_lock:
        r_g, g_g, b_g = _resolve_wb_gains_locked()
        legacy = bool(wb_state.get("legacy_pipeline", False))

    return color_pipeline_lut.apply(
        frame,
        r_gain=r_g,
        g_gain=g_g,
        b_gain=b_g,
        gamma=float(lens_settings.get("gamma", 1.17)),
        contrast=float(lens_settings.get("contrast", 1.00)),
        brightness=float(lens_settings.get("brightness", 3.0)),
        saturation=float(lens_settings.get("saturation", 1.15)),
        hue_shift=float(lens_settings.get("hue_shift", 0.0)),
        is_linear_input=is_linear_input,
        legacy_pipeline=legacy,
    )


# ==============================================================================
# MULTI-SPECTRAL COLOR CLASSIFIER
# ==============================================================================
COLOR_PALETTE = {
    "RED": {"bgr": (30, 30, 235), "hex": "#ef4444"},
    "ORANGE": {"bgr": (0, 135, 245), "hex": "#f97316"},
    "YELLOW": {"bgr": (0, 215, 245), "hex": "#eab308"},
    "GREEN": {"bgr": (40, 205, 50), "hex": "#22c55e"},
    "CYAN": {"bgr": (220, 190, 0), "hex": "#06b6d4"},
    "BLUE": {"bgr": (240, 110, 20), "hex": "#3b82f6"},
    "PURPLE": {"bgr": (210, 60, 175), "hex": "#a855f7"},
    "PINK": {"bgr": (190, 90, 240), "hex": "#ec4899"},
    "BROWN": {"bgr": (25, 75, 140), "hex": "#854d0e"},
    "BLACK": {"bgr": (35, 35, 35), "hex": "#1e293b"},
    "WHITE": {"bgr": (240, 240, 240), "hex": "#f8fafc"},
    "GRAY": {"bgr": (140, 140, 140), "hex": "#94a3b8"}
}


def classify_roi_color(roi_bgr: np.ndarray) -> Tuple[str, Tuple[int, int, int], str]:
    """
    Classifies the dominant physical color of an object bounding box ROI.
    Returns: (Color Name, BGR Tuple, Hex Code)
    """
    if roi_bgr is None or roi_bgr.size == 0 or roi_bgr.shape[0] < 4 or roi_bgr.shape[1] < 4:
        return "UNKNOWN", (128, 128, 128), "#64748b"

    # Analyze inner core (70%) to avoid background edge bleed
    rh, rw = roi_bgr.shape[:2]
    ch_start, ch_end = int(rh * 0.15), int(rh * 0.85)
    cw_start, cw_end = int(rw * 0.15), int(rw * 0.85)
    core = roi_bgr[ch_start:ch_end, cw_start:cw_end]
    if core.size == 0:
        core = roi_bgr

    hsv = cv2.cvtColor(core, cv2.COLOR_BGR2HSV)
    h_chan = hsv[:, :, 0]
    s_chan = hsv[:, :, 1]
    v_chan = hsv[:, :, 2]

    med_v = float(np.median(v_chan))
    med_s = float(np.median(s_chan))
    med_h = float(np.median(h_chan))

    # 1. Achromatic checks (Black / White / Gray)
    if med_v < 46 or (med_v < 60 and med_s < 45):
        c = "BLACK"
    elif med_s < 30 and med_v > 165:
        c = "WHITE"
    elif med_s < 42 and 46 <= med_v <= 165:
        c = "GRAY"
    # 2. Brown check
    elif 8 <= med_h < 25 and med_s >= 40 and 45 <= med_v < 125:
        c = "BROWN"
    # 3. Chromatic Hues
    elif med_h < 8 or med_h >= 168:
        c = "RED"
    elif 8 <= med_h < 24:
        c = "ORANGE"
    elif 24 <= med_h < 36:
        c = "YELLOW"
    elif 36 <= med_h < 85:
        c = "GREEN"
    elif 85 <= med_h < 102:
        c = "CYAN"
    elif 102 <= med_h < 135:
        c = "BLUE"
    elif 135 <= med_h < 155:
        c = "PURPLE"
    elif 155 <= med_h < 168:
        c = "PINK"
    else:
        c = "GRAY"

    meta = COLOR_PALETTE.get(c, {"bgr": (128, 128, 128), "hex": "#64748b"})
    return c, meta["bgr"], meta["hex"]


# ==============================================================================
# YOLO OBJECT DETECTION & COLOR ANNOTATION
# ==============================================================================
def process_frame_detections(frame: np.ndarray) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Runs ByteTrack multi-object tracking on the enhanced frame,
    filters candidates through Conveyor ROI Masking and user-toggled Pouch/Crate filters,
    applies IoS containment deduplication,
    and updates virtual tripwire crossing counters for both pouches and crates.
    """
    global tracker_state, roi_settings, tripwire_settings, detection_filters
    h, w = frame.shape[:2]

    # Calculate Conveyor ROI pixel bounds
    rx1 = int(roi_settings.get("xmin", 0.04) * w)
    ry1 = int(roi_settings.get("ymin", 0.04) * h)
    rx2 = int(roi_settings.get("xmax", 0.96) * w)
    ry2 = int(roi_settings.get("ymax", 0.96) * h)
    is_roi_enabled = roi_settings.get("enabled", True)

    detect_pouches = detection_filters.get("detect_pouches", True)
    detect_crates = detection_filters.get("detect_crates", True)

    # Run ByteTrack tracking with calibrated NMS IoU threshold (0.55 for tight 22-pouch crates)
    results = yolo_model.track(
        frame,
        tracker="bytetrack.yaml",
        persist=True,
        imgsz=640,
        conf=confidence_cutoff,
        iou=0.55,
        verbose=False
    )[0]

    track_ids = results.boxes.id if results.boxes is not None else None

    raw_candidates = []
    if results.boxes is not None:
        for idx, b in enumerate(results.boxes):
            x1, y1, x2, y2 = [int(v) for v in b.xyxy[0]]
            cls_id = int(b.cls[0])
            obj_name = yolo_model.names[cls_id]
            conf = float(b.conf[0])
            tid = int(track_ids[idx].item()) if (track_ids is not None and len(track_ids) > idx) else None

            is_pouch = "pouch" in obj_name
            is_crate = obj_name in ["crate", "empty_tray"]

            # Filter candidates based on active detection toggles
            if is_pouch and not detect_pouches:
                continue
            if is_crate and not detect_crates:
                continue

            # Clamp bounding box
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 <= x1 or y2 <= y1:
                continue

            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2

            # Conveyor ROI Masking: suppress perimeter clutter, hands, ambient floor
            if is_roi_enabled and not (rx1 <= cx <= rx2 and ry1 <= cy <= ry2):
                continue

            area = (x2 - x1) * (y2 - y1)
            raw_candidates.append({
                "bbox": (x1, y1, x2, y2),
                "center": (cx, cy),
                "conf": conf,
                "obj_name": obj_name,
                "track_id": tid,
                "area": area
            })

    # Sort candidates by confidence descending
    raw_candidates.sort(key=lambda it: it["conf"], reverse=True)

    # IoS (Intersection over Smaller) Containment Deduplication
    filtered_items = []
    for cand in raw_candidates:
        cx1, cy1, cx2, cy2 = cand["bbox"]
        c_area = cand["area"]
        is_pouch = "pouch" in cand["obj_name"]

        is_dup = False
        if is_pouch:
            for kept in filtered_items:
                if "pouch" not in kept["obj_name"]:
                    continue
                kx1, ky1, kx2, ky2 = kept["bbox"]
                k_area = kept["area"]
                ix1, iy1 = max(cx1, kx1), max(cy1, ky1)
                ix2, iy2 = min(cx2, kx2), min(cy2, ky2)
                if ix2 > ix1 and iy2 > iy1:
                    inter = (ix2 - ix1) * (iy2 - iy1)
                    ios = inter / min(c_area, k_area)
                    if ios > 0.68:
                        is_dup = True
                        break
        if not is_dup:
            filtered_items.append(cand)

    # Separate pouch vs crate items
    pouch_items = [it for it in filtered_items if "pouch" in it["obj_name"]]
    crate_items = [it for it in filtered_items if it["obj_name"] in ["crate", "empty_tray"]]

    # Pure Per-Crate Counting Engine (2% exclusive assignment, bounded mode history,
    # last-seen 60s pruning, low-confidence flag, approaching-crate & loose-pouch metrics)
    line_y = int(tripwire_settings.get("y_norm", 0.48) * h)
    now_time = time.monotonic()

    # Serialize crossing enqueue against /api/shift/new and /api/shift/reset_all so no
    # crate can slip between db_writer.drain() and shift rotation, and sync to SQLite's
    # committed totals BEFORE enqueueing so a fast DB commit can never be rolled back.
    with shift_rotation_lock:
        with counting_lock:
            count_res = counting_engine.process_frame(
                crate_items=crate_items,
                pouch_items=pouch_items,
                line_y=line_y,
                now_time=now_time,
                detect_crates=detect_crates,
                detect_pouches=detect_pouches,
                frame_height=h,
            )
            if count_res["crossed_events"]:
                shift_snap, crate_snap = _get_committed_snapshot()
                c_crates = int(shift_snap.get("total_crates", 0))
                c_pouches = int(shift_snap.get("total_pouches", 0))
                counting_engine.sync_committed_totals(
                    total_crates=c_crates,
                    total_pouches=c_pouches,
                    last_crate=crate_snap,
                )
                if crate_snap is None:
                    counting_engine.last_audit_status = "AWAITING CRATE"
                    counting_engine.last_audit_class = "badge-warn"
                count_res["total_counted_crates"] = counting_engine.total_counted_crates
                count_res["total_counted_pouches"] = counting_engine.total_counted_pouches
                if detect_pouches:
                    count_res["last_audit_status"] = counting_engine.last_audit_status
                    count_res["last_audit_class"] = counting_engine.last_audit_class

        for ev in count_res["crossed_events"]:
            tracker_state["pulse_frames"] = 8
            db_writer.enqueue(ev)

        if count_res["crossed_events"]:
            first_ev = count_res["crossed_events"][0]
            dataset_collector.maybe_enqueue(
                clean_frame_bgr=frame,
                items=filtered_items,
                now_mono=now_time,
                meta={
                    "pouch_count": first_ev.get("pouch_count"),
                    "fill_status": first_ev.get("fill_status"),
                    "track_id": first_ev.get("track_id"),
                },
            )

    approaching_pouches = count_res["approaching_crate_pouches"]
    loose_pouches_in_view = count_res["loose_pouches_in_view"]
    crates_in_view = count_res["crates_in_view"]
    active_tracks_count = count_res["active_tracks_count"]

    tracker_state["current_crate_pouches"] = approaching_pouches
    tracker_state["loose_pouches_in_view"] = loose_pouches_in_view
    tracker_state["current_crates_count"] = crates_in_view
    tracker_state["total_counted_crates"] = count_res["total_counted_crates"]
    tracker_state["total_counted_pouches"] = count_res["total_counted_pouches"]
    tracker_state["last_audit_status"] = count_res["last_audit_status"]
    tracker_state["last_audit_class"] = count_res["last_audit_class"]

    # ==========================================================================
    # TELEMETRY EXTRACTION (computed strictly from clean `frame` before drawing)
    # ==========================================================================
    BGR_PANEL = (24, 15, 10)          # #0A0F18 Obsidian
    BGR_GOOSE_AZURE = (255, 168, 24)  # #18A8FF
    BGR_GOOSE_AQUA = (200, 230, 44)   # #2CE6C8
    BGR_MEXAI_CYAN = (255, 229, 0)    # #00E5FF
    BGR_MEXAI_MAG = (255, 28, 217)    # #D91CFF
    BGR_PASS_MINT = (138, 229, 34)    # #22E58A
    BGR_GRID_LINE = (110, 90, 45)

    detected_items = []
    color_dist: Dict[str, int] = {}
    pouch_hsv_groups: Dict[str, List[Dict[str, Any]]] = {}

    CUSTOM_CLASSES = {
        "crate": {"bgr": BGR_GOOSE_AZURE, "hex": "#18a8ff", "color": "BLUE"},
        "empty_tray": {"bgr": BGR_MEXAI_CYAN, "hex": "#00e5ff", "color": "CYAN"},
        "pouch_green": {"bgr": (125, 225, 45), "hex": "#2ce6c8", "color": "GREEN"},
        "pouch_orange": {"bgr": (30, 145, 255), "hex": "#fb923c", "color": "ORANGE"},
        "pouch_purple": {"bgr": (245, 70, 215), "hex": "#d946ef", "color": "PURPLE"}
    }

    for item in filtered_items:
        x1, y1, x2, y2 = item["bbox"]
        obj_name = item["obj_name"]
        conf = item["conf"]
        tid = item["track_id"]

        if obj_name in CUSTOM_CLASSES:
            c_info = CUSTOM_CLASSES[obj_name]
            color_name = c_info["color"]
            bgr_color = c_info["bgr"]
            hex_color = c_info["hex"]
        else:
            crop = frame[y1:y2, x1:x2]
            color_name, bgr_color, hex_color = classify_roi_color(crop)

        hsv_info = None
        if "pouch" in obj_name:
            hsv_info = analyze_pouch_hsv(frame[y1:y2, x1:x2], obj_name)
            pouch_hsv_groups.setdefault(obj_name, []).append({
                "mean_h": hsv_info["mean_h"],
                "mean_s": hsv_info["mean_s"],
                "mean_v": hsv_info["mean_v"],
                "in_band": hsv_info["in_band"],
                "conf": round(conf * 100.0, 1),
            })

        color_dist[color_name] = color_dist.get(color_name, 0) + 1

        detected_items.append({
            "object": obj_name,
            "color": color_name,
            "color_hex": hex_color,
            "bgr": bgr_color,
            "confidence": round(conf * 100.0, 1),
            "track_id": tid,
            "bbox": [x1, y1, x2, y2],
            "hsv_check": hsv_info,
        })

    # ==========================================================================
    # DISPLAY-ONLY OVERLAY (drawn on a fresh copy AFTER detection/counting/saves)
    # ==========================================================================
    annotated = frame.copy()

    if not overlay_details:
        # Clean operator overlay: white crate outline, small pouch dots, single seen label, dashed white Count line
        BGR_CLEAN_WHITE = (247, 245, 242)   # #F2F5F7
        BGR_CLEAN_DARK = (22, 18, 13)       # #0D1216
        BGR_CLEAN_CARD = (42, 33, 24)       # #18212A
        BGR_CLEAN_BORDER = (74, 64, 51)     # #33404A

        # 1. Dashed white Count line
        if tripwire_settings.get("enabled", True):
            if tracker_state["pulse_frames"] > 0:
                tracker_state["pulse_frames"] -= 1
            dash_len, gap_len = 18, 12
            line_start_x = rx1 if is_roi_enabled else 16
            line_end_x = rx2 if is_roi_enabled else (w - 16)
            for sx in range(line_start_x, line_end_x, dash_len + gap_len):
                ex = min(line_end_x, sx + dash_len)
                cv2.line(annotated, (sx, line_y), (ex, line_y), BGR_CLEAN_WHITE, 3, cv2.LINE_AA)

            cl_font = cv2.FONT_HERSHEY_SIMPLEX
            cl_scale = 0.56 if w < 1200 else 0.64
            (cl_tw, cl_th), _ = cv2.getTextSize("Count line", cl_font, cl_scale, 2)
            cl_pad_x, cl_pad_y = 12, 8
            cl_x1 = line_start_x
            cl_y1 = min(h - cl_th - cl_pad_y * 2 - 4, line_y + 12)
            cl_x2 = min(w - 4, cl_x1 + cl_tw + cl_pad_x * 2)
            cl_y2 = cl_y1 + cl_th + cl_pad_y * 2
            cv2.rectangle(annotated, (cl_x1, cl_y1), (cl_x2, cl_y2), BGR_CLEAN_CARD, -1)
            cv2.rectangle(annotated, (cl_x1, cl_y1), (cl_x2, cl_y2), BGR_CLEAN_BORDER, 1)
            cv2.putText(
                annotated,
                "Count line",
                (cl_x1 + cl_pad_x, cl_y2 - cl_pad_y),
                cl_font,
                cl_scale,
                BGR_CLEAN_WHITE,
                2,
                cv2.LINE_AA,
            )

        # 2. One crisp white outline per crate (no IDs, confidences, or corner brackets)
        for c_item in crate_items:
            cx1, cy1, cx2, cy2 = c_item["bbox"]
            cv2.rectangle(annotated, (cx1, cy1), (cx2, cy2), BGR_CLEAN_WHITE, 3, cv2.LINE_AA)

        # 3. One small dot per detected pouch
        dot_r = 5 if w < 1200 else 6
        for p_item in pouch_items:
            pcx, pcy = p_item["center"]
            cv2.circle(annotated, (int(pcx), int(pcy)), dot_r, BGR_CLEAN_WHITE, -1, cv2.LINE_AA)
            cv2.circle(annotated, (int(pcx), int(pcy)), dot_r + 1, BGR_CLEAN_DARK, 2, cv2.LINE_AA)

        # 4. Single clean white pill label e.g. "22 of 22 seen"
        if detect_pouches and approaching_pouches is not None:
            seen_txt = f"{approaching_pouches} of {expected_pouches_per_crate} seen"
            s_font = cv2.FONT_HERSHEY_SIMPLEX
            s_scale = 0.66 if w < 1200 else 0.78
            (s_tw, s_th), _ = cv2.getTextSize(seen_txt, s_font, s_scale, 2)
            s_pad_x, s_pad_y = 16, 10
            pill_w = s_tw + s_pad_x * 2
            pill_h = s_th + s_pad_y * 2
            pill_x1 = max(12, min(w - pill_w - 12, (w - pill_w) // 2))
            pill_y1 = max(12, min(h - pill_h - 12, line_y - pill_h - 18))
            cv2.rectangle(annotated, (pill_x1, pill_y1), (pill_x1 + pill_w, pill_y1 + pill_h), BGR_CLEAN_WHITE, -1)
            cv2.rectangle(annotated, (pill_x1, pill_y1), (pill_x1 + pill_w, pill_y1 + pill_h), BGR_CLEAN_DARK, 1)
            cv2.putText(
                annotated,
                seen_txt,
                (pill_x1 + s_pad_x, pill_y1 + pill_h - s_pad_y),
                s_font,
                s_scale,
                BGR_CLEAN_DARK,
                2,
                cv2.LINE_AA,
            )
    else:
        # Detailed engineering overlay (restored via Options -> "Detection details")
        def _draw_corner_brackets(img, bx1, by1, bx2, by2, color, length=18, thick=2):
            l = max(6, min(length, (bx2 - bx1) // 3, (by2 - by1) // 3))
            cv2.line(img, (bx1, by1), (bx1 + l, by1), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx1, by1), (bx1, by1 + l), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx2, by1), (bx2 - l, by1), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx2, by1), (bx2, by1 + l), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx1, by2), (bx1 + l, by2), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx1, by2), (bx1, by2 - l), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx2, by2), (bx2 - l, by2), color, thick, cv2.LINE_AA)
            cv2.line(img, (bx2, by2), (bx2, by2 - l), color, thick, cv2.LINE_AA)

        def _draw_hud_pill(img, px, py, text, accent_bgr, font_scale=0.46, text_bgr=(240, 245, 250)):
            font = cv2.FONT_HERSHEY_SIMPLEX
            (tw, th), _ = cv2.getTextSize(text, font, font_scale, 1)
            pad_x, pad_y = 9, 5
            x1p, y1p = max(0, px), max(0, py - th - pad_y * 2)
            x2p, y2p = min(w - 1, x1p + tw + pad_x * 2 + 4), min(h - 1, y1p + th + pad_y * 2)
            cv2.rectangle(img, (x1p, y1p), (x2p, y2p), BGR_PANEL, -1)
            cv2.rectangle(img, (x1p, y1p), (x2p, y2p), BGR_GRID_LINE, 1)
            cv2.rectangle(img, (x1p, y1p), (min(w - 1, x1p + 3), y2p), accent_bgr, -1)
            cv2.putText(img, text, (x1p + pad_x + 2, y2p - pad_y), font, font_scale, text_bgr, 1, cv2.LINE_AA)

        if is_roi_enabled:
            cv2.rectangle(annotated, (rx1, ry1), (rx2, ry2), BGR_GRID_LINE, 1)
            _draw_corner_brackets(annotated, rx1, ry1, rx2, ry2, BGR_GOOSE_AQUA, length=28, thick=2)
            _draw_hud_pill(annotated, rx1 + 10, max(58, ry1 + 26), "INSPECTION ROI  ACTIVE", BGR_GOOSE_AQUA, font_scale=0.44)

        if tripwire_settings.get("enabled", True):
            is_pulsing = tracker_state["pulse_frames"] > 0
            if is_pulsing:
                tracker_state["pulse_frames"] -= 1
            tw_color = BGR_PASS_MINT if is_pulsing else BGR_MEXAI_CYAN
            tw_thick = 3 if is_pulsing else 2

            dash_len, gap_len = 18, 8
            for sx in range(rx1, rx2, dash_len + gap_len):
                ex = min(rx2, sx + dash_len)
                cv2.line(annotated, (sx, line_y), (ex, line_y), tw_color, tw_thick, cv2.LINE_AA)

            tri_l = np.array([[rx1, line_y - 6], [rx1 + 10, line_y], [rx1, line_y + 6]], dtype=np.int32)
            tri_r = np.array([[rx2, line_y - 6], [rx2 - 10, line_y], [rx2, line_y + 6]], dtype=np.int32)
            cv2.fillPoly(annotated, [tri_l, tri_r], tw_color)

            tw_label = f"TRIPWIRE   CRATES: {tracker_state['total_counted_crates']}  |  POUCHES: {tracker_state['total_counted_pouches']}"
            _draw_hud_pill(annotated, rx1 + 14, max(44, line_y - 8), tw_label, tw_color, font_scale=0.46)

        for it in detected_items:
            x1, y1, x2, y2 = it["bbox"]
            bgr_color = it["bgr"]
            obj_name = it["object"]
            conf_pct = int(round(it["confidence"]))
            tid = it["track_id"]

            cv2.rectangle(annotated, (x1, y1), (x2, y2), bgr_color, 1, cv2.LINE_AA)
            _draw_corner_brackets(annotated, x1, y1, x2, y2, bgr_color, length=16, thick=2)

            tid_tag = f" #{tid}" if tid is not None else ""
            short_name = obj_name.replace("pouch_", "").replace("_", " ").upper()
            label = f"{short_name}{tid_tag}  {conf_pct}%"
            _draw_hud_pill(annotated, x1, max(26, y1 - 3), label, bgr_color, font_scale=0.44 if w < 1200 else 0.50)

        hud_h = 34 if h < 1000 else 44
        cv2.rectangle(annotated, (0, 0), (w, hud_h), BGR_PANEL, -1)
        mid_w = w // 2
        cv2.line(annotated, (0, hud_h), (mid_w, hud_h), BGR_GOOSE_AZURE, 2)
        cv2.line(annotated, (mid_w, hud_h), (w, hud_h), BGR_MEXAI_CYAN, 2)

        hud_font = cv2.FONT_HERSHEY_SIMPLEX
        hud_scale = 0.48 if w < 1200 else 0.56
        cv2.putText(annotated, "VISION", (14, int(hud_h * 0.68)),
                    hud_font, hud_scale, BGR_GOOSE_AQUA, 2, cv2.LINE_AA)
        cv2.putText(annotated, "|  CONVEYOR INSPECTION", (86 if w < 1200 else 98, int(hud_h * 0.68)),
                    hud_font, hud_scale * 0.88, (215, 225, 238), 1, cv2.LINE_AA)

        if not detect_pouches:
            pouch_status_str = "IN CRATE: OFF"
        elif approaching_pouches is None:
            pouch_status_str = f"IN CRATE: --  |  LOOSE: {loose_pouches_in_view}"
        else:
            pouch_status_str = f"IN CRATE: {approaching_pouches}/{expected_pouches_per_crate}  |  LOOSE: {loose_pouches_in_view}"
        crate_status_str = f"CRATES: {crates_in_view}" if detect_crates else "CRATES: OFF"
        tally_str = f"{crate_status_str}   |   {pouch_status_str}"
        (tw, _), _ = cv2.getTextSize(tally_str, hud_font, hud_scale * 0.85, 1)
        cv2.putText(annotated, tally_str, (w - tw - 14, int(hud_h * 0.68)),
                    hud_font, hud_scale * 0.85, (235, 242, 250), 1, cv2.LINE_AA)

    pouch_color_check: Dict[str, Any] = {}
    for cls_key, entries in pouch_hsv_groups.items():
        avg_h = round(sum(e["mean_h"] for e in entries) / len(entries), 1)
        avg_s = round(sum(e["mean_s"] for e in entries) / len(entries), 1)
        avg_conf = round(sum(e["conf"] for e in entries) / len(entries), 1)
        out_of_band = sum(1 for e in entries if not e["in_band"])
        pouch_color_check[cls_key] = {
            "count": len(entries),
            "mean_h": avg_h,
            "mean_s": avg_s,
            "avg_conf": avg_conf,
            "all_in_band": out_of_band == 0,
            "out_of_band_count": out_of_band,
        }

    telemetry = {
        "detected_objects": [
            {
                "object": it["object"],
                "color": it["color"],
                "color_hex": it["color_hex"],
                "confidence": it["confidence"],
                "track_id": it.get("track_id"),
                "bbox": it["bbox"],
                "hsv_check": it.get("hsv_check"),
            }
            for it in detected_items
        ],
        "pouch_color_check": pouch_color_check,
        "color_distribution": color_dist,
        "total_detections": len(detected_items),
        "detect_pouches": detect_pouches,
        "detect_crates": detect_crates,
        "current_crate_pouches": approaching_pouches,
        "loose_pouches_in_view": loose_pouches_in_view,
        "total_counted_pouches": tracker_state["total_counted_pouches"],
        "current_crates_count": crates_in_view,
        "total_counted_crates": tracker_state["total_counted_crates"],
        "last_audit_status": tracker_state["last_audit_status"],
        "last_audit_class": tracker_state["last_audit_class"],
        "roi_enabled": is_roi_enabled,
        "active_tracks_count": active_tracks_count
    }

    return annotated, telemetry


def make_baumer_standby_frame(error_msg: str = "") -> np.ndarray:
    """Renders an industrial Goose/MEXai standby screen when Baumer GigE camera is offline."""
    w, h = 1280, 720
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    frame[:] = (18, 10, 6)  # #060A12 Obsidian

    # Subtle industrial engineering grid
    for gx in range(0, w, 48):
        cv2.line(frame, (gx, 0), (gx, h), (30, 20, 12), 1)
    for gy in range(0, h, 48):
        cv2.line(frame, (0, gy), (w, gy), (30, 20, 12), 1)

    # Center SCADA diagnostic panel
    cv2.rectangle(frame, (120, 90), (w - 120, h - 90), (32, 18, 11), -1)
    cv2.rectangle(frame, (120, 90), (w - 120, h - 90), (110, 90, 45), 1)
    # Top spectrum accent rail on panel (Magenta -> Azure -> Cyan)
    cv2.line(frame, (120, 90), (480, 90), (255, 28, 217), 3)
    cv2.line(frame, (480, 90), (840, 90), (255, 168, 24), 3)
    cv2.line(frame, (840, 90), (w - 120, 90), (200, 230, 44), 3)

    # Header
    cv2.putText(frame, "VISION  |  OPTICAL SENSOR STANDBY", (160, 150),
                cv2.FONT_HERSHEY_SIMPLEX, 0.78, (200, 230, 44), 2, cv2.LINE_AA)
    cv2.line(frame, (160, 172), (w - 160, 172), (70, 55, 35), 1)

    dots = "." * (int(time.monotonic() * 2) % 4 + 1)
    cv2.putText(frame, f"ACQUIRING CAMERA LINK{dots}", (160, 228),
                cv2.FONT_HERSHEY_SIMPLEX, 0.68, (240, 245, 250), 2, cv2.LINE_AA)
    cv2.putText(frame, "GigE Vision Sensor: 169.254.123.85  |  Host Interface: 169.254.1.10", (160, 266),
                cv2.FONT_HERSHEY_SIMPLEX, 0.50, (175, 165, 148), 1, cv2.LINE_AA)

    checklist = [
        ("01  SENSOR POWER", "Verify 12V-24V DC power supply on 8-pin circular connector.", (255, 168, 24)),
        ("02  ETHERNET LINK", "Confirm green/amber link LED on camera and controller RJ45 ports.", (200, 230, 44)),
        ("03  LINK STATUS", error_msg or "Waiting for GigE Vision discovery response...", (255, 229, 0)),
    ]
    y_pos = 340
    for title, desc, col in checklist:
        cv2.putText(frame, title, (160, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.52, col, 2, cv2.LINE_AA)
        cv2.putText(frame, desc, (365, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (220, 228, 238), 1, cv2.LINE_AA)
        y_pos += 52

    cv2.putText(frame, "GOOSE INDUSTRIAL SOLUTIONS PVT LTD  |  AUTO-RECONNECT ACTIVE", (160, h - 122),
                cv2.FONT_HERSHEY_SIMPLEX, 0.46, (135, 145, 160), 1, cv2.LINE_AA)
    return frame


# ==============================================================================
# BAUMER STREAM HOLD / STANDBY / RECONNECT STATE MACHINE (HARDWARE-FREE TESTABLE)
# ==============================================================================
STANDBY_AFTER_NO_FRAME_S = 2.0
RECONNECT_AFTER_NO_FRAME_S = 4.0


class BaumerStreamController:
    """
    Manages complete-frame delivery, last-good-frame hold during short gaps (< 2.0 s),
    time-based standby fallback (>= 2.0 s), and time-based stall reconnect (>= 4.0 s).
    Guarantees process_fn (YOLO + ByteTrack + counting) is ONLY called on genuinely new,
    complete frames — never on timeouts or incomplete frames.
    """

    def __init__(
        self,
        standby_after_s: float = STANDBY_AFTER_NO_FRAME_S,
        reconnect_after_s: float = RECONNECT_AFTER_NO_FRAME_S,
    ) -> None:
        self.standby_after_s = float(standby_after_s)
        self.reconnect_after_s = float(reconnect_after_s)
        self.last_good_jpeg: Optional[bytes] = None
        self.last_good_telemetry: Optional[Dict[str, Any]] = None
        self.last_good_frame_time: Optional[float] = None
        self.connected_since: Optional[float] = None
        self.standby_active: bool = False
        self.dropped_incomplete_count: int = 0
        self.timeout_count: int = 0

    def mark_connected(self, now_s: float) -> None:
        self.connected_since = float(now_s)

    def mark_disconnected(self) -> None:
        self.connected_since = None

    def seconds_since_last_good_frame(self, now_s: float) -> Optional[float]:
        if self.last_good_frame_time is None:
            return None
        return round(max(0.0, float(now_s) - self.last_good_frame_time), 2)

    def step(
        self,
        cam: Any,
        now_s: float,
        process_fn,
        standby_fn,
        encode_fn,
        timeout: float = 0.4,
        error_msg: str = "",
    ) -> Dict[str, Any]:
        """
        Execute one acquisition step against `cam` (or None when disconnected).
        Returns dict:
          kind: 'new_frame' | 'hold_last_good' | 'standby'
          jpeg: Optional[bytes]
          telemetry: Optional[dict]
          standby_active: bool
          needs_reconnect: bool
          is_incomplete: bool
        """
        raw_frame = None
        info = None
        if cam is not None:
            raw_frame, info = cam.get_frame(timeout=timeout)

        # Secondary defense: even if a custom/fake camera didn't filter incomplete frames,
        # reject any frame explicitly flagged incomplete or with missing_packets > 0.
        is_incomplete = False
        if isinstance(info, dict):
            missing = int(info.get("missing_packets", 0) or 0)
            if (info.get("complete") is False) or (missing > 0):
                is_incomplete = True
                raw_frame = None

        if raw_frame is not None:
            annotated, telemetry = process_fn(raw_frame)
            jpeg = encode_fn(annotated)
            if jpeg is not None:
                self.last_good_jpeg = jpeg
            self.last_good_telemetry = telemetry
            self.last_good_frame_time = float(now_s)
            self.standby_active = False
            return {
                "kind": "new_frame",
                "jpeg": jpeg,
                "telemetry": telemetry,
                "standby_active": False,
                "needs_reconnect": False,
                "is_incomplete": False,
            }

        # No complete frame on this call (either incomplete drop, timeout, or disconnected)
        if is_incomplete:
            self.dropped_incomplete_count += 1
        elif cam is not None:
            self.timeout_count += 1

        # Standby decision uses time since last good frame (so a long disconnect stays on
        # standby rather than flashing a stale frame).
        standby_ref_t = self.last_good_frame_time if self.last_good_frame_time is not None else self.connected_since
        standby_gap_s = max(0.0, float(now_s) - standby_ref_t) if standby_ref_t is not None else self.standby_after_s

        # Reconnect decision uses the LATER of last_good_frame_time and connected_since so a
        # freshly reconnected camera always gets a full reconnect_after_s grace period to
        # deliver its first frame without thrashing in an immediate disconnect loop.
        if self.last_good_frame_time is not None and self.connected_since is not None:
            reconnect_ref_t = max(self.last_good_frame_time, self.connected_since)
        else:
            reconnect_ref_t = self.connected_since if self.connected_since is not None else self.last_good_frame_time
        reconnect_gap_s = max(0.0, float(now_s) - reconnect_ref_t) if reconnect_ref_t is not None else 0.0
        needs_reconnect = (cam is not None) and (reconnect_ref_t is not None) and (reconnect_gap_s >= self.reconnect_after_s)

        if self.last_good_jpeg is not None and standby_gap_s < self.standby_after_s:
            self.standby_active = False
            return {
                "kind": "hold_last_good",
                "jpeg": self.last_good_jpeg,
                "telemetry": self.last_good_telemetry,
                "standby_active": False,
                "needs_reconnect": needs_reconnect,
                "is_incomplete": is_incomplete,
            }

        self.standby_active = True
        standby_frame = standby_fn(error_msg)
        standby_jpeg = encode_fn(standby_frame)
        return {
            "kind": "standby",
            "jpeg": standby_jpeg,
            "telemetry": None,
            "standby_active": True,
            "needs_reconnect": needs_reconnect,
            "is_incomplete": is_incomplete,
        }


stream_controller = BaumerStreamController()
remote_access_monitor = RemoteAccessMonitor(cache_ttl_s=30.0, timeout_s=2.0)
_processing_fps: float = 0.0


def _encode_stream_jpeg(annotated_frame: np.ndarray) -> Optional[bytes]:
    h, w = annotated_frame.shape[:2]
    if w > 1280:
        scale = 1280.0 / w
        stream_frame = cv2.resize(
            annotated_frame, (1280, int(h * scale)), interpolation=cv2.INTER_LINEAR
        )
    else:
        stream_frame = annotated_frame
    ret, jpeg = cv2.imencode('.jpg', stream_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes() if ret else None


def get_camera_stream_telemetry(now_s: Optional[float] = None) -> Dict[str, Any]:
    """Build the `/api/status` `camera_stream` telemetry block."""
    now_m = time.monotonic() if now_s is None else float(now_s)
    cam = baumer_cam
    if cam is not None and hasattr(cam, "get_stream_stats"):
        stats = dict(cam.get_stream_stats())
    else:
        stats = {
            "configured_fps": baumer_target_fps,
            "frame_rate_capped": False,
            "measured_fps": 0.0,
            "packet_delay_ticks": 0,
            "max_queue": 2,
            "frames_received": 0,
            "frames_complete": 0,
            "frames_incomplete": stream_controller.dropped_incomplete_count,
            "dropped_incomplete_frames": stream_controller.dropped_incomplete_count,
            "incomplete_per_min": 0.0,
            "frames_dropped_queue_full": 0,
            "queue_drops_per_min": 0.0,
            "resend_requested": 0,
            "resend_recovered": 0,
            "resend_failed": 0,
        }
    stats["processing_fps"] = round(float(_processing_fps), 1)
    stats["seconds_since_last_good_frame"] = stream_controller.seconds_since_last_good_frame(now_m)
    stats["standby_active"] = bool(stream_controller.standby_active)
    return stats


# ==============================================================================
# BACKGROUND VIDEO CAPTURE WORKER
# ==============================================================================
def video_capture_worker():
    """Continuously fetches frames, enhances lens colors, runs YOLO detection, and feeds stream."""
    global baumer_cam, baumer_connected, camera_source, latest_jpeg_frame, latest_telemetry, latest_frame_id, _processing_fps

    webcam_cap = None
    fps_count = 0
    fps_timer = time.monotonic()
    current_fps = 0.0
    baumer_last_error = ""
    last_baumer_attempt = 0.0
    baumer_retry_backoff_s = 2.0
    baumer_last_warn_t = 0.0
    baumer_last_warn_msg = ""

    def _process_baumer_raw(raw_frame: np.ndarray):
        rh, rw = raw_frame.shape[:2]
        if rw > 1280:
            raw_frame = cv2.resize(
                raw_frame, (1280, int(rh * (1280.0 / rw))), interpolation=cv2.INTER_LINEAR
            )
        raw_frame = apply_frame_orientation(raw_frame, camera_rotation)
        _feed_pre_wb_frame(raw_frame, is_linear_input=True)
        enhanced = enhance_lens_frame(raw_frame, is_linear_input=True)
        return process_frame_detections(enhanced)

    while not _shutdown_event.is_set():
      try:
        frame = None

        if camera_source == "baumer":
            if webcam_cap is not None:
                try:
                    webcam_cap.release()
                except Exception:
                    pass
                webcam_cap = None

            now_s = time.monotonic()
            if baumer_cam is None and (now_s - last_baumer_attempt >= baumer_retry_backoff_s):
                last_baumer_attempt = now_s
                cam = None
                try:
                    if baumer_retry_backoff_s <= 2.0:
                        logger.info(
                            f"Connecting to Baumer VCXG.2-32C at 169.254.123.85 (target {baumer_target_fps:.1f} FPS)..."
                        )
                    cam = BaumerCamera(
                        camera_ip="169.254.123.85",
                        host_ip="169.254.128.78",
                        target_fps=baumer_target_fps,
                        max_queue=2,
                    )
                    cam.connect()
                    cam.set_exposure_time(int(baumer_exposure_ms * 1000))
                    cam.start_stream()
                    baumer_cam = cam
                    baumer_connected = True
                    baumer_last_error = ""
                    baumer_retry_backoff_s = 2.0
                    baumer_last_warn_msg = ""
                    stream_controller.mark_connected(time.monotonic())
                    logger.info("✓ Baumer camera online and streaming.")
                except Exception as e:
                    if cam is not None:
                        try:
                            cam.disconnect()
                        except Exception:
                            pass
                    err_str = str(e)
                    baumer_last_error = err_str
                    # Back off retry interval (2s -> 4s -> 8s -> 10s) and throttle repeated offline
                    # warnings to once per 60s so overnight camera power-off doesn't spam the SD card.
                    baumer_retry_backoff_s = min(10.0, baumer_retry_backoff_s * 2.0)
                    if err_str != baumer_last_warn_msg or (now_s - baumer_last_warn_t >= 60.0):
                        logger.warning(f"Baumer connection (retrying every {baumer_retry_backoff_s:.0f}s): {err_str}")
                        baumer_last_warn_t = now_s
                        baumer_last_warn_msg = err_str
                    baumer_connected = False

            active_cam = baumer_cam if (baumer_cam is not None and baumer_connected) else None
            step_res = stream_controller.step(
                cam=active_cam,
                now_s=time.monotonic(),
                process_fn=_process_baumer_raw,
                standby_fn=make_baumer_standby_frame,
                encode_fn=_encode_stream_jpeg,
                timeout=0.4,
                error_msg=baumer_last_error,
            )

            if step_res["needs_reconnect"] and baumer_cam is not None:
                logger.warning(
                    "Baumer stream stalled (>=%.1fs without a complete frame) — resetting & auto-reconnecting...",
                    RECONNECT_AFTER_NO_FRAME_S,
                )
                try:
                    baumer_cam.disconnect()
                except Exception:
                    pass
                baumer_cam = None
                baumer_connected = False
                stream_controller.mark_disconnected()
                baumer_last_error = "Camera power-cycled or link interrupted — reconnecting..."

            # Update processing FPS ONLY on genuinely new complete frames (never on held/standby frames)
            now_m = time.monotonic()
            if step_res["kind"] == "new_frame":
                fps_count += 1
            if now_m - fps_timer >= 1.0:
                current_fps = round(fps_count / (now_m - fps_timer), 1)
                _processing_fps = current_fps
                fps_count = 0
                fps_timer = now_m

            jpeg_bytes = step_res["jpeg"]
            if jpeg_bytes is not None:
                active_shift_snap, _ = _get_committed_snapshot()

                if step_res["kind"] == "standby":
                    telemetry = {
                        "detected_objects": [],
                        "pouch_color_check": {},
                        "color_distribution": {},
                        "total_detections": 0,
                        "detect_pouches": detection_filters.get("detect_pouches", True),
                        "detect_crates": detection_filters.get("detect_crates", True),
                        "current_crate_pouches": None,
                        "loose_pouches_in_view": 0,
                        "total_counted_pouches": tracker_state["total_counted_pouches"],
                        "current_crates_count": 0,
                        "total_counted_crates": tracker_state["total_counted_crates"],
                        "last_audit_status": "SEARCHING FOR BAUMER CAMERA...",
                        "last_audit_class": "badge-warn",
                        "roi_enabled": roi_settings.get("enabled", True),
                        "active_tracks_count": 0,
                    }
                else:
                    telemetry = step_res["telemetry"] or {}

                with frame_cond:
                    latest_jpeg_frame = jpeg_bytes
                    latest_frame_id += 1
                    latest_telemetry.update({
                        "camera_source": camera_source,
                        "camera_connected": baumer_connected,
                        "inference_engine": inference_engine,
                        "active_shift": active_shift_snap,
                        "db_health": get_db_health_status(),
                        "camera_stream": get_camera_stream_telemetry(now_m),
                        "fps": current_fps,
                        "exposure_ms": baumer_exposure_ms,
                        "camera_rotation": camera_rotation,
                        "lens_settings": dict(lens_settings),
                        "wb": _get_wb_badge_summary(),
                        "pouch_color_check": telemetry.get("pouch_color_check", {}),
                        "detected_objects": telemetry.get("detected_objects", []),
                        "color_distribution": telemetry.get("color_distribution", {}),
                        "total_detections": telemetry.get("total_detections", 0),
                        "detect_pouches": telemetry.get("detect_pouches", detection_filters.get("detect_pouches", True)),
                        "detect_crates": telemetry.get("detect_crates", detection_filters.get("detect_crates", True)),
                        "current_crate_pouches": telemetry.get("current_crate_pouches"),
                        "loose_pouches_in_view": telemetry.get("loose_pouches_in_view", 0),
                        "low_confidence_crates": int(active_shift_snap.get("low_confidence_crates", 0)),
                        "total_counted_pouches": tracker_state["total_counted_pouches"],
                        "current_crates_count": telemetry.get("current_crates_count", 0),
                        "total_counted_crates": tracker_state["total_counted_crates"],
                        "last_audit_status": telemetry.get("last_audit_status", tracker_state["last_audit_status"]),
                        "last_audit_class": telemetry.get("last_audit_class", tracker_state["last_audit_class"]),
                        "roi_enabled": telemetry.get("roi_enabled", roi_settings.get("enabled", True)),
                        "active_tracks_count": telemetry.get("active_tracks_count", 0),
                    })
                    frame_cond.notify_all()

            if step_res["kind"] == "standby":
                time.sleep(0.08)
            elif step_res["kind"] == "hold_last_good":
                time.sleep(0.01)
            continue

        elif camera_source == "webcam":
            if baumer_cam is not None:
                try:
                    baumer_cam.stop_stream()
                    baumer_cam.disconnect()
                except Exception:
                    pass
                baumer_cam = None
                baumer_connected = False

            if webcam_cap is None or not webcam_cap.isOpened():
                try:
                    webcam_cap = cv2.VideoCapture(0)
                    webcam_cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                    webcam_cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                    time.sleep(0.2)
                except Exception as e:
                    logger.warning(f"Mac Webcam init error: {e}")
                    time.sleep(1.0)
                    continue

            ret, raw_frame = webcam_cap.read()
            if ret and raw_frame is not None:
                _feed_pre_wb_frame(raw_frame, is_linear_input=False)
                frame = enhance_lens_frame(raw_frame, is_linear_input=False)
            else:
                time.sleep(0.02)

        else:
            # Simulated Feed fallback
            if webcam_cap is not None:
                try:
                    webcam_cap.release()
                except Exception:
                    pass
                webcam_cap = None

            if baumer_cam is not None:
                try:
                    baumer_cam.stop_stream()
                    baumer_cam.disconnect()
                except Exception:
                    pass
                baumer_cam = None
                baumer_connected = False

            # Simulated Feed fallback (cycles through real plant test crates)
            if not hasattr(video_capture_worker, "test_images"):
                import glob
                t_imgs = sorted(glob.glob("master_yolo_dataset/images/test/*.jpg"))
                video_capture_worker.test_images = t_imgs
                video_capture_worker.img_idx = 0
                video_capture_worker.last_switch = 0.0

            if getattr(video_capture_worker, "test_images", None):
                now_s = time.time()
                if now_s - video_capture_worker.last_switch > 2.0:
                    video_capture_worker.img_idx = (video_capture_worker.img_idx + 1) % len(video_capture_worker.test_images)
                    video_capture_worker.last_switch = now_s
                
                img_path = video_capture_worker.test_images[video_capture_worker.img_idx]
                loaded_frame = cv2.imread(img_path)
                if loaded_frame is not None:
                    _feed_pre_wb_frame(loaded_frame, is_linear_input=False)
                    frame = enhance_lens_frame(loaded_frame, is_linear_input=False)
                else:
                    frame = np.full((720, 1280, 3), (25, 28, 34), dtype=np.uint8)
                time.sleep(0.04)
            else:
                sim_frame = np.full((720, 1280, 3), (25, 28, 34), dtype=np.uint8)
                cv2.circle(sim_frame, (320, 360), 90, (240, 60, 40), -1)   # Blue
                cv2.rectangle(sim_frame, (520, 270), (700, 450), (40, 205, 50), -1) # Green
                cv2.circle(sim_frame, (900, 360), 90, (30, 30, 235), -1)   # Red
                frame = sim_frame
                time.sleep(0.05)

        if frame is not None:
            # FPS Calculation (monotonic clock immune to NTP jumps)
            fps_count += 1
            now = time.monotonic()
            if now - fps_timer >= 1.0:
                current_fps = round(fps_count / (now - fps_timer), 1)
                _processing_fps = current_fps
                fps_count = 0
                fps_timer = now

            annotated_frame, telemetry = process_frame_detections(frame)

            # Downsample for responsive web streaming if very high res
            h, w = annotated_frame.shape[:2]
            if w > 1280:
                scale = 1280.0 / w
                stream_frame = cv2.resize(annotated_frame, (1280, int(h * scale)), interpolation=cv2.INTER_LINEAR)
            else:
                stream_frame = annotated_frame

            ret, jpeg = cv2.imencode('.jpg', stream_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ret:
                active_shift_snap, _ = _get_committed_snapshot()
                with frame_cond:
                    latest_jpeg_frame = jpeg.tobytes()
                    latest_frame_id += 1
                    latest_telemetry.update({
                        "camera_source": camera_source,
                        "camera_connected": baumer_connected,
                        "inference_engine": inference_engine,
                        "active_shift": active_shift_snap,
                        "db_health": get_db_health_status(),
                        "camera_stream": get_camera_stream_telemetry(now),
                        "fps": current_fps,
                        "exposure_ms": baumer_exposure_ms,
                        "camera_rotation": camera_rotation,
                        "lens_settings": dict(lens_settings),
                        "wb": _get_wb_badge_summary(),
                        "pouch_color_check": telemetry.get("pouch_color_check", {}),
                        "detected_objects": telemetry["detected_objects"],
                        "color_distribution": telemetry["color_distribution"],
                        "total_detections": telemetry["total_detections"],
                        "detect_pouches": telemetry["detect_pouches"],
                        "detect_crates": telemetry["detect_crates"],
                        "current_crate_pouches": telemetry["current_crate_pouches"],
                        "loose_pouches_in_view": telemetry.get("loose_pouches_in_view", 0),
                        "low_confidence_crates": int(active_shift_snap.get("low_confidence_crates", 0)),
                        "total_counted_pouches": telemetry["total_counted_pouches"],
                        "current_crates_count": telemetry["current_crates_count"],
                        "total_counted_crates": telemetry["total_counted_crates"],
                        "last_audit_status": telemetry["last_audit_status"],
                        "last_audit_class": telemetry["last_audit_class"],
                        "roi_enabled": telemetry["roi_enabled"],
                        "active_tracks_count": telemetry["active_tracks_count"]
                    })
                    frame_cond.notify_all()
        else:
            time.sleep(0.02)
      except Exception as loop_err:
        logger.exception(f"video_capture_worker recovered from error: {loop_err}")
        if baumer_cam is not None:
            try:
                baumer_cam.disconnect()
            except Exception:
                pass
            baumer_cam = None
            baumer_connected = False
        time.sleep(1.0)


# Launch shutdown watcher, DB writer, video capture & DB retry worker threads (skipped in unit-test mode)
video_thread = None
audit_retry_thread = None
shutdown_watcher_thread = None
daily_rollover_thread = None
if not _SKIP_RUNTIME:
    shutdown_watcher_thread = threading.Thread(target=_shutdown_watcher_thread, name="ShutdownWatcher", daemon=True)
    shutdown_watcher_thread.start()
    db_writer.start()
    video_thread = threading.Thread(target=video_capture_worker, daemon=True)
    video_thread.start()
    audit_retry_thread = threading.Thread(target=audit_retry_worker, daemon=True)
    audit_retry_thread.start()
    daily_rollover_thread = threading.Thread(target=daily_shift_rollover_worker, name="DailyShiftRollover", daemon=True)
    daily_rollover_thread.start()


# ==============================================================================
# FLASK WEB ROUTES
# ==============================================================================
@app.route('/')
def index():
    return render_template('index.html')


def generate_mjpeg_stream():
    """Yields continuous JPEG frames for the <img> tag in the dashboard."""
    local_frame_id = -1
    while True:
        try:
            with frame_cond:
                if latest_frame_id == local_frame_id:
                    frame_cond.wait(timeout=0.5)
                frame_bytes = latest_jpeg_frame
                local_frame_id = latest_frame_id

            if frame_bytes is not None:
                header = (
                    b'--frame\r\n'
                    b'Content-Type: image/jpeg\r\n'
                    b'Content-Length: ' + str(len(frame_bytes)).encode('ascii') + b'\r\n\r\n'
                )
                yield header + frame_bytes + b'\r\n'
        except GeneratorExit:
            break
        except Exception:
            break


@app.route('/video_feed')
def video_feed():
    res = Response(
        generate_mjpeg_stream(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    res.headers['Pragma'] = 'no-cache'
    res.headers['Expires'] = '0'
    return res


@app.route('/api/frame')
def single_frame():
    """Returns single latest JPEG frame. Universal fallback for any browser."""
    with frame_cond:
        frame_bytes = latest_jpeg_frame
    if frame_bytes is None:
        return ("No frame captured yet", 503)
    res = Response(frame_bytes, mimetype='image/jpeg')
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, max-age=0'
    res.headers['Pragma'] = 'no-cache'
    res.headers['Expires'] = '0'
    return res


@app.route('/api/status')
def get_status():
    """Returns live telemetry, lens adjustments, detected objects, and color counts."""
    with frame_cond:
        payload = dict(latest_telemetry)
    payload["auth"] = auth_manager.get_public_status(session, client_ip=request.remote_addr or "")
    payload["db_health"] = get_db_health_status()
    payload["camera_stream"] = get_camera_stream_telemetry()
    payload["remote_access"] = remote_access_monitor.get_status()
    payload["expected_pouches"] = expected_pouches_per_crate
    payload["confidence_cutoff"] = confidence_cutoff
    payload["overlay_details"] = overlay_details
    payload["auto_shift_reset"] = get_auto_shift_reset_status()
    payload["daily_email"] = daily_email_reporter.get_public_status()
    payload["dataset_capture"] = dataset_collector.get_status()
    return jsonify(payload)


@app.route('/api/set_source', methods=['POST'])
@require_supervisor
def set_source():
    """Toggle between physical Baumer camera, Mac webcam, and simulated test feed."""
    global camera_source
    data = request.json or {}
    source = data.get("source", "baumer").lower()
    if source in ["baumer", "webcam", "simulated"]:
        camera_source = source
        print(f"Switched camera source to: {camera_source}")
    return jsonify({"camera_source": camera_source})


@app.route('/api/set_exposure', methods=['POST'])
@require_supervisor
def set_exposure():
    """Adjusts exposure time of the Baumer GigE camera in milliseconds."""
    global baumer_exposure_ms
    data = request.json or {}
    exp = float(data.get("exposure_ms", 5.0))
    baumer_exposure_ms = max(1.0, min(100.0, exp))

    if baumer_cam is not None and baumer_connected:
        try:
            baumer_cam.set_exposure_time(int(baumer_exposure_ms * 1000))
        except Exception as e:
            logger.warning(f"Error setting exposure: {e}")

    _write_camera_config({"exposure_ms": baumer_exposure_ms})
    return jsonify({"exposure_ms": baumer_exposure_ms})


@app.route('/api/set_rotation', methods=['POST'])
@require_supervisor
def set_rotation():
    """Sets or steps camera orientation (0, 90, 180, 270 deg) and persists across reboots."""
    global camera_rotation
    data = request.json or {}
    if "rotation" in data:
        camera_rotation = _normalize_rotation(data["rotation"])
    else:
        step = int(data.get("step", 90))
        camera_rotation = _normalize_rotation(camera_rotation + step)

    # Clear transient previous track positions so a live flip never triggers a false crossing
    with counting_lock:
        counting_engine.clear_transient_positions()
    _save_camera_rotation(camera_rotation)
    logger.info(f"Camera orientation updated to {camera_rotation}°")
    return jsonify({"camera_rotation": camera_rotation})


@app.route('/api/set_confidence', methods=['POST'])
@require_supervisor
def set_confidence():
    """Sets and persists YOLO detection confidence cutoff."""
    global confidence_cutoff
    data = request.json or {}
    conf = float(data.get("confidence", 0.25))
    confidence_cutoff = max(0.05, min(0.95, conf))
    _write_camera_config({"confidence_cutoff": confidence_cutoff})
    return jsonify({"confidence_cutoff": confidence_cutoff})


@app.route('/api/set_expected_pouches', methods=['POST'])
@require_supervisor
def set_expected_pouches():
    """Sets and persists expected pouches per full crate (1..50)."""
    global expected_pouches_per_crate
    data = request.json or {}
    if "expected_pouches" not in data:
        return jsonify({"error": "expected_pouches is required"}), 400
    try:
        val = int(data["expected_pouches"])
    except (TypeError, ValueError):
        return jsonify({"error": "expected_pouches must be an integer"}), 400
    if val < 1 or val > 50:
        return jsonify({"error": "expected_pouches must be between 1 and 50"}), 400

    with counting_lock:
        expected_pouches_per_crate = val
        counting_engine.expected_pouches = val
    _write_camera_config({"expected_pouches": expected_pouches_per_crate})
    logger.info(f"Expected pouches per crate updated to {expected_pouches_per_crate}")
    return jsonify({"expected_pouches": expected_pouches_per_crate})


@app.route('/api/set_lens', methods=['POST'])
@require_supervisor
def set_lens():
    """Adjusts & persists real-time lens ISP and manual colour correction settings."""
    data = request.json or {}
    bounds = {
        "brightness": (-50.0, 50.0),
        "contrast": (0.5, 2.0),
        "saturation": (0.0, 2.5),
        "gamma": (0.4, 2.0),
        "red_gain": (0.5, 2.5),
        "green_gain": (0.5, 2.5),
        "blue_gain": (0.5, 2.5),
        "temperature": (-50.0, 50.0),
        "tint": (-50.0, 50.0),
        "hue_shift": (-30.0, 30.0),
    }
    for key, (lo, hi) in bounds.items():
        if key in data:
            lens_settings[key] = max(lo, min(hi, float(data[key])))
    if "auto_wb" in data:
        lens_settings["auto_wb"] = bool(data["auto_wb"])

    _write_camera_config({"lens_settings": dict(lens_settings)})
    return jsonify({"lens_settings": lens_settings, "wb": _get_wb_badge_summary()})


# ==============================================================================
# CALIBRATE-AND-LOCK WHITE BALANCE ROUTES (SQLite WAL, Isolated from Shift Logs)
# ==============================================================================
@app.route('/api/wb/state')
def api_wb_state():
    """Returns full WB mode, active calibration profile, saved SQLite profiles, and drift status."""
    return jsonify({
        "wb": _get_wb_badge_summary(),
        "profiles": wb_store.list_profiles(),
        "builtin_presets": list(BUILTIN_PROFILES.keys()),
    })


@app.route('/api/wb/mode', methods=['POST'])
@require_supervisor
def api_wb_mode():
    """Switch WB mode between LOCKED (production), MANUAL, and AUTO (assist only)."""
    global wb_state, wb_auto_gains
    data = request.json or {}
    mode = str(data.get("mode", "LOCKED")).upper()
    if mode not in ("LOCKED", "MANUAL", "AUTO"):
        return jsonify({"ok": False, "error": f"Unsupported WB mode: {mode}"}), 400

    profile_id = data.get("profile_id", ...)
    with wb_lock:
        if mode == "AUTO":
            # Seed EMA from current effective gains for smooth transition
            wb_auto_gains = _resolve_wb_gains_locked()
        wb_state = wb_store.update_state(mode=mode, active_profile_id=profile_id)

    return jsonify({"ok": True, "wb": _get_wb_badge_summary(), "profiles": wb_store.list_profiles()})


@app.route('/api/wb/calibrate', methods=['POST'])
@require_supervisor
def api_wb_calibrate():
    """
    Reference patch calibration over N raw pre-WB frames (default 15):
      - Raw 8-bit clip (>= 250) and dark (< 20) thresholds applied BEFORE linearisation.
      - Rejects if > 5% clipped (advises lowering exposure).
      - Computes linear RGB gains normalised to G=1.0, clamped [0.5, 2.5].
      - Saves named profile in SQLite WAL and locks active WB when requested.
    """
    global _calib_job, wb_state
    data = request.json or {}
    roi = data.get("roi")
    if not isinstance(roi, list) or len(roi) != 4:
        return jsonify({"ok": False, "error": "Select a calibration rectangle on the live preview first."}), 400

    n_frames = max(1, min(30, int(data.get("frames", 15))))
    profile_name = str(data.get("name", "")).strip() or f"Line 1 – Dairy LED"
    save_profile = bool(data.get("save", True))
    lock_after = bool(data.get("lock", True))

    ev = threading.Event()
    job = {"roi": [float(v) for v in roi], "target_frames": n_frames, "patches": [], "event": ev, "is_linear_input": True}
    with _calib_lock:
        _calib_job = job

    ev.wait(timeout=3.5)

    with _calib_lock:
        patches = list(job["patches"])
        is_linear = bool(job["is_linear_input"])
        _calib_job = None

    if not patches:
        return jsonify({"ok": False, "error": "No live camera frames received. Confirm the camera is streaming."}), 503

    # Pre-WB raw frames were sampled at unity hardware gains (1,1,1), so no double-compounding.
    result = compute_wb_gains_from_patches(
        patches,
        is_linear_input=is_linear,
        current_gains=(1.0, 1.0, 1.0),
    )
    if not result.get("ok"):
        return jsonify(result), 400

    saved_profile = None
    if save_profile:
        saved_profile = wb_store.save_profile(
            name=profile_name,
            r_gain=result["r_gain"],
            g_gain=result["g_gain"],
            b_gain=result["b_gain"],
            exposure_ms=baumer_exposure_ms,
            patch_roi=roi,
            before_rgb=result["before_rgb"],
            after_rgb=result["after_rgb"],
            ref_linear_rgb=result["ref_linear_rgb"],
            residual_error_8bit=result["residual_error_8bit"],
            source="calibrated",
        )
        if lock_after and saved_profile:
            with wb_lock:
                wb_state = wb_store.update_state(mode="LOCKED", active_profile_id=saved_profile["id"])

    result["profile"] = saved_profile
    result["wb"] = _get_wb_badge_summary()
    result["profiles"] = wb_store.list_profiles()
    return jsonify(result)


@app.route('/api/wb/lock_current', methods=['POST'])
@require_supervisor
def api_wb_lock_current():
    """Freezes the current AUTO (or MANUAL) WB gains into a saved LOCKED SQLite profile."""
    global wb_state
    data = request.json or {}
    profile_name = str(data.get("name", "")).strip() or f"Auto Locked - {time.strftime('%H:%M')}"

    with wb_lock:
        mode = wb_state.get("mode", "LOCKED")
        r_g, g_g, b_g = _resolve_wb_gains_locked()

    saved = wb_store.save_profile(
        name=profile_name,
        r_gain=r_g,
        g_gain=g_g,
        b_gain=b_g,
        exposure_ms=baumer_exposure_ms,
        source=f"locked_from_{mode.lower()}",
    )
    with wb_lock:
        wb_state = wb_store.update_state(mode="LOCKED", active_profile_id=saved["id"])

    return jsonify({
        "ok": True,
        "profile": saved,
        "wb": _get_wb_badge_summary(),
        "profiles": wb_store.list_profiles(),
    })


@app.route('/api/wb/auto_lock', methods=['POST'])
@require_supervisor
def api_wb_auto_lock():
    """
    One-push Auto WB Assist -> Lock:
      - Samples N raw pre-WB frames (default 15, using Belt ROI if configured or full frame),
      - Estimates illuminant with Shades-of-Grey (p=6, excluding raw 8-bit >=250 and <20),
      - Averages the estimates, saves as a named SQLite profile, and locks into LOCKED mode.
    """
    global _calib_job, wb_state, wb_auto_gains
    data = request.json or {}
    n_frames = max(1, min(30, int(data.get("frames", 15))))
    profile_name = str(data.get("name", "")).strip() or f"Auto Locked - {time.strftime('%H:%M')}"

    with wb_lock:
        auto_roi = wb_state.get("auto_roi")
    roi = list(auto_roi) if (isinstance(auto_roi, list) and len(auto_roi) == 4) else [0.0, 0.0, 1.0, 1.0]

    ev = threading.Event()
    job = {"roi": [float(v) for v in roi], "target_frames": n_frames, "patches": [], "event": ev, "is_linear_input": True}
    with _calib_lock:
        _calib_job = job

    ev.wait(timeout=3.5)

    with _calib_lock:
        frames = list(job["patches"])
        is_linear = bool(job["is_linear_input"])
        _calib_job = None

    if not frames:
        return jsonify({"ok": False, "error": "No live camera frames received. Confirm the camera is streaming."}), 503

    estimates = []
    for f in frames:
        est = estimate_shades_of_grey(f, is_linear_input=is_linear, p=6, roi_norm=None)
        if est is not None:
            estimates.append(est)

    if not estimates:
        return jsonify({"ok": False, "error": "Could not estimate Auto WB (scene too dark or clipped). Adjust Exposure and retry."}), 400

    mean_r = float(np.mean([e[0] for e in estimates]))
    mean_b = float(np.mean([e[2] for e in estimates]))
    r_g, g_g, b_g = normalize_gains(mean_r, 1.0, mean_b)

    saved = wb_store.save_profile(
        name=profile_name,
        r_gain=r_g,
        g_gain=g_g,
        b_gain=b_g,
        exposure_ms=baumer_exposure_ms,
        patch_roi=roi if auto_roi else None,
        source="auto_locked",
    )
    with wb_lock:
        wb_auto_gains = (r_g, g_g, b_g)
        wb_state = wb_store.update_state(mode="LOCKED", active_profile_id=saved["id"])

    return jsonify({
        "ok": True,
        "frames_used": len(estimates),
        "r_gain": r_g,
        "g_gain": g_g,
        "b_gain": b_g,
        "profile": saved,
        "wb": _get_wb_badge_summary(),
        "profiles": wb_store.list_profiles(),
    })


@app.route('/api/wb/select_profile', methods=['POST'])
@require_supervisor
def api_wb_select_profile():
    """Selects a saved SQLite calibration profile and locks WB to it."""
    global wb_state
    data = request.json or {}
    pid = data.get("profile_id")
    if pid in (None, "", "none"):
        with wb_lock:
            wb_state = wb_store.update_state(mode="LOCKED", active_profile_id=None)
        return jsonify({"ok": True, "wb": _get_wb_badge_summary(), "profiles": wb_store.list_profiles()})

    prof = wb_store.get_profile(int(pid))
    if not prof:
        return jsonify({"ok": False, "error": "WB profile not found."}), 404

    with wb_lock:
        wb_state = wb_store.update_state(mode="LOCKED", active_profile_id=prof["id"])

    return jsonify({"ok": True, "profile": prof, "wb": _get_wb_badge_summary(), "profiles": wb_store.list_profiles()})


@app.route('/api/wb/profiles/<int:profile_id>', methods=['DELETE'])
@require_supervisor
def api_wb_delete_profile(profile_id: int):
    """Deletes a specific saved WB profile (never called by Reset Defaults or Reset All Data)."""
    global wb_state
    deleted = wb_store.delete_profile(profile_id)
    with wb_lock:
        wb_state = wb_store.get_state()
    return jsonify({"ok": deleted, "wb": _get_wb_badge_summary(), "profiles": wb_store.list_profiles()})


@app.route('/api/wb/preset', methods=['POST'])
@require_supervisor
def api_wb_preset():
    """Applies a built-in preset re-expressed as a gain + tone profile (without deleting saved profiles)."""
    global wb_state
    data = request.json or {}
    key = str(data.get("preset", "dairy")).lower()
    preset = BUILTIN_PROFILES.get(key)
    if not preset:
        return jsonify({"ok": False, "error": f"Unknown preset: {key}"}), 400

    for k in ("brightness", "contrast", "gamma", "saturation", "hue_shift", "temperature", "tint"):
        if k in preset:
            lens_settings[k] = float(preset[k])
    lens_settings["red_gain"] = float(preset["r_gain"])
    lens_settings["green_gain"] = float(preset["g_gain"])
    lens_settings["blue_gain"] = float(preset["b_gain"])
    _write_camera_config({"lens_settings": dict(lens_settings)})

    # If preset has non-unity gains (Warm/Cool), switch to MANUAL so the preset's gains take effect;
    # Dairy LED / Neutral preserve LOCKED mode if user already has a saved calibration profile.
    if abs(preset["r_gain"] - 1.0) > 1e-3 or abs(preset["b_gain"] - 1.0) > 1e-3:
        with wb_lock:
            wb_state = wb_store.update_state(mode="MANUAL")

    return jsonify({"ok": True, "lens_settings": lens_settings, "wb": _get_wb_badge_summary()})


@app.route('/api/wb/config', methods=['POST'])
@require_supervisor
def api_wb_config():
    """Updates legacy_pipeline fallback flag, AUTO background-only ROI, and drift monitoring tile."""
    global wb_state, wb_drift_status, wb_last_drift_check
    data = request.json or {}
    kwargs: Dict[str, Any] = {}
    if "legacy_pipeline" in data:
        kwargs["legacy_pipeline"] = bool(data["legacy_pipeline"])
    if "auto_roi" in data:
        kwargs["auto_roi"] = data["auto_roi"]
    if "drift_enabled" in data:
        kwargs["drift_enabled"] = bool(data["drift_enabled"])
    if "drift_roi" in data:
        kwargs["drift_roi"] = data["drift_roi"]
    if "drift_threshold_pct" in data:
        kwargs["drift_threshold_pct"] = float(data["drift_threshold_pct"])

    with wb_lock:
        wb_state = wb_store.update_state(**kwargs)
        if not wb_state.get("drift_enabled"):
            wb_drift_status = {"valid": False, "drifted": False}
        else:
            wb_last_drift_check = 0.0  # trigger immediate re-check

    return jsonify({"ok": True, "wb": _get_wb_badge_summary()})


@app.route('/api/toggle_roi', methods=['POST'])
@require_supervisor
def toggle_roi():
    """Toggle conveyor inspection ROI on/off."""
    global roi_settings
    data = request.json or {}
    if "enabled" in data:
        roi_settings["enabled"] = bool(data["enabled"])
    else:
        roi_settings["enabled"] = not roi_settings["enabled"]
    return jsonify({"roi_enabled": roi_settings["enabled"]})


@app.route('/api/toggle_detection', methods=['POST'])
@require_supervisor
def toggle_detection():
    """Toggle pouch or crate detection & count engine on/off."""
    global detection_filters
    data = request.json or {}
    target = data.get("target", "").lower()

    if target in ["pouch", "pouches"]:
        if "enabled" in data:
            detection_filters["detect_pouches"] = bool(data["enabled"])
        else:
            detection_filters["detect_pouches"] = not detection_filters["detect_pouches"]
    elif target in ["crate", "crates"]:
        if "enabled" in data:
            detection_filters["detect_crates"] = bool(data["enabled"])
        else:
            detection_filters["detect_crates"] = not detection_filters["detect_crates"]

    return jsonify({
        "detect_pouches": detection_filters["detect_pouches"],
        "detect_crates": detection_filters["detect_crates"]
    })


@app.route('/api/set_overlay_details', methods=['POST'])
@require_supervisor
def set_overlay_details():
    """Toggle display-only video overlay between clean (default) and detailed HUD (shared across stream viewers)."""
    global overlay_details
    data = request.json or {}
    if "enabled" in data:
        overlay_details = bool(data["enabled"])
    else:
        overlay_details = not overlay_details
    with frame_cond:
        latest_telemetry["overlay_details"] = overlay_details
    return jsonify({"ok": True, "overlay_details": overlay_details})


@app.route('/api/reset_tripwire', methods=['POST'])
@app.route('/api/shift/new', methods=['POST'])
@require_supervisor
def reset_tripwire():
    """Closes active shift into SQLite history and starts a fresh shift counter."""
    data = request.json or {}
    notes = str(data.get("notes", "")).strip()
    with shift_rotation_lock:
        new_shift = _rotate_to_new_shift_locked(notes=notes)
    return jsonify({
        "total_counted_pouches": 0,
        "total_counted_crates": 0,
        "active_shift": new_shift
    })


@app.route('/api/shift/reset_all', methods=['POST'])
@require_supervisor
def reset_all_shift_data():
    """Completely clears all shift logs, crate audits, and live screen counters to start fresh."""
    global tracker_state, _last_committed_shift, _last_committed_crate
    with shift_rotation_lock:
        db_writer.drain(timeout_s=5.0)
        audit_retry_queue.clear()
        fresh_shift = shift_logger.reset_all_data()
        fresh_shift.setdefault("low_confidence_crates", 0)
        with _committed_state_lock:
            _last_committed_shift = dict(fresh_shift)
            _last_committed_crate = None
        with counting_lock:
            counting_engine.reset_shift(0, 0, last_crate=None)
            audit_status = counting_engine.last_audit_status
            audit_class = counting_engine.last_audit_class
        tracker_state["total_counted_pouches"] = 0
        tracker_state["total_counted_crates"] = 0
        tracker_state["current_crate_pouches"] = None
        tracker_state["loose_pouches_in_view"] = 0
        tracker_state["current_crates_count"] = 0
        tracker_state["last_audit_status"] = audit_status
        tracker_state["last_audit_class"] = audit_class
        with frame_cond:
            latest_telemetry["active_shift"] = dict(fresh_shift)
            latest_telemetry["total_counted_crates"] = 0
            latest_telemetry["total_counted_pouches"] = 0
            latest_telemetry["low_confidence_crates"] = 0
            latest_telemetry["current_crate_pouches"] = None
            latest_telemetry["loose_pouches_in_view"] = 0
            latest_telemetry["current_crates_count"] = 0
            latest_telemetry["last_audit_status"] = audit_status
            latest_telemetry["last_audit_class"] = audit_class
            latest_telemetry["db_health"] = get_db_health_status()
    return jsonify({
        "total_counted_pouches": 0,
        "total_counted_crates": 0,
        "active_shift": fresh_shift,
    })


@app.route('/api/shift/summary')
def get_shift_summary():
    """Returns active shift totals, per-crate audits, and recent shift history from SQLite."""
    return jsonify({
        "active_shift": shift_logger.get_active_shift(),
        "recent_shifts": shift_logger.get_recent_shifts(limit=12),
        "recent_crates": shift_logger.get_crate_audits(limit=50, newest_first=True),
        "inference_engine": inference_engine,
    })


@app.route('/api/shift/export.csv')
def export_shift_csv():
    """1-Click Crate-Classified CSV export for current shift, specific shift_id, all shifts, or date/time range."""
    scope = request.args.get("scope", "single").lower()
    shift_id_raw = request.args.get("shift_id")
    shift_id = int(shift_id_raw) if (shift_id_raw and shift_id_raw.isdigit()) else None
    try:
        start_ts, end_ts = parse_export_range(request.args.get("start"), request.args.get("end"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    csv_data = shift_logger.export_shift_csv(
        shift_id=shift_id,
        scope=scope,
        expected_pouches=expected_pouches_per_crate,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    ts = time.strftime("%Y%m%d_%H%M%S")
    if start_ts or end_ts:
        s_tag = (start_ts or "start").replace("-", "").replace(":", "").replace("T", "_")[:13]
        e_tag = (end_ts or "now").replace("-", "").replace(":", "").replace("T", "_")[:13]
        fname = f"milma_range_{s_tag}_to_{e_tag}.csv"
    else:
        fname = f"milma_all_shifts_{ts}.csv" if scope == "all" else f"milma_crate_audit_{ts}.csv"
    res = Response(csv_data, mimetype='text/csv; charset=utf-8')
    res.headers['Content-Disposition'] = f'attachment; filename="{fname}"'
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return res


@app.route('/api/shift/export.pdf')
def export_shift_pdf():
    """1-Click Branded PDF Crate Audit Report with Goose Industrial Solutions & MEXai logos (shift or date/time range)."""
    shift_id_raw = request.args.get("shift_id")
    shift_id = int(shift_id_raw) if (shift_id_raw and shift_id_raw.isdigit()) else None
    try:
        start_ts, end_ts = parse_export_range(request.args.get("start"), request.args.get("end"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    pdf_bytes = shift_logger.export_shift_pdf(
        shift_id=shift_id,
        goose_logo_path=os.path.join(app.root_path, "static", "img", "goose_brand_logo.png"),
        mexai_logo_path=os.path.join(app.root_path, "static", "img", "mexai_logo.png"),
        client_logo_path=os.path.join(app.root_path, "static", "img", "milma_client_logo.png"),
        expected_pouches=expected_pouches_per_crate,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    ts = time.strftime("%Y%m%d_%H%M%S")
    if start_ts or end_ts:
        s_tag = (start_ts or "start").replace("-", "").replace(":", "").replace("T", "_")[:13]
        e_tag = (end_ts or "now").replace("-", "").replace(":", "").replace("T", "_")[:13]
        fname = f"vision_range_{s_tag}_to_{e_tag}.pdf"
    else:
        fname = f"vision_crate_audit_{ts}.pdf"
    res = Response(pdf_bytes, mimetype='application/pdf')
    res.headers['Content-Disposition'] = f'attachment; filename="{fname}"'
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return res


@app.route('/api/email/status', methods=['GET'])
@require_supervisor
def get_email_admin_status():
    """Full daily report emailer configuration & queue details (Supervisor PIN required)."""
    return jsonify(daily_email_reporter.get_admin_status())


@app.route('/api/email/send_test', methods=['POST'])
@require_supervisor
def send_test_report_email():
    """Send an immediate test/on-demand production report email (explicit recipients required for tests)."""
    data = request.json or {}
    now_dt = datetime.now()
    try:
        start_ts, end_ts = parse_export_range(data.get("start"), data.get("end"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    if not start_ts and not end_ts:
        shift_snap, _ = _get_committed_snapshot()
        start_ts = shift_snap.get("started_at") or now_dt.replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")
        end_ts = now_dt.strftime("%Y-%m-%dT%H:%M:%S")
    elif not start_ts:
        start_ts = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")
    elif not end_ts:
        end_ts = now_dt.strftime("%Y-%m-%dT%H:%M:%S")

    report_date = str(data.get("report_date") or start_ts[:10])
    is_test = bool(data.get("is_test", True))
    recipients_override = data.get("recipients")
    try:
        res = daily_email_reporter.send_range_report_now(
            start_ts=start_ts,
            end_ts=end_ts,
            report_date=report_date,
            expected_pouches=expected_pouches_per_crate,
            is_test=is_test,
            recipients_override=recipients_override,
        )
        return jsonify(res)
    except Exception as e:
        logger.warning(f"Manual/test email send failed: {e}")
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route('/api/dataset/start', methods=['POST'])
@require_supervisor
def start_dataset_capture():
    """Start zero-impact background capture of clean crate frames + YOLO pre-labels."""
    data = request.json or {}
    target_count = int(data.get("target_count", 250))
    min_interval_s = float(data.get("min_interval_s", 2.0))
    status = dataset_collector.start(target_count=target_count, min_interval_s=min_interval_s)
    return jsonify({"ok": True, "dataset_capture": status})


@app.route('/api/dataset/stop', methods=['POST'])
@require_supervisor
def stop_dataset_capture():
    """Stop active background dataset capture."""
    status = dataset_collector.stop()
    return jsonify({"ok": True, "dataset_capture": status})


@app.route('/api/dataset/cleanup', methods=['POST'])
@require_supervisor
def cleanup_dataset_capture():
    """Delete all captured dataset frames/labels from the Pi to reclaim SD card space."""
    res = dataset_collector.cleanup()
    return jsonify(res)


if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5050))
    print(f"\n🚀 Starting Vision AI Object & Color Detection Dashboard on http://localhost:{port}")
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
