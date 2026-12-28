#!/usr/bin/env python3
"""
Unit tests for Background Dataset Frame Collector (dataset_collector.py).
"""

import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dataset_collector import DatasetFrameCollector, format_yolo_labels


class TestDatasetCollector(unittest.TestCase):
    def test_yolo_label_formatting(self):
        items = [
            {"obj_name": "crate", "bbox": (100, 200, 500, 600)},
            {"obj_name": "pouch_orange", "bbox": (150, 250, 250, 350)},
            {"obj_name": "unknown_class", "bbox": (10, 10, 50, 50)},
        ]
        txt = format_yolo_labels(items, frame_w=1000, frame_h=1000)
        lines = txt.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "0 0.300000 0.400000 0.400000 0.400000")
        self.assertEqual(lines[1], "3 0.200000 0.300000 0.100000 0.100000")

    def test_capture_auto_stops_at_target_and_cleanup_deletes_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "dataset_capture")
            col = DatasetFrameCollector(output_dir=out_dir)

            frame = np.full((240, 320, 3), (40, 80, 120), dtype=np.uint8)
            items = [{"obj_name": "pouch_green", "bbox": (20, 30, 80, 90)}]

            # Inactive -> does not capture
            self.assertFalse(col.maybe_enqueue(frame, items, now_mono=1.0))

            # Start with target=2, interval=1.0s
            col.start(target_count=2, min_interval_s=1.0)
            self.assertTrue(col.maybe_enqueue(frame, items, now_mono=10.0, meta={"pouch_count": 22}))
            # Within min_interval -> rate-limited
            self.assertFalse(col.maybe_enqueue(frame, items, now_mono=10.5))
            # Second frame hits target -> auto-stops
            self.assertTrue(col.maybe_enqueue(frame, items, now_mono=11.5, meta={"pouch_count": 21}))
            self.assertFalse(col.maybe_enqueue(frame, items, now_mono=15.0))

            col.flush(timeout_s=5.0)
            st = col.get_status()
            self.assertFalse(st["active"])
            self.assertEqual(st["captured"], 2)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "classes.txt")))
            self.assertEqual(len(os.listdir(os.path.join(out_dir, "images"))), 2)
            self.assertEqual(len(os.listdir(os.path.join(out_dir, "labels"))), 2)

            # Cleanup deletes folder completely and frees disk space
            res = col.cleanup()
            self.assertTrue(res["ok"])
            self.assertFalse(os.path.exists(out_dir))
            self.assertEqual(col.get_status()["captured"], 0)
            self.assertEqual(col.get_status()["disk_mb"], 0.0)


if __name__ == "__main__":
    unittest.main()
