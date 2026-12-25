"""Create a LabelMe review workspace for complete-block reannotation.

Legacy YOLO boxes are copied only as editable starting candidates. Every box
must be resized to the complete visible cube before the workspace can be used
for formal training.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from pathlib import Path

import cv2
import numpy as np


CLASS_NAMES = ("recyclable", "hazardous", "kitchen", "other")
SPLITS = ("train", "val", "test")


def read_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot decode image: {path}")
    return image


def sort_key(path: Path) -> tuple[int, str]:
    try:
        return (int(path.stem), path.name)
    except ValueError:
        return (10**12, path.name)


def yolo_shapes(label_path: Path, width: int, height: int) -> list[dict]:
    shapes = []
    for line_number, line in enumerate(label_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 5:
            raise ValueError(f"invalid YOLO line in {label_path}:{line_number}")
        class_id = int(fields[0])
        if not 0 <= class_id < len(CLASS_NAMES):
            raise ValueError(f"invalid class ID in {label_path}:{line_number}")
        center_x, center_y, box_width, box_height = map(float, fields[1:])
        left = max(0, round((center_x - box_width / 2) * width))
        top = max(0, round((center_y - box_height / 2) * height))
        right = min(width, round((center_x + box_width / 2) * width))
        bottom = min(height, round((center_y + box_height / 2) * height))
        if not (left < right and top < bottom):
            raise ValueError(f"invalid box in {label_path}:{line_number}")
        shapes.append(
            {
                "label": CLASS_NAMES[class_id],
                "points": [[left, top], [right, bottom]],
                "group_id": None,
                "shape_type": "rectangle",
                "flags": {"needs_full_block_review": True},
            }
        )
    return shapes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("processed", type=Path, help="Existing YOLO dataset root")
    parser.add_argument("output", type=Path, help="New LabelMe review workspace")
    args = parser.parse_args()

    processed = args.processed.resolve()
    output = args.output.resolve()
    if not processed.is_dir():
        parser.error(f"processed dataset does not exist: {processed}")
    if output.exists():
        parser.error(f"output already exists; refusing to overwrite: {output}")

    images: list[tuple[str, Path]] = []
    for split in SPLITS:
        image_dir = processed / "images" / split
        for image_path in sorted(image_dir.glob("*.jpg"), key=sort_key):
            images.append((split, image_path))
    if not images:
        parser.error(f"no JPG files under {processed / 'images'}")

    output.mkdir(parents=True)
    rows = []
    for source_split, image_path in images:
        label_path = processed / "labels" / source_split / f"{image_path.stem}.txt"
        if not label_path.is_file():
            raise ValueError(f"missing YOLO label: {label_path}")
        image = read_image(image_path)
        height, width = image.shape[:2]
        shapes = yolo_shapes(label_path, width, height)
        target_image = output / image_path.name
        target_json = output / f"{image_path.stem}.json"
        shutil.copy2(image_path, target_image)
        target_json.write_text(
            json.dumps(
                {
                    "version": "5.0.1",
                    "flags": {
                        "review_status": "pending_full_block_review",
                        "legacy_seed_only": True,
                    },
                    "shapes": shapes,
                    "imagePath": target_image.name,
                    "imageData": None,
                    "imageHeight": height,
                    "imageWidth": width,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        rows.append(
            {
                "image": target_image.name,
                "legacy_split": source_split,
                "seed_boxes": len(shapes),
                "review_status": "pending_full_block_review",
                "instruction": "resize every seed box to the complete visible cube; add/remove boxes as needed",
            }
        )

    with (output / "review_manifest.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Created {len(rows)} pending LabelMe review pairs in {output}")


if __name__ == "__main__":
    main()
