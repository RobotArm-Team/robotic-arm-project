#!/usr/bin/env python3
"""双模型 YOLO 检测器：优先新模型，识别不到积木时回退旧模型。

- 固定位置分拣（act_sort）与任意位置分拣（act_sort_any）共用同一份
  /vision/detection 回调缓存，因此本检测器同时服务两条分拣链路。
- 只读取 5010 画面并回传 DetectionResult，不控制机械臂。
- 复用 src/vision 的取帧、去重与预览函数，不修改 B 的 vision 代码。
- 回调格式与 robot_agent.yolo_ingest 对齐：每帧一个
  {"detections": [...], "class_id": 离画面中心最近的目标, ...} 批次，
  持续回传以保持 2 秒新鲜度。

优先模型：models/block-full-v3-map32-best.pt（v3 完整方块）
兜底模型：models/block-baseline-v1-best.pt（旧 YOLO 颜色基线）

一致性校验：主模型置信度低于 --trust-confidence 的框，会用兜底模型在同一帧
复核；只有兜底模型给出同类别且框重叠（IoU≥0.2）时才采纳，否则丢弃该框，
宁可让机械臂取消分拣，也不按低置信的错误类别投放。

默认只加载 v3 主模型（models/block-full-v3-map32-best.pt）并直接采纳其结果，
不加载旧模型。加 --dual 才启用旧模型兜底与一致性校验：主模型置信度低于
--trust-confidence 的框会用兜底模型复核，只有同类别且框重叠（IoU≥0.2）才采纳。
回调始终按 robot_agent 要求的 detections 批次发送。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
from ultralytics import YOLO

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = Path(__file__).resolve().parents[2]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from vision.detection_gate import DetectionCandidate  # noqa: E402
from vision.realtime_detector import (  # noqa: E402
    draw_preview,
    fetch_frame,
    frame_candidates,
    post_json,
)

DEFAULT_PRIMARY = REPO_ROOT / "models" / "block-full-v3-map32-best.pt"
DEFAULT_FALLBACK = REPO_ROOT / "models" / "block-baseline-v1-best.pt"


def emit_event(event: str, **fields) -> None:
    payload = {"detector_event": event}
    payload.update(fields)
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def load_model(path: Path, role: str):
    if not path.is_file():
        raise SystemExit("模型权重不存在：%s" % path)
    model = YOLO(str(path))
    names = [str(value) for value in model.names.values()]
    emit_event("model_loaded", role=role, model=path.name, classes=names)
    return model, set(names)


def detect_candidates(
    model: YOLO, frame, min_confidence: float, duplicate_iou: float
) -> List[DetectionCandidate]:
    result = model.predict(
        source=frame, imgsz=640, conf=min_confidence, verbose=False
    )[0]
    return frame_candidates(result, duplicate_iou)


def box_iou(
    first: Tuple[float, float, float, float],
    second: Tuple[float, float, float, float],
) -> float:
    """两个 xyxy 框的交并比。"""
    ax1, ay1, ax2, ay2 = first
    bx1, by1, bx2, by2 = second
    inter_left = max(ax1, bx1)
    inter_top = max(ay1, by1)
    inter_right = min(ax2, bx2)
    inter_bottom = min(ay2, by2)
    if inter_right <= inter_left or inter_bottom <= inter_top:
        return 0.0
    intersection = (inter_right - inter_left) * (inter_bottom - inter_top)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def apply_consistency(
    primary_candidates: List[DetectionCandidate],
    fallback_candidates: List[DetectionCandidate],
    trust_confidence: float,
    min_iou: float = 0.2,
) -> Tuple[List[DetectionCandidate], List[DetectionCandidate]]:
    """按双模型一致性筛选主模型候选，返回 (采纳, 丢弃)。

    置信度不低于 trust_confidence 的框直接采纳；低置信框必须得到兜底模型
    同类别、同位置（IoU≥min_iou）的支持才采纳，否则丢弃。
    """
    confirmed: List[DetectionCandidate] = []
    rejected: List[DetectionCandidate] = []
    for candidate in primary_candidates:
        if candidate.confidence >= trust_confidence:
            confirmed.append(candidate)
            continue
        best_iou = 0.0
        for other in fallback_candidates:
            if other.class_id != candidate.class_id:
                continue
            best_iou = max(best_iou, box_iou(candidate.bbox_xyxy, other.bbox_xyxy))
        if best_iou >= min_iou:
            confirmed.append(candidate)
        else:
            rejected.append(candidate)
    return confirmed, rejected


def detection_item(
    candidate: DetectionCandidate, frame_shape: Tuple[int, int]
) -> Dict[str, Any]:
    """与旧检测器一致的单个检测框格式（robot_agent 直接消费）。"""
    height, width = frame_shape
    left, top, right, bottom = candidate.bbox_xyxy
    left = max(0, min(int(round(left)), width - 1))
    top = max(0, min(int(round(top)), height - 1))
    right = max(left + 1, min(int(round(right)), width))
    bottom = max(top + 1, min(int(round(bottom)), height))
    box_width, box_height = right - left, bottom - top
    return {
        "class_id": candidate.class_id,
        "confidence": round(candidate.confidence, 4),
        "bbox_px": [left, top, box_width, box_height],
        "center_px": [left + box_width // 2, top + box_height // 2],
    }


def build_payload(
    items: List[Dict[str, Any]],
    frame_shape: Tuple[int, int],
    elapsed_ms: float,
    used_model: str,
) -> Dict[str, Any]:
    """组装一帧的检测批次；顶层字段取离画面中心最近的目标。"""
    captured_at = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    payload: Dict[str, Any] = {
        "frame_id": "vision-" + captured_at,
        "inference_ms": round(elapsed_ms, 2),
        "count": len(items),
        "detections": items,
        "detector_model": used_model,
    }
    if items:
        height, width = frame_shape
        center_x, center_y = width / 2.0, height / 2.0
        primary = min(
            items,
            key=lambda item: (
                (item["center_px"][0] - center_x) ** 2
                + (item["center_px"][1] - center_y) ** 2
            ),
        )
        payload.update(primary)
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="优先 v3 新模型、回退旧 YOLO 的双模型检测器"
    )
    parser.add_argument(
        "--primary-model",
        type=Path,
        default=DEFAULT_PRIMARY,
        help="优先模型，默认 models/block-full-v3-map32-best.pt",
    )
    parser.add_argument(
        "--fallback-model",
        type=Path,
        default=DEFAULT_FALLBACK,
        help="兜底模型，默认 models/block-baseline-v1-best.pt",
    )
    parser.add_argument("--frame-url", required=True, help="板子 5010 GET /frame 地址")
    parser.add_argument("--callback-url", help="robot_agent 的 /vision/detection 回调地址")
    parser.add_argument("--min-confidence", type=float, default=0.50)
    parser.add_argument(
        "--fallback-min-confidence",
        type=float,
        default=0.65,
        help="兜底模型置信度门限（旧模型对地图图标更易误检，默认抬高）",
    )
    parser.add_argument("--duplicate-iou", type=float, default=0.45)
    parser.add_argument(
        "--fallback-after",
        type=float,
        default=2.0,
        help="优先模型连续多少秒没有任何候选框后启用兜底模型",
    )
    parser.add_argument(
        "--fallback-interval-ms",
        type=int,
        default=200,
        help="兜底模型的推理间隔，避免空画面时每帧都跑两个模型",
    )
    parser.add_argument(
        "--trust-confidence",
        type=float,
        default=0.80,
        help="主模型置信度不低于该值的框直接采纳；低于该值时用兜底模型复核",
    )
    parser.add_argument(
        "--disable-consistency",
        action="store_true",
        help="关闭双模型一致性校验（仅调试用）",
    )
    parser.add_argument(
        "--dual",
        action="store_true",
        help="启用旧模型兜底与一致性校验（默认只加载 v3 主模型）",
    )
    parser.add_argument("--poll-interval-ms", type=int, default=100)
    parser.add_argument("--timeout-s", type=float, default=3.0)
    parser.add_argument("--preview", action="store_true", help="显示本地预览，Q 退出")
    parser.add_argument("--max-frames", type=int, default=0, help="0 表示一直运行")
    args = parser.parse_args()
    for name in (
        "min_confidence",
        "fallback_min_confidence",
        "duplicate_iou",
        "trust_confidence",
    ):
        value = getattr(args, name)
        if not 0.0 <= value <= 1.0:
            raise SystemExit("--%s 必须在 0~1" % name.replace("_", "-"))
    if args.fallback_after < 0:
        raise SystemExit("--fallback-after 不能为负数")
    return args


def main() -> int:
    args = parse_args()
    primary, primary_classes = load_model(args.primary_model, "primary")
    fallback = None
    if args.dual:
        fallback, fallback_classes = load_model(args.fallback_model, "fallback")
        if primary_classes != fallback_classes:
            emit_event(
                "class_mismatch",
                primary=sorted(primary_classes),
                fallback=sorted(fallback_classes),
            )

    emit_event(
        "started",
        primary=args.primary_model.name,
        mode="dual" if args.dual else "primary_only",
        fallback=None if not args.dual else args.fallback_model.name,
        fallback_after_s=args.fallback_after,
        trust_confidence=args.trust_confidence,
        consistency=args.dual and not args.disable_consistency,
        callback=args.callback_url,
    )

    processed = 0
    last_primary_seen = time.time()
    last_fallback_run = 0.0
    fallback_on = False

    try:
        while args.max_frames <= 0 or processed < args.max_frames:
            loop_started = time.perf_counter()
            try:
                frame = fetch_frame(args.frame_url, args.timeout_s)
            except (OSError, RuntimeError, cv2.error) as exc:
                emit_event("vision_error", error=str(exc))
                time.sleep(args.poll_interval_ms / 1000.0)
                continue

            primary_candidates = detect_candidates(
                primary, frame, args.min_confidence, args.duplicate_iou
            )
            now = time.time()
            if processed == 0:
                # 首帧推理可能包含 CUDA 预热，不能用它判断“主模型识别不到”
                last_primary_seen = now
            selected = list(primary_candidates)
            used = "primary" if selected else "none"
            consistency = None

            if not args.dual:
                # 默认只用 v3：直接采纳主模型结果，不加载/不调用兜底模型
                pass
            elif primary_candidates:
                last_primary_seen = now
                if fallback_on:
                    fallback_on = False
                    emit_event("fallback_off", reason="primary_detected")
                uncertain = [
                    item
                    for item in primary_candidates
                    if item.confidence < args.trust_confidence
                ]
                if uncertain and not args.disable_consistency:
                    fallback_checks = detect_candidates(
                        fallback,
                        frame,
                        args.fallback_min_confidence,
                        args.duplicate_iou,
                    )
                    selected, rejected = apply_consistency(
                        primary_candidates, fallback_checks, args.trust_confidence
                    )
                    consistency = {
                        "checked": len(uncertain),
                        "rejected": len(rejected),
                    }
                    if rejected:
                        emit_event(
                            "consistency_reject",
                            rejected=[
                                {
                                    "class_id": item.class_id,
                                    "confidence": round(item.confidence, 4),
                                }
                                for item in rejected
                            ],
                            fallback=[
                                {
                                    "class_id": item.class_id,
                                    "confidence": round(item.confidence, 4),
                                }
                                for item in fallback_checks
                            ],
                        )
                    if not selected:
                        used = "none"
            elif (
                now - last_primary_seen >= args.fallback_after
                and (now - last_fallback_run) * 1000.0 >= args.fallback_interval_ms
            ):
                last_fallback_run = now
                fallback_candidates = [
                    item
                    for item in detect_candidates(
                        fallback,
                        frame,
                        args.fallback_min_confidence,
                        args.duplicate_iou,
                    )
                    if item.class_id in primary_classes
                ]
                if fallback_candidates:
                    selected = fallback_candidates
                    used = "fallback"
                    if not fallback_on:
                        fallback_on = True
                        emit_event(
                            "fallback_on",
                            reason="primary_no_candidates",
                            idle_s=round(now - last_primary_seen, 1),
                        )

            best_by_class: Dict[str, DetectionCandidate] = {}
            for candidate in selected:
                best_by_class.setdefault(candidate.class_id, candidate)
            items = [
                detection_item(candidate, frame.shape[:2])
                for candidate in best_by_class.values()
            ]
            elapsed_ms = (time.perf_counter() - loop_started) * 1000.0
            payload = build_payload(items, frame.shape[:2], elapsed_ms, used)
            if consistency is not None:
                payload["consistency"] = consistency

            if items:
                print(json.dumps(payload, ensure_ascii=False), flush=True)
            if args.callback_url:
                try:
                    post_json(args.callback_url, payload, args.timeout_s)
                except (OSError, RuntimeError) as exc:
                    emit_event("callback_error", error=str(exc))

            if args.preview:
                preview = draw_preview(frame, selected)
                label = used
                if consistency is not None and consistency["rejected"] and not selected:
                    label = "rejected"
                color = (0, 255, 255) if used == "fallback" else (0, 255, 0)
                if label == "rejected":
                    color = (0, 0, 255)
                cv2.putText(
                    preview,
                    "model: %s" % label,
                    (12, 28),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    color,
                    2,
                )
                cv2.imshow("Dual-model block detection (Q to quit)", preview)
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
