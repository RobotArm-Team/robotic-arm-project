"""Report false detections on the fixed map-negative split for two YOLO models."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from ultralytics import YOLO


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    with (args.dataset / "split_manifest.csv").open(encoding="utf-8-sig", newline="") as stream:
        negatives = [row for row in csv.DictReader(stream) if row["image"].startswith("web_negative_")]
    models = {"baseline_v2": YOLO(str(args.baseline)), "candidate_v3": YOLO(str(args.candidate))}
    rows = []
    summary = {}
    for model_name, model in models.items():
        for row in negatives:
            path = args.dataset / "images" / row["split"] / row["image"]
            result = model.predict(str(path), imgsz=640, conf=0.25, device=0, verbose=False)[0]
            confidences = result.boxes.conf.cpu().tolist() if result.boxes is not None else []
            for threshold in (0.25, 0.50):
                count = sum(value >= threshold for value in confidences)
                rows.append({"model": model_name, "split": row["split"], "image": row["image"],
                             "threshold": threshold, "detection_count": count,
                             "max_confidence": max(confidences, default=0.0)})
        for subset in ("test", "all"):
            for threshold in (0.25, 0.50):
                selected = [row for row in rows if row["model"] == model_name and row["threshold"] == threshold
                            and (subset == "all" or row["split"] == "test")]
                summary[f"{model_name}_{subset}_{threshold}"] = {
                    "images": len(selected), "false_positive_images": sum(row["detection_count"] > 0 for row in selected),
                    "false_positive_boxes": sum(row["detection_count"] for row in selected)}
    args.output.mkdir(parents=True)
    with (args.output / "map_negative_predictions.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
