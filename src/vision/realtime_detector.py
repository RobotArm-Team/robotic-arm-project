#!/usr/bin/env python3
"""Run local YOLO inference on the latest frame from the 200DK.

The detector emits a standard ``DetectionResult`` JSON only after a class is
stable across consecutive frames.  It never opens Arm_Lib or posts a PickTask.
An optional callback is for a backend endpoint agreed by the team; it is not
enabled by default.
"""

from __future__ import annotations

import argparse
import os
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import URLError
from urllib.request import Request, urlopen

import cv2
import numpy as np
from ultralytics import YOLO

try:
    from vision.detection_gate import DetectionCandidate, SpatialGate, box_iou
except ImportError:  # Supports direct execution from src/vision.
    from detection_gate import DetectionCandidate, SpatialGate, box_iou

# 默认使用v3 四类物品识别模型；换模型时用 --model 指定即可。
DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "models" / "block-full-v3-map32-best.pt"


def fetch_frame(url: str, timeout_s: float) -> np.ndarray:
    with urlopen(url, timeout=timeout_s) as response:  # nosec B310 - user supplied local endpoint
        payload = response.read()
    if not payload:
        raise RuntimeError("waiting for camera frame")
    frame = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise RuntimeError("frame endpoint did not return a decodable image")
    return frame


def frame_candidates(result: Any, duplicate_iou: float) -> List[DetectionCandidate]:
    """Return all class-aware, non-overlapping candidates in a frame.

    Ultralytics already performs NMS, but this small second pass removes the
    partially overlapping duplicate boxes observed in close-up course images.
    Different categories are never suppressed against each other.
    """

    if result.boxes is None or len(result.boxes) == 0:
        return []
    raw = []
    for bbox, class_index, confidence in zip(
        result.boxes.xyxy.cpu().tolist(),
        result.boxes.cls.cpu().tolist(),
        result.boxes.conf.cpu().tolist(),
    ):
        raw.append(
            DetectionCandidate(
                class_id=str(result.names[int(class_index)]),
                confidence=float(confidence),
                bbox_xyxy=tuple(float(value) for value in bbox),
            )
        )
    selected: List[DetectionCandidate] = []
    for candidate in sorted(raw, key=lambda item: item.confidence, reverse=True):
        duplicate = any(
            candidate.class_id == existing.class_id and box_iou(candidate, existing) >= duplicate_iou
            for existing in selected
        )
        if not duplicate:
            selected.append(candidate)
    return selected


def detection_result(candidate: DetectionCandidate, frame_shape: Tuple[int, int], elapsed_ms: float) -> Dict[str, Any]:
    height, width = frame_shape
    left, top, right, bottom = candidate.bbox_xyxy
    left = max(0, min(int(round(left)), width - 1))
    top = max(0, min(int(round(top)), height - 1))
    right = max(left + 1, min(int(round(right)), width))
    bottom = max(top + 1, min(int(round(bottom)), height))
    box_width, box_height = right - left, bottom - top
    captured_at = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return {
        "frame_id": "vision-" + captured_at,
        "class_id": candidate.class_id,
        "confidence": round(candidate.confidence, 4),
        "bbox_px": [left, top, box_width, box_height],
        "center_px": [left + box_width // 2, top + box_height // 2],
        "inference_ms": round(elapsed_ms, 2),
    }


def post_json(url: str, payload: Dict[str, Any], timeout_s: float) -> None:
    body = json.dumps(payload).encode("utf-8")
    request = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout_s) as response:  # nosec B310 - explicit team backend URL
        if not 200 <= response.status < 300:
            raise RuntimeError("callback returned HTTP %d" % response.status)


def draw_preview(frame: np.ndarray, candidates: List[DetectionCandidate]) -> np.ndarray:
    preview = frame.copy()
    colors = {
        "recyclable": (255, 120, 0),
        "hazardous": (0, 0, 255),
        "kitchen": (0, 180, 0),
        "other": (0, 210, 255),
    }
    for candidate in candidates:
        left, top, right, bottom = (int(round(value)) for value in candidate.bbox_xyxy)
        color = colors.get(candidate.class_id, (255, 255, 255))
        cv2.rectangle(preview, (left, top), (right, bottom), color, 2)
        cv2.putText(
            preview,
            "%s %.2f" % (candidate.class_id, candidate.confidence),
            (left, max(22, top - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            color,
            2,
        )
    return preview


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Real-time four-class block detector")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL,
                        help="local YOLO .pt weight path (default: v3 four-class model)")
    parser.add_argument("--frame-url", required=True, help="200DK GET /frame URL")
    parser.add_argument("--callback-url", help="optional team-agreed backend URL for DetectionResult JSON")
    parser.add_argument("--min-confidence", type=float, default=0.65)
    parser.add_argument(
        "--duplicate-iou",
        type=float,
        default=0.45,
        help="suppress same-class overlapping boxes at or above this IoU",
    )
    parser.add_argument("--confirm-frames", type=int, default=7)
    parser.add_argument("--confirm-min", type=int, default=5)
    parser.add_argument("--absence-frames", type=int, default=3)
    parser.add_argument("--poll-interval-ms", type=int, default=100)
    parser.add_argument("--timeout-s", type=float, default=3.0)
    parser.add_argument("--preview", action="store_true", help="show annotated local preview; press Q to exit")
    parser.add_argument("--max-frames", type=int, default=0, help="0 means run until Q/Ctrl+C")
    parser.add_argument("--roi", nargs=4, type=float, default=(0, .12, 1, 1),
                        help="normalized center bounds: left top right bottom")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not 0.0 <= args.min_confidence <= 1.0 or not 0.0 <= args.duplicate_iou <= 1.0:
        raise SystemExit("--min-confidence and --duplicate-iou must be between 0 and 1")
    if not args.model.is_file():
        raise SystemExit("model weight does not exist: %s" % args.model)
    model = YOLO(str(args.model))
    gate = SpatialGate(args.confirm_frames, args.confirm_min, args.min_confidence, args.roi)
    dashboard = bool(args.callback_url and args.callback_url.rstrip("/").endswith("/vision/detections"))
    absent = {}
    last_report = 0.0
    last_frame = None
    processed = 0
    print("Detector started. It only emits stable DetectionResult JSON; it never commands the arm.")
    try:
        while args.max_frames <= 0 or processed < args.max_frames:
            started = time.perf_counter()
            try:
                frame = fetch_frame(args.frame_url, args.timeout_s)
                result = model.predict(source=frame, imgsz=640, device="cpu", conf=args.min_confidence, verbose=False)[0]
                candidates = frame_candidates(result, args.duplicate_iou)
            except (RuntimeError, URLError, TimeoutError, cv2.error) as exc:
                print(json.dumps({"vision_error": str(exc)}, ensure_ascii=False), flush=True)
                time.sleep(args.poll_interval_ms / 1000.0)
                continue
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            now = time.monotonic()
            if last_frame is not None and now - last_frame > 2:
                gate.history.clear()
            last_frame = now
            stable = gate.update(candidates, frame.shape[:2])
            items = [detection_result(c, frame.shape[:2], elapsed_ms) for c in stable]
            visible = {c.class_id for c in gate.history[-1]} | {c.class_id for c in stable}
            for label in list(absent):
                absent[label] = 0 if label in visible else absent[label] + 1
                if absent[label] >= args.absence_frames:
                    del absent[label]
            if dashboard:
                # One snapshot per frame. Only the dashboard accepts clear messages.
                payloads = [dict(items[0], detections=items)] if items else (
                    [{"detections": []}] if now - last_report >= 1 else [])
            else:
                payloads = []
                for item in items:
                    if item["class_id"] not in absent:
                        payloads.append(item)
                        absent[item["class_id"]] = 0
            for payload in payloads:
                payload.setdefault("model", args.model.stem)
                if dashboard and os.getenv("VISION_SESSION"):
                    payload["session"] = os.environ["VISION_SESSION"]
                print(json.dumps(payload, ensure_ascii=False), flush=True)
                if args.callback_url:
                    try:
                        post_json(args.callback_url, payload, args.timeout_s)
                        last_report = 0.0 if items else now
                    except (RuntimeError, URLError, TimeoutError) as exc:
                        print(json.dumps({"callback_error": str(exc)}, ensure_ascii=False), flush=True)
            if args.preview:
                cv2.imshow("Block detection (Q to quit)", draw_preview(frame, stable))
                if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q")):
                    break
            processed += 1
            time.sleep(args.poll_interval_ms / 1000.0)
    except KeyboardInterrupt:
        pass
    finally:
        if args.preview:
            cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
