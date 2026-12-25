"""Validate the four-class image/label layout exported by prepare_yolo_dataset."""
import argparse
from pathlib import Path

import yaml


def check(data_path: Path):
    cfg = yaml.safe_load(data_path.read_text(encoding="utf-8"))
    names = cfg["names"]
    if isinstance(names, dict):
        names = [names[i] for i in range(len(names))]
    if names != ["recyclable", "hazardous", "kitchen", "other"]:
        raise ValueError("unexpected class order")
    root = data_path.parent / cfg.get("path", ".")
    counts = {}
    for split in ("train", "val", "test"):
        folder = root / cfg[split]
        if folder.parent.name != "images":
            raise ValueError(f"expected images/<split>: {folder}")
        images = [p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"} and p.is_file()]
        if not images:
            raise ValueError(f"empty split: {split}")
        for image in images:
            label = folder.parent.parent / "labels" / folder.name / (image.stem + ".txt")
            for number, line in enumerate(label.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    cls, *box = line.split()
                    x, y, w, h = map(float, box)
                    if cls not in {"0", "1", "2", "3"} or not (
                        0 < w <= 1 and 0 < h <= 1 and
                        w/2 - 1e-6 <= x <= 1 - w/2 + 1e-6 and
                        h/2 - 1e-6 <= y <= 1 - h/2 + 1e-6
                    ):
                        raise ValueError
                except ValueError as exc:
                    raise ValueError(f"invalid box: {label}:{number}") from exc
        counts[split] = len(images)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    print(check(parser.parse_args().data))
