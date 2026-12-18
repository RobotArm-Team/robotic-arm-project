"""Temporal confirmation for safe, one-event-per-placement detections.

This module is deliberately independent of OpenCV, Ultralytics and Arm_Lib so
its behaviour can be tested on a development computer.  It never controls an
arm; it only decides when a visual observation is stable enough to publish.
"""

from __future__ import annotations

from statistics import median
from collections import Counter, deque
from dataclasses import dataclass, replace
from typing import Deque, Optional, Tuple


@dataclass(frozen=True)
class DetectionCandidate:
    """The highest-confidence box selected from one frame."""

    class_id: str
    confidence: float
    bbox_xyxy: Tuple[float, float, float, float]


class DetectionGate:
    """Confirm a class across frames and re-arm only after it disappears."""

    def __init__(
        self,
        confirm_frames: int = 5,
        confirm_min: int = 4,
        min_confidence: float = 0.50,
        absence_frames: int = 3,
    ) -> None:
        if confirm_frames < 1 or not 1 <= confirm_min <= confirm_frames:
            raise ValueError("confirm_min must be within confirm_frames")
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1")
        if absence_frames < 1:
            raise ValueError("absence_frames must be positive")
        self._samples: Deque[Optional[DetectionCandidate]] = deque(maxlen=confirm_frames)
        self._confirm_min = confirm_min
        self._min_confidence = min_confidence
        self._absence_frames = absence_frames
        self._absence_count = 0
        self._published_class: Optional[str] = None

    def update(self, candidate: Optional[DetectionCandidate]) -> Optional[DetectionCandidate]:
        """Return one confirmed detection, or ``None``.

        Low-confidence candidates are treated as no detection.  A published
        class remains latched until enough empty frames arrive, so a stationary
        block does not generate an event every frame.
        """

        if candidate is not None and candidate.confidence < self._min_confidence:
            candidate = None
        self._samples.append(candidate)

        if candidate is None:
            self._absence_count += 1
            if self._absence_count >= self._absence_frames:
                self._published_class = None
            return None

        self._absence_count = 0
        classes = [item.class_id for item in self._samples if item is not None]
        if len(classes) < self._confirm_min:
            return None
        class_id, count = Counter(classes).most_common(1)[0]
        if count < self._confirm_min or self._published_class == class_id:
            return None

        matching = [item for item in self._samples if item is not None and item.class_id == class_id]
        best = max(matching, key=lambda item: item.confidence)
        average_confidence = sum(item.confidence for item in matching) / len(matching)
        self._published_class = class_id
        return replace(best, confidence=average_confidence)


def box_iou(first: DetectionCandidate, second: DetectionCandidate) -> float:
    """Return IoU for two xyxy boxes without requiring another ML package."""

    ax1, ay1, ax2, ay2 = first.bbox_xyxy
    bx1, by1, bx2, by2 = second.bbox_xyxy
    intersection_left, intersection_top = max(ax1, bx1), max(ay1, by1)
    intersection_right, intersection_bottom = min(ax2, bx2), min(ay2, by2)
    intersection = max(0.0, intersection_right - intersection_left) * max(
        0.0, intersection_bottom - intersection_top
    )
    first_area = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    second_area = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = first_area + second_area - intersection
    return 0.0 if union <= 0 else intersection / union


class SpatialGate:
    """Match each physical location once per frame, including across class changes."""

    def __init__(self, window=7, votes=5, confidence=.65, roi=(0, .12, 1, 1)):
        if not window >= votes > window // 2 or not 0 <= confidence <= 1:
            raise ValueError("Require a strict majority and confidence in [0,1]")
        x, y, r, b = roi
        if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
            raise ValueError("Invalid normalized ROI")
        self.history = deque(maxlen=window)
        self.votes, self.confidence, self.roi = votes, confidence, roi

    def update(self, candidates, shape):
        h, w = shape
        x, y, r, b = self.roi
        current = []
        for item in sorted(candidates, key=lambda c: -c.confidence):
            l, t, right, bottom = item.bbox_xyxy
            if not (item.confidence >= self.confidence and l < right and t < bottom
                    and x*w <= (l+right)/2 <= r*w and y*h <= (t+bottom)/2 <= b*h):
                continue
            if all(box_iou(item, other) < .5 for other in current):
                current.append(item)
        self.history.append(current)
        stable = []
        for item in current:
            matches = []
            for frame in self.history:
                nearest = max(frame, key=lambda c: box_iou(item, c), default=None)
                if nearest and box_iou(item, nearest) >= .5:
                    matches.append(nearest)
            label, count = Counter(c.class_id for c in matches).most_common(1)[0]
            if count >= self.votes:
                winners = [c for c in matches if c.class_id == label]
                stable.append(DetectionCandidate(label, median(c.confidence for c in winners),
                              tuple(map(median, zip(*(c.bbox_xyxy for c in winners))))))
        return sorted(stable, key=lambda c: ((c.bbox_xyxy[0]+c.bbox_xyxy[2]-w)/w)**2
                      + ((c.bbox_xyxy[1]+c.bbox_xyxy[3]-h)/h)**2)
