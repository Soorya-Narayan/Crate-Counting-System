#!/usr/bin/env python3
"""
Pure Per-Crate Pouch Counting, Assignment, Mode Voting & Tripwire Crossing Engine
=================================================================================
Developed by: Goose Industrial Solutions Pvt Ltd | Powered by MEXai
Client: Milma Kottayam Dairy

Zero Flask, OpenCV drawing, or module-global state — 100% deterministic & unit-testable.
"""

from __future__ import annotations

import math
from collections import Counter, OrderedDict, deque
from typing import Any, Deque, Dict, List, Optional, Sequence, Set, Tuple

DEFAULT_EXPECTED_POUCHES = 22
DEFAULT_MARGIN_RATIO = 0.02
DEFAULT_HISTORY_MAXLEN = 15
DEFAULT_MIN_CONFIDENT_FRAMES = 3
DEFAULT_PRUNE_AFTER_S = 60.0
DEFAULT_ID_SWITCH_DEDUP_WINDOW_S = 2.0
DEFAULT_ID_SWITCH_IOU_THRESHOLD = 0.5
DEFAULT_RECENT_COUNTED_MAXLEN = 32
POUCH_COLOR_CLASSES: Tuple[str, ...] = ("pouch_green", "pouch_orange", "pouch_purple")
DEFAULT_COLOR_CONSENSUS_MIN_POUCHES = 3
DEFAULT_COLOR_CONSENSUS_RATIO = 0.60
DEFAULT_CONFIRM_FRAMES = 2
DEFAULT_EDGE_MARGIN_RATIO = 0.04


def bbox_iou(
    box_a: Sequence[float],
    box_b: Sequence[float],
) -> float:
    """Compute Intersection-over-Union (IoU) between two [x1, y1, x2, y2] boxes."""
    ax1, ay1, ax2, ay2 = float(box_a[0]), float(box_a[1]), float(box_a[2]), float(box_a[3])
    bx1, by1, bx2, by2 = float(box_b[0]), float(box_b[1]), float(box_b[2]), float(box_b[3])
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return (inter / union) if union > 0.0 else 0.0


def classify_crate_fill(
    pouch_count: int,
    expected: int = DEFAULT_EXPECTED_POUCHES,
    pouches_counted: Optional[bool] = True,
) -> str:
    """
    Canonical crate fill classification shared by live verdicts and SQLite audits.
    Every count >= 0 maps deterministically:
      pouches_counted is False -> NOT_COUNTED
      0                        -> EMPTY
      1..expected-1            -> UNDERFILLED
      expected                 -> FILLED
      > expected               -> OVERFILLED
    """
    if pouches_counted is False:
        return "NOT_COUNTED"
    count = int(pouch_count)
    exp = max(1, int(expected))
    if count <= 0:
        return "EMPTY"
    if count < exp:
        return "UNDERFILLED"
    if count == exp:
        return "FILLED"
    return "OVERFILLED"


def format_crate_verdict(
    pouch_count: int,
    expected: int = DEFAULT_EXPECTED_POUCHES,
    crate_code: Optional[str] = None,
    low_confidence: bool = False,
    pouches_counted: Optional[bool] = True,
) -> Tuple[str, str]:
    """
    Format a consistent industrial audit badge label and CSS class for any pouch count.
    Returns: (status_text, css_class)
    """
    fill_status = classify_crate_fill(pouch_count, expected, pouches_counted=pouches_counted)
    prefix = f"{crate_code} · " if crate_code else ""
    if fill_status == "NOT_COUNTED":
        return f"{prefix}NOT COUNTED", "badge-warn"

    suffix = " [LOW CONF]" if low_confidence else ""

    if fill_status == "FILLED":
        return f"{prefix}PASSED {pouch_count}/{expected}{suffix}", "badge-pass"
    if fill_status == "UNDERFILLED":
        return f"{prefix}UNDERFILLED {pouch_count}/{expected}{suffix}", "badge-fail"
    if fill_status == "OVERFILLED":
        return f"{prefix}OVERFILLED {pouch_count}/{expected}{suffix}", "badge-fail"
    return f"{prefix}EMPTY {pouch_count}/{expected}{suffix}", "badge-warn"


def _bbox_intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    ix1 = max(float(a[0]), float(b[0]))
    iy1 = max(float(a[1]), float(b[1]))
    ix2 = min(float(a[2]), float(b[2]))
    iy2 = min(float(a[3]), float(b[3]))
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return (ix2 - ix1) * (iy2 - iy1)


def assign_pouches_to_crates(
    pouch_items: Sequence[Dict[str, Any]],
    crate_items: Sequence[Dict[str, Any]],
    margin_ratio: float = DEFAULT_MARGIN_RATIO,
) -> Tuple[Dict[int, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """
    Assign each detected pouch to AT MOST ONE crate.

    A crate is a candidate if the pouch centre lies inside the crate bounding box
    expanded by `margin_ratio` (default 2%). When multiple crates contain the pouch
    centre (e.g. touching crates), the pouch is assigned strictly to the single crate
    with the largest bounding-box intersection area with the pouch box (tie-breaker:
    nearest crate centre). Unassigned pouches are returned as `loose_pouches`.

    Returns:
      - crate_assignments: mapping crate index (0..len(crate_items)-1) -> list of assigned pouches
      - loose_pouches: list of pouches not inside any crate
    """
    assignments: Dict[int, List[Dict[str, Any]]] = {i: [] for i in range(len(crate_items))}
    loose: List[Dict[str, Any]] = []

    if not pouch_items:
        return assignments, loose
    if not crate_items:
        return assignments, list(pouch_items)

    # Precompute expanded crate boxes and centres
    expanded_crates: List[Tuple[int, Sequence[float], Tuple[float, float], Tuple[float, float, float, float]]] = []
    for idx, crate in enumerate(crate_items):
        bx1, by1, bx2, by2 = [float(v) for v in crate["bbox"]]
        mx = (bx2 - bx1) * float(margin_ratio)
        my = (by2 - by1) * float(margin_ratio)
        ccx, ccy = crate.get("center", ((bx1 + bx2) * 0.5, (by1 + by2) * 0.5))
        expanded_crates.append((idx, (bx1, by1, bx2, by2), (float(ccx), float(ccy)), (bx1 - mx, by1 - my, bx2 + mx, by2 + my)))

    for pouch in pouch_items:
        pbbox = pouch["bbox"]
        px, py = pouch.get("center", ((pbbox[0] + pbbox[2]) * 0.5, (pbbox[1] + pbbox[3]) * 0.5))
        px, py = float(px), float(py)

        best_idx: Optional[int] = None
        best_key: Optional[Tuple[float, float, int]] = None

        for idx, cbbox, (ccx, ccy), (ex1, ey1, ex2, ey2) in expanded_crates:
            if ex1 <= px <= ex2 and ey1 <= py <= ey2:
                overlap = _bbox_intersection_area(pbbox, cbbox)
                dist = math.hypot(px - ccx, py - ccy)
                # Higher overlap wins; tie-breaker: smaller centre distance, then lower index
                key = (overlap, -dist, -idx)
                if best_key is None or key > best_key:
                    best_key = key
                    best_idx = idx

        if best_idx is not None:
            assignments[best_idx].append(pouch)
        else:
            loose.append(pouch)

    return assignments, loose


def resolve_crate_majority_color(
    pouches_in_crate: Sequence[Dict[str, Any]],
    min_pouches: int = DEFAULT_COLOR_CONSENSUS_MIN_POUCHES,
    majority_ratio: float = DEFAULT_COLOR_CONSENSUS_RATIO,
) -> Optional[str]:
    """
    Determine the dominant pouch SKU colour class for a single crate.

    Returns the winning colour class ('pouch_green', 'pouch_orange', or 'pouch_purple')
    only when:
      - At least `min_pouches` coloured pouches are assigned to the crate, AND
      - The top class accounts for >= `majority_ratio` (default 60%) of those pouches
        (ties broken by summed detection confidence).

    Returns None for genuinely mixed crates (e.g. 50/50) or crates with too few pouches.
    """
    counts: Dict[str, int] = {}
    conf_sums: Dict[str, float] = {}
    total = 0
    for p in pouches_in_crate:
        cls_name = p.get("obj_name")
        if cls_name in POUCH_COLOR_CLASSES:
            counts[cls_name] = counts.get(cls_name, 0) + 1
            conf_sums[cls_name] = conf_sums.get(cls_name, 0.0) + float(p.get("conf", 0.0))
            total += 1

    if total < max(1, int(min_pouches)):
        return None

    winner = max(counts.keys(), key=lambda c: (counts[c], conf_sums.get(c, 0.0)))
    if (counts[winner] / float(total)) >= float(majority_ratio):
        return winner
    return None


def apply_crate_color_consensus(
    pouches_in_crate: Sequence[Dict[str, Any]],
    min_pouches: int = DEFAULT_COLOR_CONSENSUS_MIN_POUCHES,
    majority_ratio: float = DEFAULT_COLOR_CONSENSUS_RATIO,
) -> Optional[str]:
    """
    Snap minority misclassified pouches inside a single-SKU crate (e.g. white-side-up
    or shadowed pouches) to the crate's dominant colour class in-place.

    Preserves each relabeled pouch's original model class in `raw_obj_name`.
    Returns the consensus class if applied, or None if no consensus was reached.
    """
    dominant = resolve_crate_majority_color(
        pouches_in_crate,
        min_pouches=min_pouches,
        majority_ratio=majority_ratio,
    )
    if dominant is None:
        return None

    for p in pouches_in_crate:
        orig = p.get("obj_name")
        if orig in POUCH_COLOR_CLASSES and orig != dominant:
            p.setdefault("raw_obj_name", orig)
            p["obj_name"] = dominant
    return dominant


def _mode_recent_tiebreak(values: Sequence[int]) -> int:
    """Return statistical mode of `values`, breaking ties in favour of the most recent value."""
    if not values:
        return 0
    counts = Counter(values)
    max_freq = max(counts.values())
    # Iterate from most recent to oldest so the first value hitting max_freq wins ties
    for v in reversed(values):
        if counts[v] == max_freq:
            return int(v)
    return int(values[-1])


def compute_mode_counts(
    history: Sequence[Tuple[int, int, int, int]],
) -> Tuple[int, int, int, int]:
    """
    Compute robust (total, green, orange, purple) from per-frame observation history:
      - `total` is the mode across all observed frames (ties -> most recent).
      - Per-colour counts are taken as the mode over frames where total == mode_total
        (ties -> most recent).
    """
    if not history:
        return (0, 0, 0, 0)

    mode_total = _mode_recent_tiebreak([h[0] for h in history])
    matching = [h for h in history if h[0] == mode_total]
    mode_green = _mode_recent_tiebreak([h[1] for h in matching])
    mode_orange = _mode_recent_tiebreak([h[2] for h in matching])
    mode_purple = _mode_recent_tiebreak([h[3] for h in matching])
    return (mode_total, mode_green, mode_orange, mode_purple)


def compute_confirmed_peak_counts(
    history: Sequence[Tuple[int, int, int, int]],
    min_confirm_frames: int = DEFAULT_CONFIRM_FRAMES,
) -> Tuple[int, int, int, int]:
    """
    Compute occlusion-resilient (total, green, orange, purple) from per-frame history:
      - Picks the HIGHEST `total` confirmed on at least `min_confirm_frames` (default 2)
        independent frames. This rejects single-frame false-positive spikes (e.g.
        20,20,21,20,20 -> 20) while recovering true counts when brief glare, shadow,
        or edge occlusion drops 1-3 pouches on some frames (e.g. 19,20,21,22,22,21 -> 22).
      - If no count reaches `min_confirm_frames` (e.g. a fast 2-frame crossing [19, 20]),
        falls back cleanly to `compute_mode_counts(history)`.
      - Per-colour counts are taken as the mode over frames where total == chosen_total.
    """
    if not history:
        return (0, 0, 0, 0)

    req = max(1, int(min_confirm_frames))
    totals = [int(h[0]) for h in history]
    freq = Counter(totals)
    confirmed = [t for t, c in freq.items() if c >= req]
    if not confirmed:
        return compute_mode_counts(history)

    chosen_total = max(confirmed)
    matching = [h for h in history if int(h[0]) == chosen_total]
    mode_green = _mode_recent_tiebreak([h[1] for h in matching])
    mode_orange = _mode_recent_tiebreak([h[2] for h in matching])
    mode_purple = _mode_recent_tiebreak([h[3] for h in matching])
    return (chosen_total, mode_green, mode_orange, mode_purple)


class CrateCountingEngine:
    """
    Stateful per-crate tripwire counting engine (no Flask/OpenCV/global state).

    - Tracks per-crate bounded observation history (deque maxlen=15).
    - Uses mode voting on tripwire crossing (ties -> most recent); flags low_confidence=1
      when fewer than `min_confident_frames` (default 3) observations were seen (never drops).
    - Prunes tracks strictly by LAST-SEEN time (> 60 s unseen), so a crate sitting stationary
      on the tripwire during a conveyor stop is NEVER pruned or recounted.
    - Reports approaching crate's pouch count (`None` when no approaching crate is in view),
      loose pouches not inside any crate, and the final verdict of the last crossed crate.
    """

    def __init__(
        self,
        expected_pouches: int = DEFAULT_EXPECTED_POUCHES,
        margin_ratio: float = DEFAULT_MARGIN_RATIO,
        history_maxlen: int = DEFAULT_HISTORY_MAXLEN,
        min_confident_frames: int = DEFAULT_MIN_CONFIDENT_FRAMES,
        prune_after_s: float = DEFAULT_PRUNE_AFTER_S,
        id_switch_dedup_window_s: float = DEFAULT_ID_SWITCH_DEDUP_WINDOW_S,
        id_switch_iou_threshold: float = DEFAULT_ID_SWITCH_IOU_THRESHOLD,
        recent_counted_maxlen: int = DEFAULT_RECENT_COUNTED_MAXLEN,
        incoming_side: str = "auto",
        color_consensus_enabled: bool = True,
        color_consensus_min_pouches: int = DEFAULT_COLOR_CONSENSUS_MIN_POUCHES,
        color_consensus_ratio: float = DEFAULT_COLOR_CONSENSUS_RATIO,
        min_confirm_frames: int = DEFAULT_CONFIRM_FRAMES,
        edge_margin_ratio: float = DEFAULT_EDGE_MARGIN_RATIO,
        initial_total_crates: int = 0,
        initial_total_pouches: int = 0,
        initial_last_crate: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.expected_pouches = max(1, int(expected_pouches))
        self.margin_ratio = float(margin_ratio)
        self.history_maxlen = max(1, int(history_maxlen))
        self.min_confident_frames = max(1, int(min_confident_frames))
        self.prune_after_s = float(prune_after_s)
        self.id_switch_dedup_window_s = float(id_switch_dedup_window_s)
        self.id_switch_iou_threshold = float(id_switch_iou_threshold)
        self.recent_counted_maxlen = max(4, int(recent_counted_maxlen))
        self.incoming_side = str(incoming_side).lower()  # "above", "below", or "auto"
        self._inferred_incoming_side: str = "below" if self.incoming_side == "below" else "above"
        self.color_consensus_enabled: bool = bool(color_consensus_enabled)
        self.color_consensus_min_pouches: int = max(1, int(color_consensus_min_pouches))
        self.color_consensus_ratio: float = float(color_consensus_ratio)
        self.min_confirm_frames: int = max(1, int(min_confirm_frames))
        self.edge_margin_ratio: float = max(0.0, min(0.20, float(edge_margin_ratio)))

        self.total_counted_crates: int = int(initial_total_crates)
        self.total_counted_pouches: int = int(initial_total_pouches)

        self.track_prev_positions: Dict[int, Tuple[float, float]] = {}
        self.track_last_seen: Dict[int, float] = {}
        self.track_histories: Dict[int, Deque[Tuple[int, int, int, int]]] = {}
        self.track_full_histories: Dict[int, Deque[Tuple[int, int, int, int]]] = {}
        self.counted_crate_track_ids: Set[int] = set()
        # Bounded buffer of recently counted crate boxes: tid -> (bbox, last_seen_time)
        self.recent_counted_crates: "OrderedDict[int, Tuple[Tuple[float, float, float, float], float]]" = OrderedDict()

        self.last_audit_status: str = "AWAITING CRATE"
        self.last_audit_class: str = "badge-warn"
        self.last_crossed_crate: Optional[Dict[str, Any]] = None

        if initial_last_crate:
            raw_pc = initial_last_crate.get("pouches_counted")
            pc_bool = None if raw_pc is None else bool(int(raw_pc))
            self.set_last_crossed_crate(
                crate_code=initial_last_crate.get("crate_code"),
                pouch_count=int(initial_last_crate.get("pouch_count", 0)),
                expected_pouches=int(initial_last_crate.get("expected_pouches", self.expected_pouches)),
                low_confidence=bool(initial_last_crate.get("low_confidence", 0)),
                pouches_counted=pc_bool,
            )

    def _record_counted_box(
        self,
        tid: int,
        bbox: Sequence[float],
        now_time: float,
    ) -> None:
        """Record or refresh a counted crate's latest bounding box and last-seen timestamp."""
        box_t = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        self.recent_counted_crates[tid] = (box_t, float(now_time))
        self.recent_counted_crates.move_to_end(tid)
        while len(self.recent_counted_crates) > self.recent_counted_maxlen:
            self.recent_counted_crates.popitem(last=False)

    def _matches_recent_counted_crate(
        self,
        bbox: Sequence[float],
        now_time: float,
    ) -> bool:
        """
        Return True if any already-counted crate was last seen within
        `id_switch_dedup_window_s` (default 2.0 s) with bbox IoU > `id_switch_iou_threshold` (0.5).
        Prevents ByteTrack ID-switch jitter on the tripwire from double-counting a crate.
        """
        for other_box, last_seen in self.recent_counted_crates.values():
            if (now_time - last_seen) <= self.id_switch_dedup_window_s:
                if bbox_iou(bbox, other_box) > self.id_switch_iou_threshold:
                    return True
        return False

    def _is_on_incoming_side(self, cy: float, line_y: float) -> bool:
        side = self._inferred_incoming_side if self.incoming_side == "auto" else self.incoming_side
        if side == "below":
            return cy > line_y
        return cy < line_y

    def sync_committed_totals(
        self,
        total_crates: int,
        total_pouches: int,
        last_crate: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Reconcile on-screen shift totals strictly against SQLite's committed shift record.
        Preserves all active track/dedup state so no in-flight crate is recounted.
        """
        self.total_counted_crates = int(total_crates)
        self.total_counted_pouches = int(total_pouches)
        if last_crate is not None:
            raw_pc = last_crate.get("pouches_counted")
            pc_bool = None if raw_pc is None else bool(int(raw_pc))
            self.set_last_crossed_crate(
                crate_code=last_crate.get("crate_code"),
                pouch_count=int(last_crate.get("pouch_count", 0)),
                expected_pouches=int(last_crate.get("expected_pouches", self.expected_pouches)),
                low_confidence=bool(last_crate.get("low_confidence", 0)),
                pouches_counted=pc_bool,
            )

    def set_last_crossed_crate(
        self,
        crate_code: Optional[str],
        pouch_count: int,
        expected_pouches: Optional[int] = None,
        low_confidence: bool = False,
        pouches_counted: Optional[bool] = True,
    ) -> None:
        """Update the audit badge from the final logged crate crossing."""
        exp = int(expected_pouches) if expected_pouches is not None else self.expected_pouches
        verdict_txt, verdict_cls = format_crate_verdict(
            pouch_count=pouch_count,
            expected=exp,
            crate_code=crate_code,
            low_confidence=low_confidence,
            pouches_counted=pouches_counted,
        )
        self.last_audit_status = verdict_txt
        self.last_audit_class = verdict_cls
        self.last_crossed_crate = {
            "crate_code": crate_code,
            "pouch_count": int(pouch_count),
            "expected_pouches": exp,
            "fill_status": classify_crate_fill(pouch_count, exp, pouches_counted=pouches_counted),
            "low_confidence": bool(low_confidence),
            "pouches_counted": pouches_counted,
            "verdict_text": verdict_txt,
            "verdict_class": verdict_cls,
        }

    def clear_transient_positions(self) -> None:
        """Clear previous-frame positions (e.g. after live camera rotation) without losing counted IDs."""
        self.track_prev_positions.clear()

    def reset_shift(
        self,
        total_crates: int = 0,
        total_pouches: int = 0,
        last_crate: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Reset shift counters and all transient track state."""
        self.total_counted_crates = int(total_crates)
        self.total_counted_pouches = int(total_pouches)
        self.track_prev_positions.clear()
        self.track_last_seen.clear()
        self.track_histories.clear()
        self.track_full_histories.clear()
        self.counted_crate_track_ids.clear()
        self.recent_counted_crates.clear()
        self.last_crossed_crate = None
        if last_crate:
            raw_pc = last_crate.get("pouches_counted")
            pc_bool = None if raw_pc is None else bool(int(raw_pc))
            self.set_last_crossed_crate(
                crate_code=last_crate.get("crate_code"),
                pouch_count=int(last_crate.get("pouch_count", 0)),
                expected_pouches=int(last_crate.get("expected_pouches", self.expected_pouches)),
                low_confidence=bool(last_crate.get("low_confidence", 0)),
                pouches_counted=pc_bool,
            )
        else:
            self.last_audit_status = "AWAITING CRATE"
            self.last_audit_class = "badge-warn"

    def prune_stale_tracks(self, now_time: float) -> List[int]:
        """
        Prune tracks whose LAST-SEEN timestamp is older than `prune_after_s` (default 60 s).
        Tracks still visible on the conveyor/tripwire keep refreshing `track_last_seen`
        and are never pruned while present.
        """
        stale = [
            tid for tid, last_ts in self.track_last_seen.items()
            if (now_time - last_ts) > self.prune_after_s
        ]
        for tid in stale:
            self.track_last_seen.pop(tid, None)
            self.track_prev_positions.pop(tid, None)
            self.track_histories.pop(tid, None)
            self.track_full_histories.pop(tid, None)
            self.counted_crate_track_ids.discard(tid)
        return stale

    def process_frame(
        self,
        crate_items: Sequence[Dict[str, Any]],
        pouch_items: Sequence[Dict[str, Any]],
        line_y: float,
        now_time: float,
        detect_crates: bool = True,
        detect_pouches: bool = True,
        frame_height: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Process one frame of tracked crates and detected pouches.

        Returns a dict containing:
          - crossed_events: list of crates that crossed `line_y` on this frame
          - approaching_crate_pouches: int count for crate nearest (and not yet past) tripwire, or None
          - loose_pouches_in_view: int count of pouches not inside any crate
          - crates_in_view: int
          - per_crate_counts: list of {track_id, total, green, orange, purple, crossed}
          - last_audit_status, last_audit_class
          - total_counted_crates, total_counted_pouches
          - active_tracks_count
        """
        active_crates = list(crate_items) if detect_crates else []
        active_pouches = list(pouch_items) if detect_pouches else []

        assignments, loose_pouches = assign_pouches_to_crates(
            active_pouches, active_crates, margin_ratio=self.margin_ratio
        )

        crossed_events: List[Dict[str, Any]] = []
        per_crate_counts: List[Dict[str, Any]] = []
        approaching_candidates: List[Tuple[float, int]] = []

        for idx, item in enumerate(active_crates):
            tid = item.get("track_id")
            bbox = item["bbox"]
            cx, cy = item.get("center", ((bbox[0] + bbox[2]) * 0.5, (bbox[1] + bbox[3]) * 0.5))
            cx, cy = float(cx), float(cy)

            in_crate = assignments.get(idx, []) if detect_pouches else []
            if detect_pouches and self.color_consensus_enabled and in_crate:
                apply_crate_color_consensus(
                    in_crate,
                    min_pouches=self.color_consensus_min_pouches,
                    majority_ratio=self.color_consensus_ratio,
                )
            cur_total = len(in_crate)
            cur_green = sum(1 for p in in_crate if p.get("obj_name") == "pouch_green")
            cur_orange = sum(1 for p in in_crate if p.get("obj_name") == "pouch_orange")
            cur_purple = sum(1 for p in in_crate if p.get("obj_name") == "pouch_purple")

            already_crossed = tid is not None and tid in self.counted_crate_track_ids

            if tid is not None:
                # Refresh LAST-SEEN time every frame this crate is present
                self.track_last_seen[tid] = float(now_time)

                hist = self.track_histories.get(tid)
                if hist is None:
                    hist = deque(maxlen=self.history_maxlen)
                    self.track_histories[tid] = hist
                obs = (cur_total, cur_green, cur_orange, cur_purple)
                hist.append(obs)

                # Track observations where the crate is fully inside the vertical sweet-spot
                # (not partially clipped at the top or bottom border of the frame).
                is_full_view = True
                if frame_height is not None and frame_height > 0:
                    edge_px = float(frame_height) * self.edge_margin_ratio
                    is_full_view = (float(bbox[1]) >= edge_px) and (float(bbox[3]) <= (float(frame_height) - edge_px))
                if is_full_view:
                    fhist = self.track_full_histories.get(tid)
                    if fhist is None:
                        fhist = deque(maxlen=self.history_maxlen)
                        self.track_full_histories[tid] = fhist
                    fhist.append(obs)

                if already_crossed:
                    # Keep latest box/timestamp fresh while this counted crate remains in view
                    self._record_counted_box(tid, bbox, float(now_time))

                prev_pos = self.track_prev_positions.get(tid)
                if prev_pos is not None:
                    _, prev_cy = prev_pos
                    crossed_down = prev_cy < line_y <= cy
                    crossed_up = prev_cy > line_y >= cy
                    crossed_now = crossed_down or crossed_up
                    if crossed_now and not already_crossed:
                        # Guard against ByteTrack ID-switch jitter on a stationary/slow crate:
                        # reject if an already-counted crate was last seen within 2s with IoU > 0.5.
                        if self._matches_recent_counted_crate(bbox, float(now_time)):
                            self.counted_crate_track_ids.add(tid)
                            self._record_counted_box(tid, bbox, float(now_time))
                            already_crossed = True
                        else:
                            # Update inferred incoming side only on genuine crossings
                            if self.incoming_side == "auto":
                                self._inferred_incoming_side = "above" if crossed_down else "below"

                            self.counted_crate_track_ids.add(tid)
                            self._record_counted_box(tid, bbox, float(now_time))
                            already_crossed = True

                            observed_frames = len(hist)
                            pouches_were_counted = bool(detect_pouches)
                            if pouches_were_counted:
                                full_hist = self.track_full_histories.get(tid)
                                effective_hist = (
                                    full_hist
                                    if (full_hist is not None and len(full_hist) >= self.min_confirm_frames)
                                    else hist
                                )
                                mode_total, mode_g, mode_o, mode_p = compute_confirmed_peak_counts(
                                    effective_hist,
                                    min_confirm_frames=self.min_confirm_frames,
                                )
                                low_conf = observed_frames < self.min_confident_frames
                            else:
                                mode_total, mode_g, mode_o, mode_p = (0, 0, 0, 0)
                                low_conf = False

                            self.total_counted_crates += 1
                            if pouches_were_counted:
                                self.total_counted_pouches += mode_total

                            provisional_code = f"CRATE-{self.total_counted_crates:04d}"
                            self.set_last_crossed_crate(
                                crate_code=provisional_code,
                                pouch_count=mode_total,
                                expected_pouches=self.expected_pouches,
                                low_confidence=low_conf,
                                pouches_counted=pouches_were_counted,
                            )

                            crossed_events.append({
                                "track_id": tid,
                                "crate_type": item.get("obj_name", "crate"),
                                "confidence": float(item.get("conf", 0.0)),
                                "pouch_count": mode_total,
                                "pouch_green": mode_g,
                                "pouch_orange": mode_o,
                                "pouch_purple": mode_p,
                                "expected_pouches": self.expected_pouches,
                                "fill_status": classify_crate_fill(
                                    mode_total,
                                    self.expected_pouches,
                                    pouches_counted=pouches_were_counted,
                                ),
                                "observed_frames": observed_frames,
                                "low_confidence": low_conf,
                                "pouches_counted": pouches_were_counted,
                            })

                self.track_prev_positions[tid] = (cx, cy)

            # Only consider uncounted crates on the incoming side of the tripwire
            if not already_crossed and self._is_on_incoming_side(cy, line_y):
                approaching_candidates.append((abs(cy - line_y), cur_total))

            per_crate_counts.append({
                "track_id": tid,
                "total": cur_total,
                "green": cur_green,
                "orange": cur_orange,
                "purple": cur_purple,
                "crossed": already_crossed,
            })

        # Select approaching crate nearest to (and not yet past) the tripwire
        if not detect_pouches or not approaching_candidates:
            approaching_crate_pouches: Optional[int] = None
        else:
            approaching_candidates.sort(key=lambda pair: pair[0])
            approaching_crate_pouches = approaching_candidates[0][1]

        # Prune stale tracks (> 60s since LAST-SEEN)
        self.prune_stale_tracks(float(now_time))

        if not detect_pouches:
            audit_status = "POUCH DETECTION PAUSED"
            audit_class = "badge-warn"
        else:
            audit_status = self.last_audit_status
            audit_class = self.last_audit_class

        return {
            "crossed_events": crossed_events,
            "approaching_crate_pouches": approaching_crate_pouches,
            "loose_pouches_in_view": len(loose_pouches),
            "crates_in_view": len(active_crates),
            "per_crate_counts": per_crate_counts,
            "last_audit_status": audit_status,
            "last_audit_class": audit_class,
            "total_counted_crates": self.total_counted_crates,
            "total_counted_pouches": self.total_counted_pouches,
            "active_tracks_count": len(self.track_last_seen),
        }

