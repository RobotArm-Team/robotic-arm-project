"""Create a contact sheet from annotated YOLO prediction images."""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import cv2
import numpy as np


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory of annotated JPG images")
    parser.add_argument("output", type=Path, help="Output JPG path")
    parser.add_argument("--columns", type=int, default=5)
    parser.add_argument("--width", type=int, default=320)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    images = sorted(args.source.glob("*.jpg"), key=lambda path: int(path.stem))
    if not images:
        raise SystemExit(f"No JPG images found in {args.source}")
    if args.columns < 1 or args.width < 1:
        raise SystemExit("columns and width must be positive")

    first = cv2.imread(str(images[0]))
    if first is None:
        raise SystemExit(f"Cannot read {images[0]}")
    height = round(args.width * first.shape[0] / first.shape[1])
    rows = math.ceil(len(images) / args.columns)
    canvas = np.full((rows * height, args.columns * args.width, 3), 245, dtype=np.uint8)

    for index, path in enumerate(images):
        image = cv2.imread(str(path))
        if image is None:
            raise SystemExit(f"Cannot read {path}")
        image = cv2.resize(image, (args.width, height), interpolation=cv2.INTER_AREA)
        row, column = divmod(index, args.columns)
        top, left = row * height, column * args.width
        canvas[top : top + height, left : left + args.width] = image

    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(args.output), canvas):
        raise SystemExit(f"Cannot write {args.output}")
    print(f"Wrote {args.output} ({len(images)} images)")


if __name__ == "__main__":
    main()
