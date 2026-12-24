#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""垃圾卡片识别（ResNet18 特征 + 线性分类，加载 models/cards_v3.pt）。

对应 models/train_v3.py 训练出的权重：checkpoint 内含 ResNet18 主干 state_dict、
16 个「物品名-垃圾类别」标签，以及线性分类的 mean / w。本脚本自包含实现推理
（不依赖 models/cards.py），把标签拆成物品名 + 类别后按后端口径回传：

  POST /api/v1/vision/detections
  {"class_id": "kitchen", "confidence": 0.62, "item": "厨余垃圾",
   "label": "厨余垃圾", "model": "cards-v3", ...}

只读取 cards_v3.pt 权重，不修改模型文件；不驱动机械臂。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.error import URLError
from urllib.request import Request, urlopen

import cv2
import numpy as np
import torch
from PIL import Image, ImageOps
from torch import nn
from torchvision import models, transforms as T

ROOT = Path(__file__).resolve().parents[2]
WEIGHTS_PATH = ROOT / "models" / "cards_v3.pt"
if not WEIGHTS_PATH.exists() and Path(__file__).with_name(WEIGHTS_PATH.name).is_file(): WEIGHTS_PATH = Path(__file__).with_name(WEIGHTS_PATH.name)
DEVICE = "cpu"
torch.set_num_threads(4)

# ---------- 模型加载（与 cards.py / train_v2.py 的推理口径一致）----------
STATE = torch.load(WEIGHTS_PATH, map_location="cpu", weights_only=True)
PREP = models.ResNet18_Weights.DEFAULT.transforms()
BACKBONE = models.resnet18(weights=None)
BACKBONE.fc = nn.Identity()
BACKBONE.load_state_dict(STATE["net"])
BACKBONE.eval()


def square(im: Image.Image) -> Image.Image:
    return ImageOps.fit(im.convert("RGB"), (384, 384))


@torch.no_grad()
def features(images):
    x = torch.stack([PREP(i) for i in images]).to(DEVICE)
    return nn.functional.normalize(BACKBONE(x)).cpu()

# 标签后缀 -> 后端类别
SUFFIX_TO_CLASS = {
    "可回收物": "recyclable",
    "可回收垃圾": "recyclable",
    "有害垃圾": "hazardous",
    "厨余垃圾": "kitchen",
    "其他垃圾": "other",
    "其他": "other",
}

# 桌面上的滑动窗口（比例 x1,y1,x2,y2）：卡片可能被放在取件点附近不同位置，
# 用 3x3 窗口覆盖桌面，再取置信度最高的一个，整幅画面作为兜底。
CATEGORIES = ('可回收物', '有害垃圾', '厨余垃圾', '其他垃圾')
suffixes = {'可回收垃圾':0, '可回收物':0, '有害垃圾':1, '厨余垃圾':2, '其他':3, '其他垃圾':3}
groups = [[] for _ in CATEGORIES]
for idx, label in enumerate(STATE['labels']):
    groups[suffixes[label.split('-')[-1]]].append(idx)


def category_scores(values):
    # 同类只保留最强证据，避免把同类物品当作竞争类别。
    if isinstance(values, torch.Tensor):
        return torch.stack([values[..., ids].amax(-1) for ids in groups], -1)
    return np.array([values[ids].max() for ids in groups])


REGIONS = [
    (x, y, x + 0.40, y + 0.40)
    for y in (0.15, 0.35, 0.55)
    for x in (0.05, 0.30, 0.55)
] + [(0.00, 0.00, 1.00, 1.00)]


def fetch_frame(url: str, timeout_s: float) -> np.ndarray:
    with urlopen(url, timeout=timeout_s) as response:  # nosec B310 - 本地固定地址
        payload = response.read()
    frame = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise RuntimeError("画面接口没有返回可解码的图片")
    return frame


def post_json(url: str, payload: Dict[str, Any], timeout_s: float) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout_s) as response:  # nosec B310 - 本地固定地址
        response.read()


def has_edges(im: Image.Image) -> bool:
    """便宜的边缘预筛：空白桌面直接跳过，避免每个窗口都跑 ResNet18。"""
    gray = np.asarray(im.convert("L").resize((240, 240)))
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 1), 45, 100)
    return np.count_nonzero(edges[60:180, 60:180]) >= 180


def locate_card(crop: np.ndarray):
    """窗口内用边缘轮廓找出卡片的外接矩形（相对窗口坐标）。"""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    edges = cv2.dilate(cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 1), 45, 100),
                       np.ones((5, 5), np.uint8), 1)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = crop.shape[:2]
    best = None
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w < 60 or h < 60 or w > 0.85 * width or h > 0.85 * height:
            continue
        if not 0.65 <= w / h <= 1.55:
            continue
        if best is None or w * h > best[0]:
            best = (w * h, x, y, w, h)
    return best[1:] if best else None


def best_candidate(frame: np.ndarray, min_score: float, min_margin: float):
    """在桌面滑动窗口中定位卡片，多尺度裁剪后取置信度最高的结果。"""
    height, width = frame.shape[:2]
    prepared = []   # (分类用图, 分类框, 展示框)
    for x1, y1, x2, y2 in REGIONS:
        box = (int(width * x1), int(height * y1), int(width * x2), int(height * y2))
        crop = frame[box[1]:box[3], box[0]:box[2]]
        if crop.size == 0:
            continue
        image = Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
        if not has_edges(square(image)):
            continue

        located = locate_card(crop)
        if located is None:
            prepared.append((square(image), box, box))
            continue

        lx, ly, lw, lh = located
        tight = (box[0] + lx, box[1] + ly, box[0] + lx + lw, box[1] + ly + lh)
        # 卡片四周留不同空白分别打分，避免裁剪过紧或过松影响置信度。
        for ratio in (0.06, 0.18, 0.35):
            pad = int(max(lw, lh) * ratio)
            ax1, ay1 = max(box[0], tight[0] - pad), max(box[1], tight[1] - pad)
            ax2 = min(box[2], tight[2] + pad)
            ay2 = min(box[3], tight[3] + pad)
            sub = frame[ay1:ay2, ax1:ax2]
            if sub.size == 0:
                continue
            sub_image = Image.fromarray(cv2.cvtColor(sub, cv2.COLOR_BGR2RGB))
            prepared.append((square(sub_image), (ax1, ay1, ax2, ay2), tight))

    if not prepared:
        return None

    # 一次批量推理所有候选裁剪（每个裁剪 4 个旋转方向）。
    images = [im.rotate(angle) for im, _, _ in prepared for angle in range(0, 360, 90)]
    scores = (
        features(images).reshape(len(prepared), 4, -1).mean(1) - STATE["mean"]
    ) @ STATE["w"]

    best = None
    for (_, _, display_box), row in zip(prepared, category_scores(scores)):
        top = row.topk(2).values
        best_score, second = float(top[0]), float(top[1])
        if best_score < min_score or best_score - second < min_margin:
            continue
        if best is None or best_score > best[0]:
            best = (best_score, CATEGORIES[int(row.argmax())], display_box)
    return best


def split_label(label: str) -> Tuple[str, str]:
    suffix = label.split("-")[-1]
    class_id = SUFFIX_TO_CLASS[suffix.strip()]
    return CATEGORIES[suffixes[suffix.strip()]], class_id


def build_payload(score: float, label: str, box, elapsed_ms: float) -> Dict[str, Any]:
    item, class_id = split_label(label)
    x1, y1, x2, y2 = box
    return {
        "frame_id": "cards-%s" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ"),
        "class_id": class_id,
        "confidence": round(min(score, 0.9999), 4),
        "bbox_px": [x1, y1, x2 - x1, y2 - y1],
        "center_px": [(x1 + x2) // 2, (y1 + y2) // 2],
        "inference_ms": round(elapsed_ms, 2),
        "model": "cards-v3",
        "item": item,
        "label": item,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="卡片垃圾识别并回传后端")
    parser.add_argument("--frame-url", default="http://192.168.137.100:5010/frame")
    parser.add_argument("--callback-url",
                        default="http://localhost:8080/api/v1/vision/detections")
    parser.add_argument("--interval", type=float, default=0.8, help="采帧间隔（秒）")
    parser.add_argument("--min-score", type=float, default=0.30)
    parser.add_argument("--min-margin", type=float, default=0.14)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()

    print("Card detector started. model=cards-v3, 只识别不上报机械臂动作.", flush=True)

    while True:
        started = time.time()
        try:
            frame = fetch_frame(args.frame_url, args.timeout)
        except (RuntimeError, URLError, TimeoutError, OSError) as exc:
            print(json.dumps({"vision_error": str(exc)}, ensure_ascii=False), flush=True)
            time.sleep(1.0)
            continue

        candidate = best_candidate(frame, args.min_score, args.min_margin)
        elapsed_ms = (time.time() - started) * 1000.0

        if candidate is not None:
            score, label, box = candidate
            payload = build_payload(score, label, box, elapsed_ms)
            try:
                post_json(args.callback_url, payload, args.timeout)
                print(json.dumps(payload, ensure_ascii=False), flush=True)
            except (RuntimeError, URLError, TimeoutError, OSError) as exc:
                print(json.dumps({"callback_error": str(exc), "payload": payload},
                                 ensure_ascii=False), flush=True)

        time.sleep(max(0.0, args.interval - (time.time() - started)))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
