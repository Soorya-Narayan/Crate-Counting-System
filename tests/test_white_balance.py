#!/usr/bin/env python3
"""
Unit Tests for Linear-Light White Balance, Calibration, Clipping Rejection & SQLite Persistence
===============================================================================================
Run with: python3 -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest

import numpy as np

from shift_logger import ShiftLogger
from white_balance import (
    ColorPipelineLUT,
    WhiteBalanceStore,
    analyze_pouch_hsv,
    apply_temp_tint_to_gains,
    compute_wb_gains_from_patches,
    estimate_shades_of_grey,
    linear_to_srgb,
    measure_tile_drift,
    normalize_gains,
    smooth_gains_ema,
    srgb_to_linear,
)


def _make_cast_image(
    base_linear_gray: float,
    cast_rgb: tuple,
    is_linear_input: bool,
    shape=(120, 160),
) -> np.ndarray:
    """Create a synthetic BGR uint8 image with a known linear colour cast."""
    lin_rgb = np.zeros((shape[0], shape[1], 3), dtype=np.float32)
    lin_rgb[:, :, 0] = np.clip(base_linear_gray * cast_rgb[0], 0.0, 1.0)
    lin_rgb[:, :, 1] = np.clip(base_linear_gray * cast_rgb[1], 0.0, 1.0)
    lin_rgb[:, :, 2] = np.clip(base_linear_gray * cast_rgb[2], 0.0, 1.0)
    encoded = lin_rgb if is_linear_input else linear_to_srgb(lin_rgb)
    rgb_u8 = np.clip(np.rint(encoded * 255.0), 0, 255).astype(np.uint8)
    return rgb_u8[:, :, ::-1].copy()  # RGB -> BGR


class TestWhiteBalanceEngine(unittest.TestCase):
    def test_synthetic_casts_corrected_to_neutral_linear_input(self):
        """Warm, cool, and green casts on linear Baumer frames correct to neutral within 2/255."""
        lut = ColorPipelineLUT()
        casts = [
            ("warm_tungsten", (1.35, 1.00, 0.72)),
            ("cool_blue_led", (0.76, 1.00, 1.38)),
            ("green_fluorescent", (0.82, 1.15, 0.85)),
        ]
        for label, cast in casts:
            with self.subTest(cast=label):
                img = _make_cast_image(0.45, cast, is_linear_input=True)
                res = compute_wb_gains_from_patches([img] * 5, is_linear_input=True)
                self.assertTrue(res["ok"], msg=res.get("error"))
                self.assertEqual(res["g_gain"], 1.0)
                self.assertLessEqual(res["residual_error_8bit"], 2.0)

                # Verify applying computed gains via LUT (neutral tone) produces neutral BGR
                corrected = lut.apply(
                    img,
                    r_gain=res["r_gain"],
                    g_gain=res["g_gain"],
                    b_gain=res["b_gain"],
                    gamma=1.0,
                    contrast=1.0,
                    brightness=0.0,
                    saturation=1.0,
                    is_linear_input=True,
                )
                mean_bgr = corrected.mean(axis=(0, 1))
                max_diff = max(abs(mean_bgr[2] - mean_bgr[1]), abs(mean_bgr[0] - mean_bgr[1]))
                self.assertLessEqual(max_diff, 2.0, f"{label} residual BGR={mean_bgr}")

    def test_synthetic_casts_corrected_to_neutral_srgb_input(self):
        """Warm & cool casts on sRGB frames convert sRGB->linear->WB->sRGB accurately."""
        lut = ColorPipelineLUT()
        for label, cast in [("warm_srgb", (1.30, 1.00, 0.75)), ("cool_srgb", (0.78, 1.00, 1.32))]:
            with self.subTest(cast=label):
                img = _make_cast_image(0.35, cast, is_linear_input=False)
                res = compute_wb_gains_from_patches([img] * 5, is_linear_input=False)
                self.assertTrue(res["ok"], msg=res.get("error"))
                self.assertEqual(res["g_gain"], 1.0)
                self.assertLessEqual(res["residual_error_8bit"], 2.0)

                corrected = lut.apply(
                    img,
                    r_gain=res["r_gain"],
                    g_gain=res["g_gain"],
                    b_gain=res["b_gain"],
                    gamma=1.0,
                    contrast=1.0,
                    brightness=0.0,
                    saturation=1.0,
                    is_linear_input=False,
                )
                mean_bgr = corrected.mean(axis=(0, 1))
                max_diff = max(abs(mean_bgr[2] - mean_bgr[1]), abs(mean_bgr[0] - mean_bgr[1]))
                self.assertLessEqual(max_diff, 2.5, f"{label} sRGB residual BGR={mean_bgr}")

    def test_tone_matches_legacy_pipeline_at_unity_gains(self):
        """Amendment 1: At unity gains (1,1,1), linear pipeline matches legacy tone/brightness."""
        lut = ColorPipelineLUT()
        ramp = np.tile(np.arange(256, dtype=np.uint8).reshape(1, 256, 1), (4, 1, 3))

        for is_linear in (True, False):
            legacy = lut.apply(
                ramp, 1.0, 1.0, 1.0,
                gamma=0.85, contrast=1.18, brightness=5.0, saturation=1.35,
                is_linear_input=is_linear, legacy_pipeline=True,
            )
            modern = lut.apply(
                ramp, 1.0, 1.0, 1.0,
                gamma=0.85, contrast=1.18, brightness=5.0, saturation=1.35,
                is_linear_input=is_linear, legacy_pipeline=False,
            )
            max_abs = int(np.max(np.abs(modern.astype(np.int16) - legacy.astype(np.int16))))
            self.assertLessEqual(max_abs, 1, f"Tone mismatch for is_linear={is_linear}: max_abs={max_abs}")

    def test_clipped_pixel_rejection_over_5_percent(self):
        """Amendment 3: Rejects calibration when >5% of raw 8-bit pixels have any channel >= 250."""
        patch = np.full((100, 100, 3), 140, dtype=np.uint8)
        # 8% of pixels have R >= 250 (clipped)
        patch[:8, :, 2] = 252
        res = compute_wb_gains_from_patches([patch], is_linear_input=True)
        self.assertFalse(res["ok"])
        self.assertIn("clipped", res["error"].lower())
        self.assertIn("exposure", res["error"].lower())
        self.assertAlmostEqual(res["clipped_pct"], 8.0, places=1)

    def test_clipped_and_dark_pixel_exclusion_under_5_percent(self):
        """Small fraction (<5%) of clipped (>=250) and dark (<20) pixels are excluded cleanly."""
        patch = np.zeros((100, 100, 3), dtype=np.uint8)
        patch[:, :, 0] = 90   # B
        patch[:, :, 1] = 120  # G
        patch[:, :, 2] = 150  # R
        # Inject 3% clipped (B=255) and 10% dark (R=10) outliers
        patch[:3, :, :] = (255, 255, 255)
        patch[3:13, :, :] = (10, 10, 10)

        res = compute_wb_gains_from_patches([patch], is_linear_input=True)
        self.assertTrue(res["ok"], msg=res.get("error"))
        self.assertAlmostEqual(res["r_gain"], 120.0 / 150.0, places=3)
        self.assertAlmostEqual(res["g_gain"], 1.0, places=4)
        self.assertAlmostEqual(res["b_gain"], 120.0 / 90.0, places=3)

    def test_all_dark_patch_rejected(self):
        patch = np.full((50, 50, 3), 12, dtype=np.uint8)
        res = compute_wb_gains_from_patches([patch], is_linear_input=True)
        self.assertFalse(res["ok"])
        self.assertIn("dark", res["error"].lower())

    def test_gain_composition_with_existing_gains(self):
        """Amendment 2: Composing calibration over already-applied gains yields true total gains."""
        # True illuminant cast is R=0.8, G=1.0, B=1.25 -> true gains R=1.25, B=0.80
        # Suppose current gains are R=1.10, B=0.90 -> remaining residual cast is R=0.88, B=1.125
        residual_img = _make_cast_image(0.50, (0.8 * 1.10, 1.0, 1.25 * 0.90), is_linear_input=True)
        res = compute_wb_gains_from_patches(
            [residual_img],
            is_linear_input=True,
            current_gains=(1.10, 1.0, 0.90),
        )
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["r_gain"], 1.25, delta=0.02)
        self.assertAlmostEqual(res["g_gain"], 1.0, places=4)
        self.assertAlmostEqual(res["b_gain"], 0.80, delta=0.02)

    def test_shades_of_grey_and_ema_smoothing(self):
        img = _make_cast_image(0.50, (1.30, 1.00, 0.78), is_linear_input=True)
        est = estimate_shades_of_grey(img, is_linear_input=True, p=6)
        self.assertIsNotNone(est)
        self.assertAlmostEqual(est[0], 1.0 / 1.30, delta=0.03)
        self.assertEqual(est[1], 1.0)
        self.assertAlmostEqual(est[2], 1.0 / 0.78, delta=0.03)

        g = (1.0, 1.0, 1.0)
        g_step1 = smooth_gains_ema(g, est, alpha=0.05)
        self.assertLess(abs(g_step1[0] - 1.0), abs(est[0] - 1.0))
        self.assertEqual(g_step1[1], 1.0)

    def test_drift_monitoring_detects_shift_without_mutating_gains(self):
        neutral_img = _make_cast_image(0.50, (1.0, 1.0, 1.0), is_linear_input=True)
        ok = measure_tile_drift(neutral_img, [0.1, 0.1, 0.4, 0.4], [0.5, 0.5, 0.5], 1.0, 1.0, 1.0)
        self.assertTrue(ok["valid"])
        self.assertFalse(ok["drifted"])

        drifted_img = _make_cast_image(0.50, (1.22, 1.0, 0.85), is_linear_input=True)
        warn = measure_tile_drift(drifted_img, [0.1, 0.1, 0.4, 0.4], [0.5, 0.5, 0.5], 1.0, 1.0, 1.0)
        self.assertTrue(warn["valid"])
        self.assertTrue(warn["drifted"])
        self.assertGreater(warn["max_deviation_pct"], 15.0)

    def test_sqlite_persistence_and_reset_all_data_isolation(self):
        """Amendment 5 & 6: Fresh boot is LOCKED + uncalibrated; profiles survive reboot & ShiftLogger.reset_all_data()."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_milma.db")
            shifts = ShiftLogger(db_path)
            wb = WhiteBalanceStore(db_path)

            # Fresh boot state: LOCKED with no profile
            st = wb.get_state()
            self.assertEqual(st["mode"], "LOCKED")
            self.assertIsNone(st["active_profile"])

            prof = wb.save_profile(
                name="Line 1 - Dairy LED",
                r_gain=1.24,
                g_gain=1.0,
                b_gain=0.88,
                exposure_ms=30.0,
                patch_roi=[0.2, 0.2, 0.4, 0.4],
                before_rgb=[100.0, 124.0, 141.0],
                after_rgb=[124.0, 124.0, 124.0],
                ref_linear_rgb=[0.486, 0.486, 0.486],
                residual_error_8bit=0.2,
            )
            wb.update_state(mode="LOCKED", active_profile_id=prof["id"])

            # Wipe all shift data — WB profile MUST survive untouched!
            shifts.reset_all_data()

            # Simulate reboot by opening a brand new store instance
            wb_reloaded = WhiteBalanceStore(db_path)
            st2 = wb_reloaded.get_state()
            self.assertEqual(st2["mode"], "LOCKED")
            self.assertIsNotNone(st2["active_profile"])
            self.assertEqual(st2["active_profile"]["name"], "Line 1 - Dairy LED")
            self.assertAlmostEqual(st2["active_profile"]["r_gain"], 1.24, places=3)
            self.assertAlmostEqual(st2["active_profile"]["b_gain"], 0.88, places=3)

    def test_temp_tint_normalization(self):
        r, g, b = apply_temp_tint_to_gains(1.0, 1.0, 1.0, temperature=20.0, tint=0.0)
        self.assertEqual(g, 1.0)
        self.assertGreater(r, 1.0)
        self.assertLess(b, 1.0)

    def test_pouch_hsv_analysis(self):
        # Pure orange BGR ~(20, 130, 240)
        orange = np.full((60, 60, 3), (20, 130, 240), dtype=np.uint8)
        chk = analyze_pouch_hsv(orange, "pouch_orange")
        self.assertTrue(chk["in_band"], msg=chk)


if __name__ == "__main__":
    unittest.main()
