#!/usr/bin/env python3
"""
Goose Industrial Solutions - Vision AI Object & Color Classifier
Milma Kottayam Dairy Project
Baumer GigE Machine Vision Camera + Ultralytics YOLOv8 + Lens ISP Pipeline
"""

import os
import sys
import signal
import time
import json
import logging
import threading
from typing import Dict, Any, List, Tuple, Optional

import cv2
import numpy as np
from flask import Flask, render_template, Response, jsonify, request
from ultralytics import YOLO

from baumer_camera import BaumerCamera
from shift_logger import ShiftLogger
from hailo_detector import HailoYOLODetector, is_hailo_available

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("MilmaVision")

app = Flask(__name__)

# ==============================================================================
# GLOBAL CONFIGURATION & TUNING PARAMETERS
# ==============================================================================
# Power-Cut Safe SQLite Shift Logger (WAL mode)
shift_logger = ShiftLogger(os.environ.get("SHIFT_DB_PATH", "data/milma_shifts.db"))
_restored_shift = shift_logger.get_active_shift()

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

def _graceful_shutdown(signum, frame):
    """Release Baumer CCP control and Hailo-8L PCIe vDMA cleanly on systemd stop/restart."""
    logger.info(f"Received signal {signum} — releasing camera & Hailo NPU cleanly...")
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

signal.signal(signal.SIGTERM, _graceful_shutdown)
signal.signal(signal.SIGINT, _graceful_shutdown)

# Detection cutoff (tuned for zero duplicate count on shingled pouches)
confidence_cutoff = 0.38

# Hardware Camera & Lens ISP Settings
baumer_cam: Optional[BaumerCamera] = None
baumer_connected = False
camera_source = os.environ.get("CAMERA_SOURCE", "simulated")  # 'simulated', 'webcam', or 'baumer'
baumer_exposure_ms = 30.0

# Persistent Camera Orientation (0, 90, 180, 270 deg) — defaults to 180° for inverted overhead mount
CAMERA_CONFIG_PATH = os.environ.get("CAMERA_CONFIG_PATH", "data/camera_config.json")


def _normalize_rotation(deg: Any) -> int:
    try:
        val = int(round(float(deg))) % 360
    except Exception:
        return 180
    return val if val in (0, 90, 180, 270) else 180


def _read_camera_config() -> Dict[str, Any]:
    try:
        if os.path.exists(CAMERA_CONFIG_PATH):
            with open(CAMERA_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.warning(f"Could not read {CAMERA_CONFIG_PATH}: {e}")
    return {}


def _write_camera_config(patch: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(CAMERA_CONFIG_PATH) or ".", exist_ok=True)
        cfg = _read_camera_config()
        cfg.update(patch)
        tmp_path = f"{CAMERA_CONFIG_PATH}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp_path, CAMERA_CONFIG_PATH)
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
    "brightness": 5,        # -50 to +50
    "contrast": 1.18,       # 0.50 to 2.00
    "saturation": 1.35,     # 0.00 to 2.50
    "gamma": 0.85,          # 0.40 to 2.00
    "auto_wb": True,        # Auto white balance (Gray World)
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
    return 30.0


lens_settings = _load_lens_settings()
baumer_exposure_ms = _load_exposure_ms()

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
    "y_norm": 0.52
}
# Detection and Counting Engine Filters
detection_filters = {
    "detect_pouches": True,
    "detect_crates": True
}

tracker_state = {
    "total_counted_pouches": int(_restored_shift.get("total_pouches", 0)),
    "total_counted_crates": int(_restored_shift.get("total_crates", 0)),
    "pulse_frames": 0,
    "counted_track_ids": set(),
    "counted_crate_track_ids": set(),
    "track_prev_positions": {},
    "crate_pouch_peaks": {},
    "last_audit_status": "NOMINAL (20/20)",
    "last_audit_class": "badge-pass",
    "current_crate_pouches": 0,
    "current_crates_count": 0
}

# Stream Frame & Telemetry State
latest_jpeg_frame: Optional[bytes] = None
latest_telemetry: Dict[str, Any] = {
    "camera_source": camera_source,
    "camera_connected": False,
    "inference_engine": inference_engine,
    "active_shift": _restored_shift,
    "fps": 0.0,
    "exposure_ms": 30.0,
    "camera_rotation": camera_rotation,
    "lens_settings": lens_settings,
    "detected_objects": [],
    "color_distribution": {},
    "total_detections": 0,
    "roi_enabled": True,
    "detect_pouches": True,
    "detect_crates": True,
    "total_counted_pouches": int(_restored_shift.get("total_pouches", 0)),
    "total_counted_crates": int(_restored_shift.get("total_crates", 0)),
    "current_crate_pouches": 0,
    "current_crates_count": 0,
    "last_audit_status": "NOMINAL (20/20)",
    "last_audit_class": "badge-pass"
}

frame_cond = threading.Condition()
latest_frame_id = 0

# ==============================================================================
# LENS ISP COLOR ENHANCEMENT ENGINE
# ==============================================================================
def enhance_lens_frame(frame: np.ndarray) -> np.ndarray:
    """
    Fast SIMD-vectorized ISP: transforms linear raw sensor output into a vibrant,
    color-accurate image (Auto White Balance, Gamma, Brightness/Contrast, Saturation).
    """
    if frame is None or frame.size == 0:
        return frame

    # 1. White Balance (Gray World Color Constancy via fast C++ cv2.mean)
    scale_b, scale_g, scale_r = 1.0, 1.0, 1.0
    if lens_settings.get("auto_wb", True):
        m_b, m_g, m_r, _ = cv2.mean(frame)
        m_gray = (m_b + m_g + m_r) / 3.0
        scale_b = float(np.clip(m_gray / (m_b + 1e-5), 0.75, 1.40))
        scale_g = float(np.clip(m_gray / (m_g + 1e-5), 0.75, 1.40))
        scale_r = float(np.clip(m_gray / (m_r + 1e-5), 0.75, 1.40))

    # Manual RGB Channel Gains + Temperature (Warm/Cool) + Tint (Green/Magenta)
    # Folded directly into the single 3-channel uint8 LUT -> 0.00ms extra CPU overhead!
    red_gain = max(0.5, min(2.0, float(lens_settings.get("red_gain", 1.0))))
    green_gain = max(0.5, min(2.0, float(lens_settings.get("green_gain", 1.0))))
    blue_gain = max(0.5, min(2.0, float(lens_settings.get("blue_gain", 1.0))))
    temp_k = max(-50.0, min(50.0, float(lens_settings.get("temperature", 0.0)))) / 100.0
    tint_k = max(-50.0, min(50.0, float(lens_settings.get("tint", 0.0)))) / 100.0

    scale_r *= red_gain * (1.0 + temp_k * 0.60) * (1.0 + tint_k * 0.25)
    scale_g *= green_gain * (1.0 - tint_k * 0.50)
    scale_b *= blue_gain * (1.0 - temp_k * 0.60) * (1.0 + tint_k * 0.25)

    # 2. Vectorized 3-channel uint8 LUT (Gamma + Contrast + Brightness + WB + RGB/Temp/Tint)
    gamma = max(0.4, min(2.0, float(lens_settings.get("gamma", 0.85))))
    inv_gamma = 1.0 / gamma
    contrast = max(0.5, min(2.0, float(lens_settings.get("contrast", 1.18))))
    brightness = float(lens_settings.get("brightness", 5))

    x = np.arange(256, dtype=np.float32)
    base = (((x / 255.0) ** inv_gamma) * 255.0 - 128.0) * contrast + 128.0 + brightness
    lut = np.empty((1, 256, 3), dtype=np.uint8)
    lut[0, :, 0] = np.clip(base * scale_b, 0, 255).astype(np.uint8)
    lut[0, :, 1] = np.clip(base * scale_g, 0, 255).astype(np.uint8)
    lut[0, :, 2] = np.clip(base * scale_r, 0, 255).astype(np.uint8)
    enhanced = cv2.LUT(frame, lut)

    # 3. Fast uint8 LUT Saturation & Hue Shift in HSV space (no float32 image copy)
    sat_scale = max(0.0, min(2.5, float(lens_settings.get("saturation", 1.35))))
    hue_deg = max(-30.0, min(30.0, float(lens_settings.get("hue_shift", 0.0))))
    hue_cv = int(round(hue_deg / 2.0))  # OpenCV Hue range is 0..179 (2 deg per unit)
    if abs(sat_scale - 1.0) > 0.05 or hue_cv != 0:
        hsv = cv2.cvtColor(enhanced, cv2.COLOR_BGR2HSV)
        if abs(sat_scale - 1.0) > 0.05:
            sat_lut = np.clip(x * sat_scale, 0, 255).astype(np.uint8)
            hsv[:, :, 1] = cv2.LUT(hsv[:, :, 1], sat_lut)
        if hue_cv != 0:
            h_lut = np.array([(i + hue_cv) % 180 for i in range(256)], dtype=np.uint8)
            hsv[:, :, 0] = cv2.LUT(hsv[:, :, 0], h_lut)
        enhanced = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)

    return enhanced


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
    annotated = frame.copy()

    # Calculate Conveyor ROI pixel bounds
    rx1 = int(roi_settings.get("xmin", 0.04) * w)
    ry1 = int(roi_settings.get("ymin", 0.04) * h)
    rx2 = int(roi_settings.get("xmax", 0.96) * w)
    ry2 = int(roi_settings.get("ymax", 0.96) * h)
    is_roi_enabled = roi_settings.get("enabled", True)

    detect_pouches = detection_filters.get("detect_pouches", True)
    detect_crates = detection_filters.get("detect_crates", True)

    # Run ByteTrack tracking with calibrated NMS IoU threshold (0.45)
    results = yolo_model.track(
        frame,
        tracker="bytetrack.yaml",
        persist=True,
        imgsz=640,
        conf=confidence_cutoff,
        iou=0.45,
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
                    if ios > 0.50:
                        is_dup = True
                        break
        if not is_dup:
            filtered_items.append(cand)

    # Separate pouch vs crate items
    pouch_items = [it for it in filtered_items if "pouch" in it["obj_name"]]
    crate_items = [it for it in filtered_items if it["obj_name"] in ["crate", "empty_tray"]]

    crate_pouch_count = len(pouch_items) if detect_pouches else 0
    crates_in_view = len(crate_items) if detect_crates else 0
    tracker_state["current_crate_pouches"] = crate_pouch_count
    tracker_state["current_crates_count"] = crates_in_view

    # Tripwire Line Crossing Logic (Crate-Gated: pouches are ONLY added to shift totals
    # when their crate crosses the tripwire, ensuring 100% crate-to-pouch reconciliation)
    line_y = int(tripwire_settings.get("y_norm", 0.52) * h)
    now_time = time.monotonic()

    if detect_crates:
        for item in crate_items:
            tid = item["track_id"]
            cx, cy = item["center"]
            bx1, by1, bx2, by2 = item["bbox"]
            if tid is not None:
                # Count pouches spatially contained within this specific crate (6% rim margin)
                if detect_pouches:
                    mx = int((bx2 - bx1) * 0.06)
                    my = int((by2 - by1) * 0.06)
                    in_crate = [
                        p for p in pouch_items
                        if (bx1 - mx) <= p["center"][0] <= (bx2 + mx)
                        and (by1 - my) <= p["center"][1] <= (by2 + my)
                    ]
                    cur_total = len(in_crate)
                    cur_green = sum(1 for p in in_crate if p["obj_name"] == "pouch_green")
                    cur_orange = sum(1 for p in in_crate if p["obj_name"] == "pouch_orange")
                    cur_purple = sum(1 for p in in_crate if p["obj_name"] == "pouch_purple")
                else:
                    cur_total = cur_green = cur_orange = cur_purple = 0

                # Track peak stable pouch count for this crate while in camera view
                prev_peak = tracker_state["crate_pouch_peaks"].get(tid)
                if prev_peak is None or cur_total >= prev_peak["total"]:
                    tracker_state["crate_pouch_peaks"][tid] = {
                        "total": cur_total,
                        "green": cur_green,
                        "orange": cur_orange,
                        "purple": cur_purple,
                        "ts": now_time,
                    }

                prev_info = tracker_state["track_prev_positions"].get(tid)
                if prev_info is not None:
                    prev_cx, prev_cy, _ = prev_info
                    if (prev_cy < line_y <= cy) or (prev_cy > line_y >= cy):
                        if tid not in tracker_state["counted_crate_track_ids"]:
                            tracker_state["counted_crate_track_ids"].add(tid)
                            snap = tracker_state["crate_pouch_peaks"].get(
                                tid, {"total": cur_total, "green": cur_green, "orange": cur_orange, "purple": cur_purple}
                            )
                            tracker_state["total_counted_crates"] += 1
                            if detect_pouches:
                                tracker_state["total_counted_pouches"] += snap["total"]
                            tracker_state["pulse_frames"] = 8
                            try:
                                shift_logger.record_crate_audit(
                                    crate_type=item["obj_name"],
                                    pouch_count=snap["total"],
                                    pouch_green=snap["green"],
                                    pouch_orange=snap["orange"],
                                    pouch_purple=snap["purple"],
                                    track_id=tid,
                                    confidence=item["conf"],
                                )
                            except Exception as e:
                                logger.warning(f"Shift log crate audit write error: {e}")
                tracker_state["track_prev_positions"][tid] = (cx, cy, now_time)

    # Clean old tracks (> 30s)
    if len(tracker_state["track_prev_positions"]) > 400:
        tracker_state["track_prev_positions"] = {
            k: v for k, v in tracker_state["track_prev_positions"].items()
            if now_time - v[2] < 30.0
        }
        tracker_state["crate_pouch_peaks"] = {
            k: v for k, v in tracker_state["crate_pouch_peaks"].items()
            if now_time - v["ts"] < 30.0
        }

    # Crate Audit Verdict
    if not detect_pouches:
        tracker_state["last_audit_status"] = "POUCH DETECTION PAUSED"
        tracker_state["last_audit_class"] = "badge-warn"
    elif crate_pouch_count == 20:
        tracker_state["last_audit_status"] = "PASSED: NOMINAL (20/20)"
        tracker_state["last_audit_class"] = "badge-pass"
    elif crate_pouch_count in [18, 19]:
        tracker_state["last_audit_status"] = f"DEFECT: UNDERFILLED ({crate_pouch_count}/20)"
        tracker_state["last_audit_class"] = "badge-fail"
    elif crate_pouch_count > 20:
        tracker_state["last_audit_status"] = f"DEFECT: OVERFILLED ({crate_pouch_count}/20)"
        tracker_state["last_audit_class"] = "badge-fail"
    elif crate_pouch_count == 0:
        tracker_state["last_audit_status"] = "EMPTY CONVEYOR / TRAY"
        tracker_state["last_audit_class"] = "badge-warn"

    # ==========================================================================
    # INDUSTRIAL CAMERA HUD OVERLAYS (Goose Azure/Aqua + MEXai Cyan/Magenta)
    # ==========================================================================
    # OpenCV BGR Brand Palette
    BGR_PANEL = (24, 15, 10)          # #0A0F18 Obsidian
    BGR_GOOSE_AZURE = (255, 168, 24)  # #18A8FF
    BGR_GOOSE_AQUA = (200, 230, 44)   # #2CE6C8
    BGR_MEXAI_CYAN = (255, 229, 0)    # #00E5FF
    BGR_MEXAI_MAG = (255, 28, 217)    # #D91CFF
    BGR_PASS_MINT = (138, 229, 34)    # #22E58A
    BGR_GRID_LINE = (110, 90, 45)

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

    # 1. Conveyor ROI Boundary (Machined Corner Brackets + Subtle Guide)
    if is_roi_enabled:
        cv2.rectangle(annotated, (rx1, ry1), (rx2, ry2), BGR_GRID_LINE, 1)
        _draw_corner_brackets(annotated, rx1, ry1, rx2, ry2, BGR_GOOSE_AQUA, length=28, thick=2)
        _draw_hud_pill(annotated, rx1 + 10, max(58, ry1 + 26), "INSPECTION ROI  ACTIVE", BGR_GOOSE_AQUA, font_scale=0.44)

    # 2. Precision Laser Tripwire Line (Cyan -> Mint Flash on Crossing)
    if tripwire_settings.get("enabled", True):
        is_pulsing = tracker_state["pulse_frames"] > 0
        if is_pulsing:
            tracker_state["pulse_frames"] -= 1
        tw_color = BGR_PASS_MINT if is_pulsing else BGR_MEXAI_CYAN
        tw_thick = 3 if is_pulsing else 2

        # Draw crisp segmented laser line across ROI
        dash_len, gap_len = 18, 8
        for sx in range(rx1, rx2, dash_len + gap_len):
            ex = min(rx2, sx + dash_len)
            cv2.line(annotated, (sx, line_y), (ex, line_y), tw_color, tw_thick, cv2.LINE_AA)

        # Left & right precision edge markers
        tri_l = np.array([[rx1, line_y - 6], [rx1 + 10, line_y], [rx1, line_y + 6]], dtype=np.int32)
        tri_r = np.array([[rx2, line_y - 6], [rx2 - 10, line_y], [rx2, line_y + 6]], dtype=np.int32)
        cv2.fillPoly(annotated, [tri_l, tri_r], tw_color)

        tw_label = f"TRIPWIRE   CRATES: {tracker_state['total_counted_crates']}  |  POUCHES: {tracker_state['total_counted_pouches']}"
        _draw_hud_pill(annotated, rx1 + 14, max(44, line_y - 8), tw_label, tw_color, font_scale=0.46)

    detected_items = []
    color_dist: Dict[str, int] = {}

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

        color_dist[color_name] = color_dist.get(color_name, 0) + 1

        detected_items.append({
            "object": obj_name,
            "color": color_name,
            "color_hex": hex_color,
            "bgr": bgr_color,
            "confidence": round(conf * 100.0, 1),
            "track_id": tid,
            "bbox": [x1, y1, x2, y2]
        })

        # Industrial machined bounding box (thin outline + bold corner ticks)
        cv2.rectangle(annotated, (x1, y1), (x2, y2), bgr_color, 1, cv2.LINE_AA)
        _draw_corner_brackets(annotated, x1, y1, x2, y2, bgr_color, length=16, thick=2)

        tid_tag = f" #{tid}" if tid is not None else ""
        short_name = obj_name.replace("pouch_", "").replace("_", " ").upper()
        label = f"{short_name}{tid_tag}  {int(conf * 100)}%"
        _draw_hud_pill(annotated, x1, max(26, y1 - 3), label, bgr_color, font_scale=0.44 if w < 1200 else 0.50)

    # Sleek Minimal Industrial Top HUD Bar
    hud_h = 34 if h < 1000 else 44
    cv2.rectangle(annotated, (0, 0), (w, hud_h), BGR_PANEL, -1)
    # Two-tone Goose + MEXai precision bottom rule
    mid_w = w // 2
    cv2.line(annotated, (0, hud_h), (mid_w, hud_h), BGR_GOOSE_AZURE, 2)
    cv2.line(annotated, (mid_w, hud_h), (w, hud_h), BGR_MEXAI_CYAN, 2)

    hud_font = cv2.FONT_HERSHEY_SIMPLEX
    hud_scale = 0.48 if w < 1200 else 0.56
    cv2.putText(annotated, "VISION", (14, int(hud_h * 0.68)),
                hud_font, hud_scale, BGR_GOOSE_AQUA, 2, cv2.LINE_AA)
    cv2.putText(annotated, "|  CONVEYOR INSPECTION", (86 if w < 1200 else 98, int(hud_h * 0.68)),
                hud_font, hud_scale * 0.88, (215, 225, 238), 1, cv2.LINE_AA)

    # Compact Right Tally
    pouch_status_str = f"POUCHES: {crate_pouch_count}/20" if detect_pouches else "POUCHES: OFF"
    crate_status_str = f"CRATES: {crates_in_view}" if detect_crates else "CRATES: OFF"
    tally_str = f"{crate_status_str}   |   {pouch_status_str}"
    (tw, _), _ = cv2.getTextSize(tally_str, hud_font, hud_scale * 0.85, 1)
    cv2.putText(annotated, tally_str, (w - tw - 14, int(hud_h * 0.68)),
                hud_font, hud_scale * 0.85, (235, 242, 250), 1, cv2.LINE_AA)

    telemetry = {
        "detected_objects": [
            {
                "object": it["object"],
                "color": it["color"],
                "color_hex": it["color_hex"],
                "confidence": it["confidence"],
                "track_id": it.get("track_id"),
                "bbox": it["bbox"]
            }
            for it in detected_items
        ],
        "color_distribution": color_dist,
        "total_detections": len(detected_items),
        "detect_pouches": detect_pouches,
        "detect_crates": detect_crates,
        "current_crate_pouches": crate_pouch_count,
        "total_counted_pouches": tracker_state["total_counted_pouches"],
        "current_crates_count": crates_in_view,
        "total_counted_crates": tracker_state["total_counted_crates"],
        "last_audit_status": tracker_state["last_audit_status"],
        "last_audit_class": tracker_state["last_audit_class"],
        "roi_enabled": is_roi_enabled,
        "active_tracks_count": len(tracker_state["track_prev_positions"])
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
# BACKGROUND VIDEO CAPTURE WORKER
# ==============================================================================
def video_capture_worker():
    """Continuously fetches frames, enhances lens colors, runs YOLO detection, and feeds stream."""
    global baumer_cam, baumer_connected, camera_source, latest_jpeg_frame, latest_telemetry, latest_frame_id

    webcam_cap = None
    fps_count = 0
    fps_timer = time.monotonic()
    current_fps = 0.0
    baumer_last_error = ""
    last_baumer_attempt = 0.0
    baumer_empty_streak = 0

    while True:
      try:
        frame = None
        is_baumer_standby = False

        if camera_source == "baumer":
            if webcam_cap is not None:
                try:
                    webcam_cap.release()
                except Exception:
                    pass
                webcam_cap = None

            now_s = time.monotonic()
            if baumer_cam is None and (now_s - last_baumer_attempt > 2.0):
                last_baumer_attempt = now_s
                cam = None
                try:
                    print("Connecting to Baumer VCXG.2-32C at 169.254.123.85...")
                    cam = BaumerCamera(camera_ip="169.254.123.85", host_ip="169.254.128.78")
                    cam.connect()
                    cam.set_exposure_time(int(baumer_exposure_ms * 1000))
                    cam.start_stream()
                    baumer_cam = cam
                    baumer_connected = True
                    baumer_empty_streak = 0
                    baumer_last_error = ""
                    print("✓ Baumer camera online and streaming.")
                except Exception as e:
                    if cam is not None:
                        try:
                            cam.disconnect()
                        except Exception:
                            pass
                    baumer_last_error = str(e)
                    logger.warning(f"Baumer connection: {e}")
                    baumer_connected = False

            if baumer_cam is not None and baumer_connected:
                raw_frame, info = baumer_cam.get_frame(timeout=0.4)
                if raw_frame is not None:
                    baumer_empty_streak = 0
                    # Downsample 3MP (2048x1536) -> 1280x960 BEFORE ISP & YOLO for 2.5x faster Pi 5 FPS
                    rh, rw = raw_frame.shape[:2]
                    if rw > 1280:
                        raw_frame = cv2.resize(
                            raw_frame, (1280, int(rh * (1280.0 / rw))), interpolation=cv2.INTER_LINEAR
                        )
                    raw_frame = apply_frame_orientation(raw_frame, camera_rotation)
                    frame = enhance_lens_frame(raw_frame)
                else:
                    baumer_empty_streak += 1
                    if baumer_empty_streak >= 10:
                        logger.warning("Baumer stream stalled (>4s no frames) — resetting & auto-reconnecting...")
                        try:
                            baumer_cam.disconnect()
                        except Exception:
                            pass
                        baumer_cam = None
                        baumer_connected = False
                        baumer_empty_streak = 0
                        baumer_last_error = "Camera power-cycled or link interrupted — reconnecting..."
                    time.sleep(0.01)

            # If not yet streaming from Baumer, show standby diagnostic screen
            if frame is None:
                frame = make_baumer_standby_frame(baumer_last_error)
                is_baumer_standby = True
                time.sleep(0.08)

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
                frame = enhance_lens_frame(raw_frame)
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
                    frame = loaded_frame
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
                fps_count = 0
                fps_timer = now

            # Run Object Detection & Color Classification (skip on standby diagnostic screen)
            if is_baumer_standby:
                annotated_frame = frame
                telemetry = {
                    "detected_objects": [],
                    "color_distribution": {},
                    "total_detections": 0,
                    "detect_pouches": detection_filters.get("detect_pouches", True),
                    "detect_crates": detection_filters.get("detect_crates", True),
                    "current_crate_pouches": 0,
                    "total_counted_pouches": tracker_state["total_counted_pouches"],
                    "current_crates_count": 0,
                    "total_counted_crates": tracker_state["total_counted_crates"],
                    "last_audit_status": "SEARCHING FOR BAUMER CAMERA...",
                    "last_audit_class": "badge-warn",
                    "roi_enabled": roi_settings.get("enabled", True),
                    "active_tracks_count": 0
                }
            else:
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
                with frame_cond:
                    latest_jpeg_frame = jpeg.tobytes()
                    latest_frame_id += 1
                    latest_telemetry.update({
                        "camera_source": camera_source,
                        "camera_connected": baumer_connected,
                        "inference_engine": inference_engine,
                        "active_shift": shift_logger.get_active_shift(),
                        "fps": current_fps,
                        "exposure_ms": baumer_exposure_ms,
                        "camera_rotation": camera_rotation,
                        "lens_settings": dict(lens_settings),
                        "detected_objects": telemetry["detected_objects"],
                        "color_distribution": telemetry["color_distribution"],
                        "total_detections": telemetry["total_detections"],
                        "detect_pouches": telemetry["detect_pouches"],
                        "detect_crates": telemetry["detect_crates"],
                        "current_crate_pouches": telemetry["current_crate_pouches"],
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


# Launch video worker thread
video_thread = threading.Thread(target=video_capture_worker, daemon=True)
video_thread.start()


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
        return jsonify(dict(latest_telemetry))


@app.route('/api/set_source', methods=['POST'])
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
def set_exposure():
    """Adjusts exposure time of the Baumer GigE camera in milliseconds."""
    global baumer_exposure_ms
    data = request.json or {}
    exp = float(data.get("exposure_ms", 30.0))
    baumer_exposure_ms = max(1.0, min(100.0, exp))

    if baumer_cam is not None and baumer_connected:
        try:
            baumer_cam.set_exposure_time(int(baumer_exposure_ms * 1000))
        except Exception as e:
            logger.warning(f"Error setting exposure: {e}")

    _write_camera_config({"exposure_ms": baumer_exposure_ms})
    return jsonify({"exposure_ms": baumer_exposure_ms})


@app.route('/api/set_rotation', methods=['POST'])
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
    tracker_state["track_prev_positions"].clear()
    _save_camera_rotation(camera_rotation)
    logger.info(f"Camera orientation updated to {camera_rotation}°")
    return jsonify({"camera_rotation": camera_rotation})


@app.route('/api/set_confidence', methods=['POST'])
def set_confidence():
    """Sets YOLO detection confidence cutoff."""
    global confidence_cutoff
    data = request.json or {}
    conf = float(data.get("confidence", 0.20))
    confidence_cutoff = max(0.05, min(0.95, conf))
    return jsonify({"confidence_cutoff": confidence_cutoff})


@app.route('/api/set_lens', methods=['POST'])
def set_lens():
    """Adjusts & persists real-time lens ISP and colour correction settings."""
    data = request.json or {}
    bounds = {
        "brightness": (-50.0, 50.0),
        "contrast": (0.5, 2.0),
        "saturation": (0.0, 2.5),
        "gamma": (0.4, 2.0),
        "red_gain": (0.5, 2.0),
        "green_gain": (0.5, 2.0),
        "blue_gain": (0.5, 2.0),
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
    return jsonify({"lens_settings": lens_settings})


@app.route('/api/toggle_roi', methods=['POST'])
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


@app.route('/api/reset_tripwire', methods=['POST'])
@app.route('/api/shift/new', methods=['POST'])
def reset_tripwire():
    """Closes active shift into SQLite history and starts a fresh shift counter."""
    global tracker_state
    data = request.json or {}
    notes = str(data.get("notes", "")).strip()
    new_shift = shift_logger.start_new_shift(notes=notes)
    tracker_state["total_counted_pouches"] = 0
    tracker_state["total_counted_crates"] = 0
    tracker_state["counted_track_ids"].clear()
    tracker_state["counted_crate_track_ids"].clear()
    tracker_state["track_prev_positions"].clear()
    tracker_state["crate_pouch_peaks"].clear()
    return jsonify({
        "total_counted_pouches": 0,
        "total_counted_crates": 0,
        "active_shift": new_shift
    })


@app.route('/api/shift/reset_all', methods=['POST'])
def reset_all_shift_data():
    """Completely clears all shift logs, crate audits, and live screen counters to start fresh."""
    global tracker_state
    fresh_shift = shift_logger.reset_all_data()
    tracker_state["total_counted_pouches"] = 0
    tracker_state["total_counted_crates"] = 0
    tracker_state["current_crate_pouches"] = 0
    tracker_state["current_crates_count"] = 0
    tracker_state["counted_track_ids"].clear()
    tracker_state["counted_crate_track_ids"].clear()
    tracker_state["track_prev_positions"].clear()
    tracker_state["crate_pouch_peaks"].clear()
    tracker_state["last_audit_status"] = "EMPTY CONVEYOR / TRAY"
    tracker_state["last_audit_class"] = "badge-warn"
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
        "recent_crates": shift_logger.get_crate_audits(limit=50),
        "inference_engine": inference_engine,
    })


@app.route('/api/shift/export.csv')
def export_shift_csv():
    """1-Click Crate-Classified CSV export for current shift, specific shift_id, or all shifts."""
    scope = request.args.get("scope", "single").lower()
    shift_id_raw = request.args.get("shift_id")
    shift_id = int(shift_id_raw) if (shift_id_raw and shift_id_raw.isdigit()) else None

    csv_data = shift_logger.export_shift_csv(shift_id=shift_id, scope=scope)
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = f"milma_all_shifts_{ts}.csv" if scope == "all" else f"milma_crate_audit_{ts}.csv"
    res = Response(csv_data, mimetype='text/csv; charset=utf-8')
    res.headers['Content-Disposition'] = f'attachment; filename="{fname}"'
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return res


@app.route('/api/shift/export.pdf')
def export_shift_pdf():
    """1-Click Branded PDF Crate Audit Report with Goose Industrial Solutions & MEXai logos."""
    shift_id_raw = request.args.get("shift_id")
    shift_id = int(shift_id_raw) if (shift_id_raw and shift_id_raw.isdigit()) else None

    pdf_bytes = shift_logger.export_shift_pdf(
        shift_id=shift_id,
        goose_logo_path=os.path.join(app.root_path, "static", "img", "goose_brand_logo.png"),
        mexai_logo_path=os.path.join(app.root_path, "static", "img", "mexai_logo.png"),
        client_logo_path=os.path.join(app.root_path, "static", "img", "milma_client_logo.png"),
    )
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = f"vision_crate_audit_{ts}.pdf"
    res = Response(pdf_bytes, mimetype='application/pdf')
    res.headers['Content-Disposition'] = f'attachment; filename="{fname}"'
    res.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return res


if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5050))
    print(f"\n🚀 Starting Vision AI Object & Color Detection Dashboard on http://localhost:{port}")
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
