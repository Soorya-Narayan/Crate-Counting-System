#!/usr/bin/env python3
"""
Hailo-8L 13 TOPS NPU Inference Engine for Raspberry Pi 5 AI HAT+
================================================================
Client: Milma Kottayam Dairy | Goose Industrial Solutions

Drop-in YOLO detector compatible with app.py's ByteTrack counting pipeline.
When `milma_best.hef` is present on a Raspberry Pi 5 with the Hailo-8L AI HAT+,
this module offloads 100% of neural network inference to the 13 TOPS NPU (~58 FPS)
and feeds detections into Ultralytics' BYTETracker.
"""

import logging
import os
import threading
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger("HailoDetector")

MILMA_DEFAULT_NAMES: Dict[int, str] = {
    0: "crate",
    1: "empty_tray",
    2: "pouch_green",
    3: "pouch_orange",
    4: "pouch_purple",
}


def is_hailo_available() -> bool:
    """Return True if HailoRT Python API is installed and a Hailo PCIe device exists."""
    try:
        import hailo_platform  # noqa: F401
        return os.path.exists("/dev/hailo0")
    except Exception:
        return False


class _Detections:
    """Subscriptable detection container compatible with Ultralytics 8.4 BYTETracker."""
    def __init__(self, xyxy: np.ndarray, xywh: np.ndarray, conf: np.ndarray, cls: np.ndarray):
        self.xyxy = xyxy
        self.xywh = xywh
        self.conf = conf
        self.cls = cls

    def __len__(self) -> int:
        return len(self.conf)

    def __getitem__(self, idx):
        return _Detections(self.xyxy[idx], self.xywh[idx], self.conf[idx], self.cls[idx])


class _BoxProxy:
    """Minimal Ultralytics-compatible single box proxy for app.py."""
    def __init__(self, xyxy: np.ndarray, cls_id: int, conf: float):
        self.xyxy = [xyxy]
        self.cls = [cls_id]
        self.conf = [conf]


class _BoxesCollection:
    """Minimal Ultralytics-compatible boxes collection (supports iteration & .id)."""
    def __init__(self, xyxy: np.ndarray, cls_ids: np.ndarray, confs: np.ndarray, track_ids: Optional[np.ndarray]):
        self._xyxy = xyxy
        self._cls = cls_ids
        self._conf = confs
        self.id = [SimpleNamespace(item=lambda v=int(t): v) for t in track_ids] if track_ids is not None else None

    def __len__(self) -> int:
        return len(self._xyxy)

    def __iter__(self):
        for i in range(len(self._xyxy)):
            yield _BoxProxy(self._xyxy[i], int(self._cls[i]), float(self._conf[i]))


class HailoYOLODetector:
    """
    Runs a compiled YOLOv8 `.hef` model on the Raspberry Pi AI HAT+ (Hailo-8L)
    and exposes `.names` and `.track(...)` with the exact contract expected by app.py.
    """

    def __init__(self, hef_path: str, names: Optional[Dict[int, str]] = None):
        from hailo_platform import (
            ConfigureParams,
            FormatType,
            HEF,
            HailoStreamInterface,
            InferVStreams,
            InputVStreamParams,
            OutputVStreamParams,
            VDevice,
        )

        self.hef_path = hef_path
        self.names = names or dict(MILMA_DEFAULT_NAMES)
        self._lock = threading.Lock()
        self._closed = False

        self.hef = HEF(hef_path)
        self.vdevice = VDevice()
        configure_params = ConfigureParams.create_from_hef(
            hef=self.hef, interface=HailoStreamInterface.PCIe
        )
        self.network_group = self.vdevice.configure(self.hef, configure_params)[0]
        self.network_group_params = self.network_group.create_params()

        self.input_vstream_info = self.hef.get_input_vstream_infos()[0]
        self.output_vstream_infos = self.hef.get_output_vstream_infos()
        self.input_height, self.input_width, _ = self.input_vstream_info.shape

        self.input_vstreams_params = InputVStreamParams.make(
            self.network_group, format_type=FormatType.UINT8
        )
        self.output_vstreams_params = OutputVStreamParams.make(
            self.network_group, format_type=FormatType.FLOAT32
        )

        self._ng_ctx = self.network_group.activate(self.network_group_params)
        self._ng_ctx.__enter__()
        try:
            self._infer_ctx = InferVStreams(
                self.network_group, self.input_vstreams_params, self.output_vstreams_params
            )
            self._pipeline = self._infer_ctx.__enter__()
        except Exception:
            try:
                self._ng_ctx.__exit__(None, None, None)
            except Exception:
                pass
            raise

        # Initialize ByteTrack tracker (reuses Ultralytics' proven BYTETracker)
        self._tracker = self._init_bytetracker()
        logger.info(
            f"✓ Hailo-8L NPU ready: {hef_path} ({self.input_width}x{self.input_height}, "
            f"{len(self.output_vstream_infos)} output stream(s))"
        )

    @staticmethod
    def _init_bytetracker():
        try:
            from ultralytics.trackers.byte_tracker import BYTETracker

            args = SimpleNamespace(
                tracker_type="bytetrack",
                track_high_thresh=0.35,
                track_low_thresh=0.10,
                new_track_thresh=0.38,
                track_buffer=30,
                match_thresh=0.80,
                fuse_score=True,
            )
            try:
                return BYTETracker(args, frame_rate=30)
            except TypeError:
                return BYTETracker(args)
        except Exception as e:
            logger.warning(f"BYTETracker unavailable ({e}); falling back to stateless detection IDs.")
            return None

    def _letterbox(self, bgr: np.ndarray) -> Tuple[np.ndarray, float, Tuple[int, int]]:
        h, w = bgr.shape[:2]
        scale = min(self.input_width / w, self.input_height / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        canvas = np.full((self.input_height, self.input_width, 3), 114, dtype=np.uint8)
        pad_x = (self.input_width - nw) // 2
        pad_y = (self.input_height - nh) // 2
        canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = rgb
        return canvas, scale, (pad_x, pad_y)

    def _parse_hailo_outputs(
        self,
        raw_outputs: Dict[str, np.ndarray],
        orig_h: int,
        orig_w: int,
        scale: float,
        pad: Tuple[int, int],
        conf_thresh: float,
        iou_thresh: float,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        pad_x, pad_y = pad
        boxes_list: List[List[float]] = []
        scores_list: List[float] = []
        cls_list: List[int] = []

        first_out = next(iter(raw_outputs.values()))

        # Case 1: Hailo on-chip NMS postprocess output (list/array per class: [ymin, xmin, ymax, xmax, score])
        if isinstance(first_out, list):
            per_class = first_out[0] if (len(first_out) == 1 and isinstance(first_out[0], list)) else first_out
            for cls_id, dets in enumerate(per_class):
                if dets is None or len(dets) == 0:
                    continue
                arr = np.asarray(dets, dtype=np.float32)
                if arr.ndim != 2 or arr.shape[1] < 5:
                    continue
                for row in arr:
                    score = float(row[4])
                    if score < conf_thresh:
                        continue
                    # Hailo NMS outputs normalized [ymin, xmin, ymax, xmax] in letterbox space
                    y1 = (float(row[0]) * self.input_height - pad_y) / scale
                    x1 = (float(row[1]) * self.input_width - pad_x) / scale
                    y2 = (float(row[2]) * self.input_height - pad_y) / scale
                    x2 = (float(row[3]) * self.input_width - pad_x) / scale
                    boxes_list.append([
                        max(0.0, min(orig_w, x1)),
                        max(0.0, min(orig_h, y1)),
                        max(0.0, min(orig_w, x2)),
                        max(0.0, min(orig_h, y2)),
                    ])
                    scores_list.append(score)
                    cls_list.append(cls_id)

        # Case 2: Raw YOLOv8 tensor [1, 4+num_classes, N] or [1, N, 4+num_classes]
        elif isinstance(first_out, np.ndarray):
            arr = np.squeeze(first_out, axis=0) if first_out.ndim == 3 else first_out
            if arr.ndim == 2:
                if arr.shape[0] < arr.shape[1]:
                    arr = arr.T  # -> [N, 4 + C]
                if arr.shape[1] >= 5:
                    cls_scores = arr[:, 4:]
                    cls_ids = np.argmax(cls_scores, axis=1)
                    confs = cls_scores[np.arange(len(arr)), cls_ids]
                    keep = confs >= conf_thresh
                    arr = arr[keep]
                    cls_ids = cls_ids[keep]
                    confs = confs[keep]
                    if len(arr) > 0:
                        cx, cy, bw, bh = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
                        x1 = ((cx - bw / 2.0) - pad_x) / scale
                        y1 = ((cy - bh / 2.0) - pad_y) / scale
                        x2 = ((cx + bw / 2.0) - pad_x) / scale
                        y2 = ((cy + bh / 2.0) - pad_y) / scale
                        xywh_cv = np.stack([x1, y1, x2 - x1, y2 - y1], axis=1).tolist()
                        indices = cv2.dnn.NMSBoxes(xywh_cv, confs.tolist(), conf_thresh, iou_thresh)
                        if len(indices) > 0:
                            for idx in np.asarray(indices).flatten():
                                boxes_list.append([
                                    float(max(0.0, min(orig_w, x1[idx]))),
                                    float(max(0.0, min(orig_h, y1[idx]))),
                                    float(max(0.0, min(orig_w, x2[idx]))),
                                    float(max(0.0, min(orig_h, y2[idx]))),
                                ])
                                scores_list.append(float(confs[idx]))
                                cls_list.append(int(cls_ids[idx]))

        if not boxes_list:
            return (
                np.empty((0, 4), dtype=np.float32),
                np.empty((0,), dtype=np.int32),
                np.empty((0,), dtype=np.float32),
            )

        return (
            np.asarray(boxes_list, dtype=np.float32),
            np.asarray(cls_list, dtype=np.int32),
            np.asarray(scores_list, dtype=np.float32),
        )

    def predict_raw(self, frame: np.ndarray, conf: float = 0.38, iou: float = 0.45):
        h, w = frame.shape[:2]
        inp_rgb, scale, pad = self._letterbox(frame)
        inp_batch = np.expand_dims(inp_rgb, axis=0)
        with self._lock:
            if self._closed:
                return (
                    np.empty((0, 4), dtype=np.float32),
                    np.empty((0,), dtype=np.int32),
                    np.empty((0,), dtype=np.float32),
                )
            raw_outputs = self._pipeline.infer({self.input_vstream_info.name: inp_batch})
        return self._parse_hailo_outputs(raw_outputs, h, w, scale, pad, conf, iou)

    def track(
        self,
        frame: np.ndarray,
        tracker: str = "bytetrack.yaml",
        persist: bool = True,
        imgsz: int = 640,
        conf: float = 0.38,
        iou: float = 0.45,
        verbose: bool = False,
    ):
        """Ultralytics-compatible .track() returning [SimpleNamespace(boxes=...)]."""
        xyxy, cls_ids, confs = self.predict_raw(frame, conf=conf, iou=iou)
        if len(xyxy) == 0:
            if self._tracker is not None:
                try:
                    empty = _Detections(
                        np.empty((0, 4), dtype=np.float32),
                        np.empty((0, 4), dtype=np.float32),
                        np.empty((0,), dtype=np.float32),
                        np.empty((0,), dtype=np.float32),
                    )
                    self._tracker.update(empty, frame)
                except Exception:
                    pass
            return [SimpleNamespace(boxes=None)]

        track_ids = None
        if self._tracker is not None:
            try:
                xywh = np.empty_like(xyxy)
                xywh[:, 0] = (xyxy[:, 0] + xyxy[:, 2]) / 2.0
                xywh[:, 1] = (xyxy[:, 1] + xyxy[:, 3]) / 2.0
                xywh[:, 2] = xyxy[:, 2] - xyxy[:, 0]
                xywh[:, 3] = xyxy[:, 3] - xyxy[:, 1]
                det_obj = _Detections(xyxy, xywh, confs, cls_ids.astype(np.float32))
                tracks = self._tracker.update(det_obj, frame)
                if tracks is not None and len(tracks) > 0:
                    xyxy = tracks[:, :4].astype(np.float32)
                    track_ids = tracks[:, 4].astype(np.int32)
                    confs = tracks[:, 5].astype(np.float32)
                    cls_ids = tracks[:, 6].astype(np.int32)
                else:
                    return [SimpleNamespace(boxes=None)]
            except Exception as e:
                logger.warning(f"ByteTrack update fallback: {e}")

        return [SimpleNamespace(boxes=_BoxesCollection(xyxy, cls_ids, confs, track_ids))]

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._infer_ctx.__exit__(None, None, None)
            except Exception:
                pass
            try:
                self._ng_ctx.__exit__(None, None, None)
            except Exception:
                pass

