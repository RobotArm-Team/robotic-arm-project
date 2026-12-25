"""Render staged LabelMe candidates as contact sheets for human review."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


COLORS = {"recyclable": (255, 120, 0), "hazardous": (40, 40, 230), "kitchen": (30, 160, 30), "other": (0, 180, 230)}


def render(root: Path, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for category in sorted((root / "positive").iterdir()):
        if not category.is_dir():
            continue
        images = sorted(category.glob("*.jpg"))
        cols = 5
        tile_w, tile_h = 320, 264
        rows = (len(images) + cols - 1) // cols
        sheet = np.full((rows * tile_h, cols * tile_w, 3), 245, np.uint8)
        for index, image_path in enumerate(images):
            image = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError(image_path)
            data = json.loads(image_path.with_suffix(".json").read_text(encoding="utf-8"))
            preview = cv2.resize(image, (tile_w, 240))
            sx, sy = tile_w / image.shape[1], 240 / image.shape[0]
            for shape in data["shapes"]:
                (x1, y1), (x2, y2) = shape["points"]
                color = COLORS[shape["label"]]
                pt1, pt2 = (round(x1 * sx), round(y1 * sy)), (round(x2 * sx), round(y2 * sy))
                cv2.rectangle(preview, pt1, pt2, color, 2)
                cv2.putText(preview, shape["label"][:3], (pt1[0], max(12, pt1[1] - 3)),
                            cv2.FONT_HERSHEY_SIMPLEX, .38, color, 1)
            x, y = index % cols * tile_w, index // cols * tile_h
            sheet[y:y + 240, x:x + tile_w] = preview
            name = image_path.stem.rsplit("_", 1)[-1]
            text = f"{category.name} {name}: {len(data['shapes'])} boxes"
            cv2.putText(sheet, text, (x + 5, y + 257), cv2.FONT_HERSHEY_SIMPLEX, .48, (0, 0, 0), 1)
        path = output / f"{category.name}.jpg"
        cv2.imencode(".jpg", sheet)[1].tofile(str(path))
        print(f"{path}: {len(images)} images")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.source, args.output)
