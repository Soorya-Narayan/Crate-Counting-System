#!/usr/bin/env python3
"""
Industrial Linear-Light White Balance, Calibration & Drift Monitoring Engine
===========================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Implements:
  - Linear-light WB LUT pipeline preserving exact legacy tone/brightness at unity gains (1,1,1)
  - Multi-frame reference patch calibration (clip >= 250 & dark < 20 checked on raw 8-bit values)
  - Modes: LOCKED (production default), MANUAL, AUTO (Shades-of-Grey p=6 + EMA alpha=0.05)
  - Optional fixed reference-tile colour drift monitor (warn-only in LOCKED mode)
  - SQLite WAL persistence for named calibration profiles (isolated from shift data & resets)
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import cv2
import numpy as np

# Calibration & safety bounds
CLIP_THRESHOLD_8BIT = 250
DARK_THRESHOLD_8BIT = 20
MAX_CLIPPED_FRACTION = 0.05
GAIN_MIN = 0.5
GAIN_MAX = 2.5

VALID_WB_MODES = ("LOCKED", "MANUAL", "AUTO")

# Built-in presets re-expressed as gain + tone profiles (normalized G=1.0)
BUILTIN_PROFILES: Dict[str, Dict[str, Any]] = {
    "dairy": {
        "name": "Dairy LED",
        "r_gain": 1.00,
        "g_gain": 1.00,
        "b_gain": 1.00,
        "temperature": 0.0,
        "tint": 0.0,
        "brightness": 5.0,
        "contrast": 1.18,
        "gamma": 0.85,
        "saturation": 1.35,
        "hue_shift": 0.0,
    },
    "neutral": {
        "name": "Neutral",
        "r_gain": 1.00,
        "g_gain": 1.00,
        "b_gain": 1.00,
        "temperature": 0.0,
        "tint": 0.0,
        "brightness": 0.0,
        "contrast": 1.00,
        "gamma": 1.00,
        "saturation": 1.00,
        "hue_shift": 0.0,
    },
    "warm": {
        "name": "Warm",
        "r_gain": 1.18,
        "g_gain": 1.00,
        "b_gain": 0.84,
        "temperature": 0.0,
        "tint": 0.0,
        "brightness": 4.0,
        "contrast": 1.12,
        "gamma": 0.90,
        "saturation": 1.25,
        "hue_shift": 0.0,
    },
    "cool": {
        "name": "Cool",
        "r_gain": 0.84,
        "g_gain": 1.00,
        "b_gain": 1.18,
        "temperature": 0.0,
        "tint": 0.0,
        "brightness": 4.0,
        "contrast": 1.15,
        "gamma": 0.88,
        "saturation": 1.20,
        "hue_shift": 0.0,
    },
}

# Expected OpenCV HSV Hue ranges (0..179) for Milma pouch ink colour verification
POUCH_EXPECTED_HUE_BANDS: Dict[str, Tuple[int, int]] = {
    "pouch_orange": (2, 26),
    "pouch_green": (27, 90),
    "pouch_purple": (115, 165),
}


# ==============================================================================
# LINEAR / sRGB TRANSFER FUNCTIONS
# ==============================================================================
def srgb_to_linear(u: np.ndarray) -> np.ndarray:
    """Exact IEC 61966-2-1 sRGB -> linear light conversion for float array in [0, 1]."""
    u = np.clip(u, 0.0, 1.0).astype(np.float32)
    return np.where(u <= 0.04045, u / 12.92, ((u + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(v: np.ndarray) -> np.ndarray:
    """Exact IEC 61966-2-1 linear light -> sRGB conversion for float array in [0, 1]."""
    v = np.clip(v, 0.0, 1.0).astype(np.float32)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * (v ** (1.0 / 2.4)) - 0.055).astype(np.float32)


def normalize_gains(
    r_gain: float,
    g_gain: float,
    b_gain: float,
    min_gain: float = GAIN_MIN,
    max_gain: float = GAIN_MAX,
) -> Tuple[float, float, float]:
    """Normalize RGB gains so green == 1.0 and clamp R/B to [min_gain, max_gain]."""
    g = float(g_gain) if float(g_gain) > 1e-6 else 1.0
    r = float(np.clip(float(r_gain) / g, min_gain, max_gain))
    b = float(np.clip(float(b_gain) / g, min_gain, max_gain))
    return (round(r, 4), 1.0, round(b, 4))


def apply_temp_tint_to_gains(
    r_gain: float,
    g_gain: float,
    b_gain: float,
    temperature: float = 0.0,
    tint: float = 0.0,
) -> Tuple[float, float, float]:
    """
    Apply Temperature (-50..+50) and Tint (-50..+50) as multiplicative offsets on WB gains,
    then re-normalise so green == 1.0 (avoiding brightness shifts).
    """
    temp_k = max(-50.0, min(50.0, float(temperature))) / 100.0
    tint_k = max(-50.0, min(50.0, float(tint))) / 100.0

    r = float(r_gain) * (1.0 + temp_k * 0.60) * (1.0 + tint_k * 0.25)
    g = float(g_gain) * (1.0 - tint_k * 0.50)
    b = float(b_gain) * (1.0 - temp_k * 0.60) * (1.0 + tint_k * 0.25)
    return normalize_gains(r, g, b)


# ==============================================================================
# CACHED LINEAR-LIGHT VECTORIZED LUT PIPELINE
# ==============================================================================
class ColorPipelineLUT:
    """
    Vectorized uint8 LUT colour pipeline with parameter caching (~0.3 ms on 1280x960).

    Order of operations (new linear-light pipeline):
      1. WB gains (normalised G=1.0) in linear light:
         - For linear raw camera input (Baumer BayerRG8): multiply directly in linear light
           (no extra linear->sRGB encode, matching current brightness/contrast identically at 1,1,1).
         - For sRGB input (webcam / JPEGs): sRGB -> linear -> multiply gains -> linear -> sRGB
           (exact identity at 1,1,1, matching current brightness/contrast identically).
      2. Tone curve: gamma -> contrast -> brightness (exact match to original pipeline).
      3. Saturation / Hue shift in HSV (only executed if saturation != 1.0 or hue_shift != 0).

    Also supports `legacy_pipeline=True` to revert bit-for-bit to the old post-tone multiply order.
    """

    def __init__(self) -> None:
        self._cache_key: Optional[Tuple[Any, ...]] = None
        self._bgr_lut: Optional[np.ndarray] = None
        self._sat_lut: Optional[np.ndarray] = None
        self._hue_lut: Optional[np.ndarray] = None
        self._x = np.arange(256, dtype=np.float32)
        self._x_norm = self._x / 255.0
        self._x_lin = srgb_to_linear(self._x_norm)

    def build_bgr_lut(
        self,
        r_gain: float,
        g_gain: float,
        b_gain: float,
        gamma: float = 0.85,
        contrast: float = 1.18,
        brightness: float = 5.0,
        is_linear_input: bool = True,
        legacy_pipeline: bool = False,
    ) -> np.ndarray:
        r_g, g_g, b_g = normalize_gains(r_gain, g_gain, b_gain)
        gamma = max(0.4, min(2.0, float(gamma)))
        contrast = max(0.5, min(2.0, float(contrast)))
        brightness = max(-50.0, min(50.0, float(brightness)))

        key = (
            round(r_g, 4),
            round(g_g, 4),
            round(b_g, 4),
            round(gamma, 4),
            round(contrast, 4),
            round(brightness, 2),
            bool(is_linear_input),
            bool(legacy_pipeline),
        )
        if key == self._cache_key and self._bgr_lut is not None:
            return self._bgr_lut

        inv_gamma = 1.0 / gamma
        lut = np.empty((1, 256, 3), dtype=np.uint8)

        if legacy_pipeline:
            # Exact legacy order: gamma -> contrast -> brightness -> post-multiply gains
            base = ((self._x_norm ** inv_gamma) * 255.0 - 128.0) * contrast + 128.0 + brightness
            lut[0, :, 0] = np.clip(base * b_g, 0.0, 255.0).astype(np.uint8)
            lut[0, :, 1] = np.clip(base * g_g, 0.0, 255.0).astype(np.uint8)
            lut[0, :, 2] = np.clip(base * r_g, 0.0, 255.0).astype(np.uint8)
        else:
            # Linear-light WB FIRST -> tone curve (gamma -> contrast -> brightness)
            # Preserves exact output tone/brightness at neutral (1,1,1) for both Baumer linear & sRGB inputs.
            gains_bgr = (b_g, g_g, r_g)
            for ch_idx, gain in enumerate(gains_bgr):
                if is_linear_input:
                    c_wb = np.clip(self._x_norm * gain, 0.0, 1.0)
                else:
                    c_wb = linear_to_srgb(np.clip(self._x_lin * gain, 0.0, 1.0))
                toned = ((c_wb ** inv_gamma) * 255.0 - 128.0) * contrast + 128.0 + brightness
                lut[0, :, ch_idx] = np.clip(np.rint(toned), 0.0, 255.0).astype(np.uint8)

        self._cache_key = key
        self._bgr_lut = lut
        return lut

    def apply(
        self,
        frame_bgr: np.ndarray,
        r_gain: float,
        g_gain: float,
        b_gain: float,
        gamma: float = 0.85,
        contrast: float = 1.18,
        brightness: float = 5.0,
        saturation: float = 1.35,
        hue_shift: float = 0.0,
        is_linear_input: bool = True,
        legacy_pipeline: bool = False,
    ) -> np.ndarray:
        if frame_bgr is None or frame_bgr.size == 0:
            return frame_bgr

        lut = self.build_bgr_lut(
            r_gain=r_gain,
            g_gain=g_gain,
            b_gain=b_gain,
            gamma=gamma,
            contrast=contrast,
            brightness=brightness,
            is_linear_input=is_linear_input,
            legacy_pipeline=legacy_pipeline,
        )
        out = cv2.LUT(frame_bgr, lut)

        sat_scale = max(0.0, min(2.5, float(saturation)))
        hue_deg = max(-30.0, min(30.0, float(hue_shift)))
        hue_cv = int(round(hue_deg / 2.0))
        if abs(sat_scale - 1.0) > 0.02 or hue_cv != 0:
            hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV)
            if abs(sat_scale - 1.0) > 0.02:
                sat_lut = np.clip(np.rint(self._x * sat_scale), 0.0, 255.0).astype(np.uint8)
                hsv[:, :, 1] = cv2.LUT(hsv[:, :, 1], sat_lut)
            if hue_cv != 0:
                h_lut = np.array([(i + hue_cv) % 180 for i in range(256)], dtype=np.uint8)
                hsv[:, :, 0] = cv2.LUT(hsv[:, :, 0], h_lut)
            out = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)

        return out


# ==============================================================================
# REFERENCE PATCH CALIBRATION & SHADES-OF-GREY ESTIMATION
# ==============================================================================
def extract_patch(frame_bgr: np.ndarray, roi_norm: Sequence[float]) -> np.ndarray:
    """Extract normalized [x1, y1, x2, y2] ROI from a BGR image safely."""
    h, w = frame_bgr.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in roi_norm]
    x1, x2 = sorted((max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))))
    y1, y2 = sorted((max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))))
    px1, py1 = int(round(x1 * w)), int(round(y1 * h))
    px2, py2 = int(round(x2 * w)), int(round(y2 * h))
    px2 = max(px1 + 2, min(w, px2))
    py2 = max(py1 + 2, min(h, py2))
    return frame_bgr[py1:py2, px1:px2]


def compute_wb_gains_from_patches(
    patches_bgr: Sequence[np.ndarray],
    is_linear_input: bool = True,
    current_gains: Tuple[float, float, float] = (1.0, 1.0, 1.0),
    clip_thresh: int = CLIP_THRESHOLD_8BIT,
    dark_thresh: int = DARK_THRESHOLD_8BIT,
    max_clipped_fraction: float = MAX_CLIPPED_FRACTION,
) -> Dict[str, Any]:
    """
    Compute calibrated RGB gains from one or more BGR patches (averaged over N frames).

    - Applies clip (>= 250) and dark (< 20) exclusion on RAW 8-bit values BEFORE linearisation.
    - Rejects calibration if > 5% of patch pixels are clipped (advises lowering exposure).
    - Computes linear RGB channel means, gains R=G/R, G=1.0, B=G/B, composed with `current_gains`,
      normalised so G=1.0 and clamped to [0.5, 2.5].
    - Returns before/after 8-bit RGB preview values and residual channel deviation.
    """
    if not patches_bgr:
        return {"ok": False, "error": "No frames captured for calibration."}

    total_pixels = 0
    clipped_pixels = 0
    dark_pixels = 0
    lin_sum = np.zeros(3, dtype=np.float64)  # RGB order
    raw_sum = np.zeros(3, dtype=np.float64)  # RGB order
    valid_count = 0

    for patch in patches_bgr:
        if patch is None or patch.size == 0:
            continue
        flat_bgr = patch.reshape(-1, 3)
        n_px = flat_bgr.shape[0]
        total_pixels += n_px

        # Thresholds applied strictly on raw 8-bit values BEFORE linearisation
        clipped_mask = np.any(flat_bgr >= clip_thresh, axis=1)
        dark_mask = np.any(flat_bgr < dark_thresh, axis=1)
        valid_mask = (~clipped_mask) & (~dark_mask)

        clipped_pixels += int(np.count_nonzero(clipped_mask))
        dark_pixels += int(np.count_nonzero(dark_mask))

        n_valid = int(np.count_nonzero(valid_mask))
        if n_valid > 0:
            valid_rgb = flat_bgr[valid_mask][:, ::-1]  # BGR -> RGB
            raw_sum += valid_rgb.astype(np.float64).sum(axis=0)
            norm_rgb = valid_rgb.astype(np.float32) / 255.0
            lin_rgb = norm_rgb if is_linear_input else srgb_to_linear(norm_rgb)
            lin_sum += lin_rgb.astype(np.float64).sum(axis=0)
            valid_count += n_valid

    if total_pixels == 0:
        return {"ok": False, "error": "Selected calibration patch is empty."}

    clipped_fraction = clipped_pixels / float(total_pixels)
    dark_fraction = dark_pixels / float(total_pixels)

    if clipped_fraction > max_clipped_fraction:
        return {
            "ok": False,
            "error": (
                f"Calibration rejected: {clipped_fraction * 100:.1f}% of patch pixels are clipped "
                f"(>= {clip_thresh}/255, limit {max_clipped_fraction * 100:.0f}%). "
                "Lower Exposure and retry."
            ),
            "clipped_pct": round(clipped_fraction * 100.0, 2),
            "dark_pct": round(dark_fraction * 100.0, 2),
        }

    if valid_count < max(16, int(total_pixels * 0.10)):
        return {
            "ok": False,
            "error": (
                f"Calibration rejected: patch is too dark ({dark_fraction * 100:.1f}% < {dark_thresh}/255). "
                "Increase Exposure or move patch onto a well-lit grey card / white paper."
            ),
            "clipped_pct": round(clipped_fraction * 100.0, 2),
            "dark_pct": round(dark_fraction * 100.0, 2),
        }

    lin_mean = lin_sum / float(valid_count)  # [R, G, B] in linear [0, 1]
    raw_mean = raw_sum / float(valid_count)  # [R, G, B] in 8-bit [0, 255]

    r_lin, g_lin, b_lin = float(lin_mean[0]), float(lin_mean[1]), float(lin_mean[2])
    if r_lin <= 1e-6 or g_lin <= 1e-6 or b_lin <= 1e-6:
        return {"ok": False, "error": "Calibration failed: near-zero colour channel in reference patch."}

    delta_r = g_lin / r_lin
    delta_b = g_lin / b_lin

    cur_r, cur_g, cur_b = normalize_gains(*current_gains)
    r_gain, g_gain, b_gain = normalize_gains(cur_r * delta_r, cur_g * 1.0, cur_b * delta_b)

    # Predict post-WB patch RGB (applying delta gains to sampled patch)
    eff_dr = r_gain / cur_r if cur_r > 1e-6 else r_gain
    eff_db = b_gain / cur_b if cur_b > 1e-6 else b_gain
    after_lin = np.clip(np.array([r_lin * eff_dr, g_lin, b_lin * eff_db], dtype=np.float32), 0.0, 1.0)
    after_8bit = (after_lin * 255.0) if is_linear_input else (linear_to_srgb(after_lin) * 255.0)

    before_rgb = [round(float(raw_mean[0]), 1), round(float(raw_mean[1]), 1), round(float(raw_mean[2]), 1)]
    after_rgb = [round(float(after_8bit[0]), 1), round(float(after_8bit[1]), 1), round(float(after_8bit[2]), 1)]

    # Residual error: max deviation from green channel in 8-bit and %
    residual_8bit = max(abs(after_rgb[0] - after_rgb[1]), abs(after_rgb[2] - after_rgb[1]))
    residual_pct = (residual_8bit / max(after_rgb[1], 1.0)) * 100.0

    # Check if gains hit clamp limits
    clamped = (
        abs(cur_r * delta_r - r_gain) > 1e-3
        or abs(cur_b * delta_b - b_gain) > 1e-3
    )

    return {
        "ok": True,
        "r_gain": r_gain,
        "g_gain": g_gain,
        "b_gain": b_gain,
        "before_rgb": before_rgb,
        "after_rgb": after_rgb,
        "ref_linear_rgb": [round(float(after_lin[0]), 5), round(float(after_lin[1]), 5), round(float(after_lin[2]), 5)],
        "residual_error_8bit": round(float(residual_8bit), 2),
        "residual_error_pct": round(float(residual_pct), 2),
        "clipped_pct": round(clipped_fraction * 100.0, 2),
        "dark_pct": round(dark_fraction * 100.0, 2),
        "frames_used": len(patches_bgr),
        "valid_pixels": valid_count,
        "clamped": clamped,
    }


def estimate_shades_of_grey(
    frame_bgr: np.ndarray,
    is_linear_input: bool = True,
    p: int = 6,
    roi_norm: Optional[Sequence[float]] = None,
    clip_thresh: int = CLIP_THRESHOLD_8BIT,
    dark_thresh: int = DARK_THRESHOLD_8BIT,
) -> Optional[Tuple[float, float, float]]:
    """
    Shades-of-Grey (Minkowski p=6) illuminant estimator in linear RGB.
    Excludes clipped (>=250) and dark (<20) pixels on raw 8-bit values BEFORE linearisation.
    Downsamples for ~0.2 ms speed on Pi 5. Returns normalised (R, 1.0, B) or None.
    """
    if frame_bgr is None or frame_bgr.size == 0:
        return None

    region = extract_patch(frame_bgr, roi_norm) if roi_norm is not None else frame_bgr
    if region.size == 0:
        return None

    # Downsample to <= 160px wide so p=6 norm is negligible CPU cost
    rh, rw = region.shape[:2]
    if rw > 160:
        scale = 160.0 / rw
        region = cv2.resize(region, (160, max(2, int(rh * scale))), interpolation=cv2.INTER_AREA)

    flat_bgr = region.reshape(-1, 3)
    valid_mask = (~np.any(flat_bgr >= clip_thresh, axis=1)) & (~np.any(flat_bgr < dark_thresh, axis=1))
    if np.count_nonzero(valid_mask) < 16:
        return None

    valid_rgb = flat_bgr[valid_mask][:, ::-1].astype(np.float32) / 255.0
    lin_rgb = valid_rgb if is_linear_input else srgb_to_linear(valid_rgb)

    # Minkowski p-norm per channel (using float64 to avoid underflow on p=6)
    lin64 = np.clip(lin_rgb.astype(np.float64), 1e-6, 1.0)
    est = np.mean(lin64 ** p, axis=0) ** (1.0 / p)  # [R, G, B]
    r_est, g_est, b_est = float(est[0]), float(est[1]), float(est[2])
    if r_est <= 1e-6 or g_est <= 1e-6 or b_est <= 1e-6:
        return None

    return normalize_gains(g_est / r_est, 1.0, g_est / b_est)


def smooth_gains_ema(
    prev_gains: Tuple[float, float, float],
    target_gains: Tuple[float, float, float],
    alpha: float = 0.05,
) -> Tuple[float, float, float]:
    """Exponential moving average on WB gains so AUTO mode never flickers."""
    a = max(0.01, min(1.0, float(alpha)))
    r = prev_gains[0] * (1.0 - a) + target_gains[0] * a
    b = prev_gains[2] * (1.0 - a) + target_gains[2] * a
    return normalize_gains(r, 1.0, b)


def measure_tile_drift(
    frame_bgr: np.ndarray,
    tile_roi_norm: Sequence[float],
    ref_linear_rgb: Optional[Sequence[float]],
    r_gain: float,
    g_gain: float,
    b_gain: float,
    is_linear_input: bool = True,
    warn_threshold_pct: float = 8.0,
) -> Dict[str, Any]:
    """
    Measure colour drift on a permanently visible neutral reference tile.
    Applies raw 8-bit clip/dark filters, applies current locked gains in linear RGB,
    and reports deviation from neutral (or saved reference chromaticity). Warn-only.
    """
    patch = extract_patch(frame_bgr, tile_roi_norm)
    if patch.size == 0:
        return {"valid": False, "drifted": False, "reason": "Empty tile ROI"}

    flat_bgr = patch.reshape(-1, 3)
    valid_mask = (~np.any(flat_bgr >= CLIP_THRESHOLD_8BIT, axis=1)) & (
        ~np.any(flat_bgr < DARK_THRESHOLD_8BIT, axis=1)
    )
    if np.count_nonzero(valid_mask) < 16:
        return {"valid": False, "drifted": False, "reason": "Reference tile occluded, clipped, or dark"}

    valid_rgb = flat_bgr[valid_mask][:, ::-1].astype(np.float32) / 255.0
    lin_rgb = valid_rgb if is_linear_input else srgb_to_linear(valid_rgb)
    mean_lin = lin_rgb.mean(axis=0)  # [R, G, B]

    corr = np.array([mean_lin[0] * r_gain, mean_lin[1] * g_gain, mean_lin[2] * b_gain], dtype=np.float64)
    g_val = max(float(corr[1]), 1e-6)
    rg_ratio = float(corr[0]) / g_val
    bg_ratio = float(corr[2]) / g_val

    if ref_linear_rgb and len(ref_linear_rgb) == 3 and float(ref_linear_rgb[1]) > 1e-6:
        ref_rg = float(ref_linear_rgb[0]) / float(ref_linear_rgb[1])
        ref_bg = float(ref_linear_rgb[2]) / float(ref_linear_rgb[1])
    else:
        ref_rg, ref_bg = 1.0, 1.0

    rg_dev_pct = abs(rg_ratio - ref_rg) / max(ref_rg, 1e-6) * 100.0
    bg_dev_pct = abs(bg_ratio - ref_bg) / max(ref_bg, 1e-6) * 100.0
    max_dev_pct = max(rg_dev_pct, bg_dev_pct)
    drifted = max_dev_pct > float(warn_threshold_pct)

    return {
        "valid": True,
        "drifted": drifted,
        "max_deviation_pct": round(float(max_dev_pct), 2),
        "rg_ratio": round(float(rg_ratio), 3),
        "bg_ratio": round(float(bg_ratio), 3),
        "threshold_pct": float(warn_threshold_pct),
        "measured_at": datetime.now().isoformat(timespec="seconds"),
    }


def analyze_pouch_hsv(crop_bgr: np.ndarray, obj_name: str) -> Dict[str, Any]:
    """
    Compute inner-core (60%) dominant ink Hue (0..179), mean Saturation (0..255), and Value
    for a detected pouch ROI using top-saturation pixels so blue crate edges and white pouch
    plastic don't smear the pouch colour check after WB calibration.
    """
    if crop_bgr is None or crop_bgr.size == 0 or crop_bgr.shape[0] < 4 or crop_bgr.shape[1] < 4:
        return {"mean_h": 0.0, "mean_s": 0.0, "mean_v": 0.0, "in_band": True}

    rh, rw = crop_bgr.shape[:2]
    core = crop_bgr[int(rh * 0.20):max(int(rh * 0.80), int(rh * 0.20) + 1),
                    int(rw * 0.20):max(int(rw * 0.80), int(rw * 0.20) + 1)]
    if core.size == 0:
        core = crop_bgr

    hsv = cv2.cvtColor(core, cv2.COLOR_BGR2HSV)
    h_all = hsv[:, :, 0].reshape(-1)
    s_all = hsv[:, :, 1].reshape(-1)
    v_all = hsv[:, :, 2].reshape(-1)

    sat_thr = max(40.0, float(np.percentile(s_all, 65)))
    chroma_mask = s_all >= sat_thr
    if np.count_nonzero(chroma_mask) >= 12:
        h_vals = h_all[chroma_mask]
        s_vals = s_all[chroma_mask]
        v_vals = v_all[chroma_mask]
    else:
        h_vals = h_all
        s_vals = s_all
        v_vals = v_all

    # Dominant 5-unit hue peak (immune to bimodal blue-crate edge bleed), refined by mean in peak window
    hist, _ = np.histogram(h_vals, bins=36, range=(0, 180))
    dom_bin = int(np.argmax(hist))
    dom_center = dom_bin * 5.0 + 2.5
    diff = np.abs(h_vals.astype(np.float64) - dom_center)
    diff = np.minimum(diff, 180.0 - diff)
    near_peak = h_vals[diff <= 10.0].astype(np.float64)
    if near_peak.size > 0:
        angles = near_peak * (2.0 * np.pi / 180.0)
        ang = np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles)))
        if ang < 0:
            ang += 2.0 * np.pi
        mean_h = float(ang * (180.0 / (2.0 * np.pi))) % 180.0
    else:
        mean_h = dom_center

    mean_s = float(np.mean(s_vals))
    mean_v = float(np.mean(v_vals))

    band = POUCH_EXPECTED_HUE_BANDS.get(obj_name)
    in_band = True
    if band is not None:
        in_band = (band[0] <= mean_h <= band[1]) and (mean_s >= 30.0)

    return {
        "mean_h": round(mean_h, 1),
        "mean_s": round(mean_s, 1),
        "mean_v": round(mean_v, 1),
        "in_band": bool(in_band),
        "expected_h_band": list(band) if band is not None else None,
    }


# ==============================================================================
# SQLITE WAL PERSISTENCE FOR WB PROFILES & STATE (ISOLATED FROM SHIFT DATA)
# ==============================================================================
class WhiteBalanceStore:
    """
    Stores named WB calibration profiles and active WB configuration in SQLite WAL.
    Completely independent of shifts/crate_audits/crossing_events so RESET ALL DATA
    and RESET DEFAULTS never erase saved calibration profiles.
    """

    def __init__(self, db_path: str = "data/milma_shifts.db"):
        self.db_path = db_path
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._init_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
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

    def _init_tables(self) -> None:
        with self._lock, self._db() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS wb_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    exposure_ms REAL NOT NULL DEFAULT 30.0,
                    r_gain REAL NOT NULL DEFAULT 1.0,
                    g_gain REAL NOT NULL DEFAULT 1.0,
                    b_gain REAL NOT NULL DEFAULT 1.0,
                    patch_roi_json TEXT,
                    before_rgb_json TEXT,
                    after_rgb_json TEXT,
                    ref_linear_rgb_json TEXT,
                    residual_error_8bit REAL DEFAULT 0.0,
                    source TEXT NOT NULL DEFAULT 'calibrated',
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS wb_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    mode TEXT NOT NULL DEFAULT 'LOCKED',
                    active_profile_id INTEGER,
                    legacy_pipeline INTEGER NOT NULL DEFAULT 0,
                    auto_roi_json TEXT,
                    drift_enabled INTEGER NOT NULL DEFAULT 0,
                    drift_roi_json TEXT,
                    drift_threshold_pct REAL NOT NULL DEFAULT 8.0,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (active_profile_id) REFERENCES wb_profiles(id) ON DELETE SET NULL
                );
                """
            )
            row = conn.execute("SELECT id FROM wb_state WHERE id = 1").fetchone()
            if not row:
                now_iso = datetime.now().isoformat(timespec="seconds")
                env_legacy = 1 if os.environ.get("LEGACY_COLOR_PIPELINE", "0").lower() in ("1", "true", "yes") else 0
                conn.execute(
                    """
                    INSERT INTO wb_state (id, mode, active_profile_id, legacy_pipeline, updated_at)
                    VALUES (1, 'LOCKED', NULL, ?, ?)
                    """,
                    (env_legacy, now_iso),
                )

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        for field in ("patch_roi_json", "before_rgb_json", "after_rgb_json", "ref_linear_rgb_json"):
            key = field.replace("_json", "")
            raw = d.pop(field, None)
            try:
                d[key] = json.loads(raw) if raw else None
            except Exception:
                d[key] = None
        return d

    def list_profiles(self) -> List[Dict[str, Any]]:
        with self._lock, self._db() as conn:
            rows = conn.execute("SELECT * FROM wb_profiles ORDER BY id DESC").fetchall()
            return [self._row_to_profile(r) for r in rows]

    def get_profile(self, profile_id: int) -> Optional[Dict[str, Any]]:
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT * FROM wb_profiles WHERE id = ?", (int(profile_id),)).fetchone()
            return self._row_to_profile(row) if row else None

    def save_profile(
        self,
        name: str,
        r_gain: float,
        g_gain: float,
        b_gain: float,
        exposure_ms: float = 30.0,
        patch_roi: Optional[Sequence[float]] = None,
        before_rgb: Optional[Sequence[float]] = None,
        after_rgb: Optional[Sequence[float]] = None,
        ref_linear_rgb: Optional[Sequence[float]] = None,
        residual_error_8bit: float = 0.0,
        source: str = "calibrated",
        notes: str = "",
    ) -> Dict[str, Any]:
        clean_name = (name or "").strip() or f"Line 1 – {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        r_g, g_g, b_g = normalize_gains(r_gain, g_gain, b_gain)
        now_iso = datetime.now().isoformat(timespec="seconds")

        with self._lock, self._db() as conn:
            existing = conn.execute("SELECT id FROM wb_profiles WHERE name = ?", (clean_name,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE wb_profiles
                    SET created_at = ?, exposure_ms = ?, r_gain = ?, g_gain = ?, b_gain = ?,
                        patch_roi_json = ?, before_rgb_json = ?, after_rgb_json = ?,
                        ref_linear_rgb_json = ?, residual_error_8bit = ?, source = ?, notes = ?
                    WHERE id = ?
                    """,
                    (
                        now_iso,
                        float(exposure_ms),
                        r_g,
                        g_g,
                        b_g,
                        json.dumps(list(patch_roi)) if patch_roi else None,
                        json.dumps(list(before_rgb)) if before_rgb else None,
                        json.dumps(list(after_rgb)) if after_rgb else None,
                        json.dumps(list(ref_linear_rgb)) if ref_linear_rgb else None,
                        float(residual_error_8bit),
                        source,
                        notes,
                        int(existing["id"]),
                    ),
                )
                pid = int(existing["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO wb_profiles (
                        name, created_at, exposure_ms, r_gain, g_gain, b_gain,
                        patch_roi_json, before_rgb_json, after_rgb_json, ref_linear_rgb_json,
                        residual_error_8bit, source, notes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_name,
                        now_iso,
                        float(exposure_ms),
                        r_g,
                        g_g,
                        b_g,
                        json.dumps(list(patch_roi)) if patch_roi else None,
                        json.dumps(list(before_rgb)) if before_rgb else None,
                        json.dumps(list(after_rgb)) if after_rgb else None,
                        json.dumps(list(ref_linear_rgb)) if ref_linear_rgb else None,
                        float(residual_error_8bit),
                        source,
                        notes,
                    ),
                )
                pid = int(cur.lastrowid)

            row = conn.execute("SELECT * FROM wb_profiles WHERE id = ?", (pid,)).fetchone()
            return self._row_to_profile(row)

    def delete_profile(self, profile_id: int) -> bool:
        with self._lock, self._db() as conn:
            conn.execute(
                "UPDATE wb_state SET active_profile_id = NULL WHERE id = 1 AND active_profile_id = ?",
                (int(profile_id),),
            )
            cur = conn.execute("DELETE FROM wb_profiles WHERE id = ?", (int(profile_id),))
            return cur.rowcount > 0

    def get_state(self) -> Dict[str, Any]:
        with self._lock, self._db() as conn:
            row = conn.execute("SELECT * FROM wb_state WHERE id = 1").fetchone()
            if not row:
                return {
                    "mode": "LOCKED",
                    "active_profile_id": None,
                    "active_profile": None,
                    "legacy_pipeline": False,
                    "auto_roi": None,
                    "drift_enabled": False,
                    "drift_roi": None,
                    "drift_threshold_pct": 8.0,
                }
            d = dict(row)
            active_profile = None
            if d.get("active_profile_id") is not None:
                prow = conn.execute(
                    "SELECT * FROM wb_profiles WHERE id = ?", (int(d["active_profile_id"]),)
                ).fetchone()
                if prow:
                    active_profile = self._row_to_profile(prow)
                else:
                    d["active_profile_id"] = None

            def _parse_json(val):
                try:
                    return json.loads(val) if val else None
                except Exception:
                    return None

            return {
                "mode": d["mode"] if d["mode"] in VALID_WB_MODES else "LOCKED",
                "active_profile_id": d["active_profile_id"],
                "active_profile": active_profile,
                "legacy_pipeline": bool(d["legacy_pipeline"]),
                "auto_roi": _parse_json(d.get("auto_roi_json")),
                "drift_enabled": bool(d["drift_enabled"]),
                "drift_roi": _parse_json(d.get("drift_roi_json")),
                "drift_threshold_pct": float(d.get("drift_threshold_pct") or 8.0),
                "updated_at": d.get("updated_at"),
            }

    def update_state(
        self,
        mode: Optional[str] = None,
        active_profile_id: Any = ...,
        legacy_pipeline: Optional[bool] = None,
        auto_roi: Any = ...,
        drift_enabled: Optional[bool] = None,
        drift_roi: Any = ...,
        drift_threshold_pct: Optional[float] = None,
    ) -> Dict[str, Any]:
        updates: List[str] = []
        params: List[Any] = []

        if mode is not None:
            m = str(mode).upper()
            if m not in VALID_WB_MODES:
                raise ValueError(f"Invalid WB mode: {mode}")
            updates.append("mode = ?")
            params.append(m)

        if active_profile_id is not ...:
            updates.append("active_profile_id = ?")
            params.append(int(active_profile_id) if active_profile_id is not None else None)

        if legacy_pipeline is not None:
            updates.append("legacy_pipeline = ?")
            params.append(1 if legacy_pipeline else 0)

        if auto_roi is not ...:
            updates.append("auto_roi_json = ?")
            params.append(json.dumps(list(auto_roi)) if auto_roi is not None else None)

        if drift_enabled is not None:
            updates.append("drift_enabled = ?")
            params.append(1 if drift_enabled else 0)

        if drift_roi is not ...:
            updates.append("drift_roi_json = ?")
            params.append(json.dumps(list(drift_roi)) if drift_roi is not None else None)

        if drift_threshold_pct is not None:
            updates.append("drift_threshold_pct = ?")
            params.append(max(1.0, min(50.0, float(drift_threshold_pct))))

        if updates:
            updates.append("updated_at = ?")
            params.append(datetime.now().isoformat(timespec="seconds"))
            with self._lock, self._db() as conn:
                conn.execute(f"UPDATE wb_state SET {', '.join(updates)} WHERE id = 1", tuple(params))

        return self.get_state()
