#!/usr/bin/env python3
"""
Zero-Impact Background Dataset Frame Collector (YOLO Pre-Labeled)
==================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Captures clean (un-annotated, WB-corrected) conveyor crate frames plus matching
YOLO-format `.txt` pre-labels on a low-priority background thread so live crate
counting, FPS, and SQLite persistence experience zero disruption.

Auto-stops once `target_count` (default 250) frames are captured, and provides a
one-call cleanup method to wipe `data/dataset_capture/` after fine-tuning.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import shutil
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import cv2
import numpy as np

logger = logging.getLogger("DatasetCollector")

DEFAULT_CAPTURE_DIR = os.environ.get("VISION_DATASET_CAPTURE_DIR", "data/dataset_capture")

YOLO_CLASS_TO_ID: Dict[str, int] = {
    "crate": 0,
    "empty_tray": 1,
    "pouch_green": 2,
    "pouch_orange": 3,
    "pouch_purple": 4,
}


def format_yolo_labels(
    items: Sequence[Dict[str, Any]],
    frame_w: int,
    frame_h: int,
) -> str:
    """Convert tracked detection dicts into YOLO normalized `cls cx cy w h` lines."""
    if frame_w <= 0 or frame_h <= 0:
        return ""
    lines: List[str] = []
    fw = float(frame_w)
    fh = float(frame_h)
    for it in items:
        cls_id = YOLO_CLASS_TO_ID.get(str(it.get("obj_name", "")))
        if cls_id is None:
            continue
        bbox = it.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        x1 = max(0.0, min(fw, float(bbox[0])))
        y1 = max(0.0, min(fh, float(bbox[1])))
        x2 = max(0.0, min(fw, float(bbox[2])))
        y2 = max(0.0, min(fh, float(bbox[3])))
        bw = x2 - x1
        bh = y2 - y1
        if bw <= 1.0 or bh <= 1.0:
            continue
        cx = (x1 + x2) * 0.5 / fw
        cy = (y1 + y2) * 0.5 / fh
        lines.append(f"{cls_id} {cx:.6f} {cy:.6f} {bw / fw:.6f} {bh / fh:.6f}")
    return "\n".join(lines) + ("\n" if lines else "")


class DatasetFrameCollector:
    """
    Bounded, non-blocking background writer for clean conveyor training frames.
    Never blocks the video capture thread: if the disk queue is full, frames are
    silently skipped until the background writer catches up.
    """

    def __init__(
        self,
        output_dir: str = DEFAULT_CAPTURE_DIR,
        jpeg_quality: int = 95,
        queue_maxsize: int = 4,
    ) -> None:
        self.output_dir = output_dir
        self.jpeg_quality = int(jpeg_quality)
        self._lock = threading.Lock()
        self._active = False
        self._target_count = 250
        self._captured_count = 0
        self._queued_count = 0
        self._min_interval_s = 2.0
        self._last_capture_mono = 0.0
        self._started_at: Optional[str] = None
        self._finished_at: Optional[str] = None
        self._stop_event = threading.Event()
        self._q: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue(maxsize=max(1, int(queue_maxsize)))
        self._worker = threading.Thread(target=self._run_writer, name="dataset-collector", daemon=True)
        self._worker.start()

    def _dir_size_bytes(self) -> int:
        if not self.output_dir or not os.path.isdir(self.output_dir):
            return 0
        total = 0
        for root, _, files in os.walk(self.output_dir):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
        return total

    def _existing_image_count(self) -> int:
        img_dir = os.path.join(self.output_dir, "images")
        if not os.path.isdir(img_dir):
            return 0
        try:
            return sum(1 for fn in os.listdir(img_dir) if fn.lower().endswith((".jpg", ".jpeg")))
        except OSError:
            return 0

    def start(self, target_count: int = 250, min_interval_s: float = 2.0) -> Dict[str, Any]:
        target = max(1, min(1000, int(target_count)))
        interval = max(0.1, min(60.0, float(min_interval_s)))
        os.makedirs(os.path.join(self.output_dir, "images"), exist_ok=True)
        os.makedirs(os.path.join(self.output_dir, "labels"), exist_ok=True)
        classes_path = os.path.join(self.output_dir, "classes.txt")
        with open(classes_path, "w", encoding="utf-8") as f:
            for name, _ in sorted(YOLO_CLASS_TO_ID.items(), key=lambda kv: kv[1]):
                f.write(f"{name}\n")

        existing = self._existing_image_count()
        with self._lock:
            self._target_count = target
            self._min_interval_s = interval
            self._captured_count = existing
            self._queued_count = existing
            self._started_at = datetime.now().isoformat(timespec="seconds")
            self._finished_at = None
            self._last_capture_mono = 0.0
            self._active = existing < target
            if not self._active:
                self._finished_at = self._started_at
        logger.info(
            f"Dataset capture started: target={target}, existing={existing}, "
            f"min_interval={interval:.1f}s -> {self.output_dir}"
        )
        return self.get_status()

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self._active = False
            self._finished_at = datetime.now().isoformat(timespec="seconds")
        logger.info(f"Dataset capture stopped ({self._captured_count} frames saved).")
        return self.get_status()

    def maybe_enqueue(
        self,
        clean_frame_bgr: np.ndarray,
        items: Sequence[Dict[str, Any]],
        now_mono: Optional[float] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Called from video thread ONLY when a crate is cleanly in view or crosses.
        Non-blocking O(1) fast path when inactive or rate-limited.
        """
        ts_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if not self._active:
                return False
            if self._queued_count >= self._target_count:
                self._active = False
                self._finished_at = datetime.now().isoformat(timespec="seconds")
                return False
            if self._last_capture_mono > 0.0 and (ts_mono - self._last_capture_mono) < self._min_interval_s:
                return False
            seq = self._queued_count + 1
            self._queued_count = seq
            self._last_capture_mono = ts_mono
            if self._queued_count >= self._target_count:
                self._active = False

        h, w = clean_frame_bgr.shape[:2]
        yolo_txt = format_yolo_labels(items, w, h)
        job = {
            "seq": seq,
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3],
            "frame": clean_frame_bgr.copy(),
            "labels": yolo_txt,
            "meta": dict(meta or {}),
        }
        try:
            self._q.put_nowait(job)
            return True
        except queue.Full:
            # Roll back queued_count if writer queue is momentarily full
            with self._lock:
                self._queued_count = max(self._captured_count, self._queued_count - 1)
                if self._queued_count < self._target_count:
                    self._active = True
            return False

    def _run_writer(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if job is None:
                self._q.task_done()
                break
            try:
                img_dir = os.path.join(self.output_dir, "images")
                lbl_dir = os.path.join(self.output_dir, "labels")
                os.makedirs(img_dir, exist_ok=True)
                os.makedirs(lbl_dir, exist_ok=True)

                stem = f"kottayam_{job['seq']:04d}_{job['timestamp']}"
                img_path = os.path.join(img_dir, f"{stem}.jpg")
                lbl_path = os.path.join(lbl_dir, f"{stem}.txt")

                cv2.imwrite(
                    img_path,
                    job["frame"],
                    [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality],
                )
                with open(lbl_path, "w", encoding="utf-8") as f:
                    f.write(job["labels"])

                meta_path = os.path.join(self.output_dir, "manifest.jsonl")
                with open(meta_path, "a", encoding="utf-8") as mf:
                    mf.write(json.dumps({"stem": stem, **job["meta"]}) + "\n")

                with self._lock:
                    self._captured_count += 1
                    if self._captured_count >= self._target_count:
                        self._active = False
                        self._finished_at = datetime.now().isoformat(timespec="seconds")
                        logger.info(
                            f"Dataset capture complete: {self._captured_count}/{self._target_count} "
                            f"frames saved to {self.output_dir}"
                        )
            except Exception as e:
                logger.warning(f"Dataset frame write failed: {e}")
            finally:
                self._q.task_done()

    def flush(self, timeout_s: float = 5.0) -> None:
        deadline = time.monotonic() + timeout_s
        while self._q.unfinished_tasks > 0 and time.monotonic() < deadline:
            time.sleep(0.05)

    def cleanup(self) -> Dict[str, Any]:
        """Stop capturing, drain queue, and completely delete `data/dataset_capture/` to free disk space."""
        self.stop()
        self.flush(timeout_s=3.0)
        freed_bytes = self._dir_size_bytes()
        if self.output_dir and os.path.isdir(self.output_dir):
            shutil.rmtree(self.output_dir, ignore_errors=True)
        with self._lock:
            self._captured_count = 0
            self._queued_count = 0
            self._active = False
        logger.info(f"Cleaned up {self.output_dir} (freed {freed_bytes / (1024 * 1024):.2f} MB).")
        return {
            "ok": True,
            "freed_mb": round(freed_bytes / (1024 * 1024), 2),
            "status": self.get_status(),
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            active = self._active
            captured = self._captured_count
            target = self._target_count
            started_at = self._started_at
            finished_at = self._finished_at
            interval = self._min_interval_s
        return {
            "active": active,
            "captured": captured,
            "target": target,
            "min_interval_s": interval,
            "disk_mb": round(self._dir_size_bytes() / (1024 * 1024), 2),
            "started_at": started_at,
            "finished_at": finished_at,
        }
