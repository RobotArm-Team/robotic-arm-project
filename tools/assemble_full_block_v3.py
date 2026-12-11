"""Assemble reviewed full-block and map-background LabelMe data without touching sources."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

import cv2
import numpy as np


CLASSES = {"recyclable", "hazardous", "kitchen", "other"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_size(path: Path) -> tuple[int, int]:
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot decode {path}")
    height, width = image.shape[:2]
    return width, height


def add(source: Path, output: Path, stem: str, expected: str, origin: str,
        rows: list[dict], counts: Counter) -> None:
    annotation = source.with_suffix(".json")
    data = json.loads(annotation.read_text(encoding="utf-8"))
    width, height = read_size(source)
    if (data.get("imageWidth"), data.get("imageHeight")) != (width, height):
        raise ValueError(f"image size mismatch: {annotation}")
    original_shapes = data.get("shapes", [])
    if not isinstance(original_shapes, list):
        raise ValueError(f"invalid shapes: {annotation}")
    if expected == "background" and original_shapes:
        raise ValueError(f"negative has boxes: {annotation}")
    if expected != "background" and not original_shapes:
        raise ValueError(f"positive has no boxes: {annotation}")
    shapes = []
    clipped = 0
    for shape in original_shapes:
        label = shape.get("label")
        if label not in CLASSES or (expected not in ("mixed", "background") and label != expected):
            raise ValueError(f"wrong class in {annotation}: {label}")
        if shape.get("shape_type") != "rectangle" or len(shape.get("points", [])) != 2:
            raise ValueError(f"non-rectangle in {annotation}")
        (x1, y1), (x2, y2) = shape["points"]
        left, right = sorted((float(x1), float(x2)))
        top, bottom = sorted((float(y1), float(y2)))
        clipped_points = [[max(0.0, left), max(0.0, top)],
                          [min(float(width), right), min(float(height), bottom)]]
        if clipped_points != [[left, top], [right, bottom]]:
            if max(abs(clipped_points[0][0] - left), abs(clipped_points[0][1] - top),
                   abs(clipped_points[1][0] - right), abs(clipped_points[1][1] - bottom)) > 2:
                raise ValueError(f"box exceeds image by >2 px: {annotation}")
            clipped += 1
        (left, top), (right, bottom) = clipped_points
        if not (left < right and top < bottom):
            raise ValueError(f"empty box: {annotation}")
        shapes.append({"label": label, "points": clipped_points, "group_id": None,
                       "shape_type": "rectangle", "flags": {}})
        counts[f"box_{label}"] += 1
    target_image = output / f"{stem}.jpg"
    if target_image.exists():
        raise FileExistsError(target_image)
    shutil.copy2(source, target_image)
    normalized = {"version": "5.0.1", "flags": {"capture_type": "negative" if expected == "background" else "positive",
                  "expected_class": expected, "review_status": "user_reviewed" if origin == "web" else "historical_full_block_review",
                  "source": origin}, "shapes": shapes, "imagePath": target_image.name,
                  "imageData": None, "imageWidth": width, "imageHeight": height}
    (output / f"{stem}.json").write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts[f"image_{origin}_{expected}"] += 1
    counts["clipped_boxes"] += clipped
    rows.append({"image": target_image.name, "source": str(source), "origin": origin,
                 "expected_class": expected, "box_count": len(shapes),
                 "source_sha256": sha256(source), "source_json_sha256": sha256(annotation)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical", type=Path, required=True)
    parser.add_argument("--web", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    args.output.mkdir(parents=True)
    rows: list[dict] = []
    counts: Counter = Counter()
    for image in sorted(args.historical.glob("*.jpg")):
        add(image, args.output, f"historical_{image.stem}", "mixed", "historical", rows, counts)
    for image in sorted(args.web.glob("*.jpg")):
        parts = image.stem.split("_")
        if len(parts) != 4 or parts[0] != "web":
            raise ValueError(f"unknown web filename: {image}")
        _, kind, expected, _ = parts
        if kind == "positive" and expected in CLASSES | {"mixed"}:
            if not json.loads(image.with_suffix(".json").read_text(encoding="utf-8")).get("shapes"):
                counts["excluded_unlabelable_positive"] += 1
                continue
        elif kind != "negative" or expected != "background":
            raise ValueError(f"unknown web sample type: {image}")
        add(image, args.output, image.stem, expected, "web", rows, counts)
    with (args.output / "source_manifest.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "summary.json").write_text(json.dumps(dict(counts), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(counts), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
