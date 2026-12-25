"""Create complete-cube LabelMe candidates from legacy colour-face boxes.

This is deliberately a review aid, not an annotation replacement. It expands
each legacy colour-face box downward to cover the visible cube sides and marks
every generated JSON as requiring human review.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from pathlib import Path

import cv2
import numpy as np


CLASS_COLORS = {
    "recyclable": (255, 120, 0),
    "hazardous": (0, 0, 255),
    "kitchen": (0, 180, 0),
    "other": (0, 210, 255),
}


def read_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot decode image: {path}")
    return image


def write_image(path: Path, image: np.ndarray) -> None:
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not ok:
        raise RuntimeError(f"cannot encode {path}")
    encoded.tofile(path)


def sort_key(path: Path) -> tuple[int, str]:
    try:
        return (int(path.stem), path.name)
    except ValueError:
        return (10**12, path.name)


def expanded_shape(shape: dict, width: int, height: int, depth_ratio: float, padding_ratio: float) -> dict:
    if shape.get("shape_type") != "rectangle" or len(shape.get("points", ())) != 2:
        raise ValueError("only two-point rectangles are supported")
    (x1, y1), (x2, y2) = shape["points"]
    left, right = sorted((float(x1), float(x2)))
    top, bottom = sorted((float(y1), float(y2)))
    face_width, face_height = right - left, bottom - top
    if face_width <= 1 or face_height <= 1:
        raise ValueError("legacy box has no area")

    # The legacy box covers the colour face. Course cubes expose a white,
    # illustrated side below it; expand by a conservative fraction of the
    # face height and leave final edge fitting to human review.
    horizontal_padding = max(2, round(face_width * padding_ratio))
    top_padding = max(1, round(face_height * padding_ratio))
    side_depth = max(4, round(face_height * depth_ratio))
    new_left = max(0, round(left - horizontal_padding))
    new_top = max(0, round(top - top_padding))
    new_right = min(width, round(right + horizontal_padding))
    new_bottom = min(height, round(bottom + side_depth))
    if not (new_left < new_right and new_top < new_bottom):
        raise ValueError("expanded box has no area")
    return {
        "label": shape["label"],
        "points": [[new_left, new_top], [new_right, new_bottom]],
        "group_id": None,
        "shape_type": "rectangle",
        "flags": {"auto_full_block_candidate": True, "needs_full_block_review": True},
    }


def draw_preview(image: np.ndarray, shapes: list[dict]) -> np.ndarray:
    preview = image.copy()
    for shape in shapes:
        (left, top), (right, bottom) = shape["points"]
        label = shape["label"]
        color = CLASS_COLORS.get(label, (255, 255, 255))
        cv2.rectangle(preview, (left, top), (right, bottom), color, 2)
        cv2.putText(
            preview,
            f"{label} REVIEW",
            (left, max(20, top - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            2,
            cv2.LINE_AA,
        )
    return preview


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Legacy-seed LabelMe workspace")
    parser.add_argument("output", type=Path, help="New auto-candidate workspace")
    parser.add_argument("--depth-ratio", type=float, default=0.55)
    parser.add_argument("--padding-ratio", type=float, default=0.05)
    args = parser.parse_args()

    if args.depth_ratio <= 0 or args.padding_ratio < 0:
        parser.error("depth-ratio must be positive and padding-ratio non-negative")
    source = args.source.resolve()
    output = args.output.resolve()
    if not source.is_dir():
        parser.error(f"source does not exist: {source}")
    if output.exists():
        parser.error(f"output already exists; refusing to overwrite: {output}")

    json_paths = sorted(source.glob("*.json"), key=sort_key)
    if not json_paths:
        parser.error(f"no LabelMe JSON files found in {source}")
    preview_dir = output / "previews"
    output.mkdir(parents=True)
    preview_dir.mkdir()
    rows = []
    for json_path in json_paths:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        image_path = source / data["imagePath"]
        image = read_image(image_path)
        height, width = image.shape[:2]
        if (data.get("imageWidth"), data.get("imageHeight")) != (width, height):
            raise ValueError(f"image size mismatch: {json_path}")
        shapes = [
            expanded_shape(shape, width, height, args.depth_ratio, args.padding_ratio)
            for shape in data.get("shapes", [])
        ]
        target_image = output / image_path.name
        target_json = output / json_path.name
        shutil.copy2(image_path, target_image)
        target_data = {
            "version": data.get("version", "5.0.1"),
            "flags": {
                "review_status": "auto_full_block_candidate_needs_review",
                "legacy_seed_only": True,
                "expansion_depth_ratio": args.depth_ratio,
                "expansion_padding_ratio": args.padding_ratio,
            },
            "shapes": shapes,
            "imagePath": target_image.name,
            "imageData": None,
            "imageHeight": height,
            "imageWidth": width,
        }
        target_json.write_text(json.dumps(target_data, ensure_ascii=False, indent=2), encoding="utf-8")
        write_image(preview_dir / image_path.name, draw_preview(image, shapes))
        rows.append(
            {
                "image": image_path.name,
                "candidate_boxes": len(shapes),
                "review_status": "auto_full_block_candidate_needs_review",
                "instruction": "fit each box to the full visible cube; add/remove boxes if needed",
            }
        )

    with (output / "review_manifest.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Created {len(rows)} auto full-block candidates in {output}")


if __name__ == "__main__":
    main()
