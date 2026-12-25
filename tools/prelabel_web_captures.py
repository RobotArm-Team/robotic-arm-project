"""Create review-only full-block LabelMe candidates from staged web captures."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO


CLASSES = ("recyclable", "hazardous", "kitchen", "other")


def read_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot decode image: {path}")
    return image


def run(source: Path, output: Path, model_path: Path, confidence: float) -> None:
    if output.exists():
        raise FileExistsError(output)
    model = YOLO(str(model_path))
    names = tuple(model.names[index] for index in range(4))
    if names != CLASSES:
        raise ValueError(f"model class order mismatch: {names}")
    rows = []
    for sample_type in ("positive", "negative"):
        for image_path in sorted((source / sample_type).rglob("*.jpg")):
            annotation_path = image_path.with_suffix(".json")
            data = json.loads(annotation_path.read_text(encoding="utf-8"))
            image = read_image(image_path)
            result = model.predict(image, device="cpu", conf=confidence, verbose=False)[0]
            predictions = []
            for box in result.boxes:
                class_id = int(box.cls[0])
                x1, y1, x2, y2 = map(float, box.xyxy[0].cpu().tolist())
                predictions.append((CLASSES[class_id], float(box.conf[0]), x1, y1, x2, y2))
            target_dir = output / sample_type / image_path.parent.name
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(image_path, target_dir / image_path.name)
            if sample_type == "positive":
                data["shapes"] = [
                    {"label": label, "points": [[x1, y1], [x2, y2]], "group_id": None,
                     "description": f"model candidate conf={score:.3f}; verify full cube", "shape_type": "rectangle", "flags": {}}
                    for label, score, x1, y1, x2, y2 in predictions
                ]
                data["flags"]["review_status"] = "model_candidate_needs_full_block_review"
            else:
                data["shapes"] = []
                data["flags"]["review_status"] = "pending_background_review"
            (target_dir / annotation_path.name).write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            rows.append((sample_type, str(image_path), len(predictions),
                         ";".join(f"{label}:{score:.3f}" for label, score, *_ in predictions)))
    with (output / "model_candidates.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("sample_type", "source_image", "prediction_count", "predictions"))
        writer.writerows(rows)
    print(f"review candidates: {sum(row[0] == 'positive' for row in rows)} positive, "
          f"{sum(row[0] == 'negative' for row in rows)} negative")
    print(f"positive with no model boxes: {sum(row[0] == 'positive' and row[2] == 0 for row in rows)}")
    print(f"negative with model false-positive candidates: "
          f"{sum(row[0] == 'negative' and row[2] > 0 for row in rows)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--confidence", type=float, default=0.25)
    args = parser.parse_args()
    run(args.source, args.output, args.model, args.confidence)
