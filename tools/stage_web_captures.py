"""Stage web camera captures, using the top-level folder as the sample type.

The source is read-only. Positive images without annotations stay in a separate
missing-json folder; no empty positive labels are invented for training.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from collections import Counter
from pathlib import Path


CLASSES = {"蓝色": "recyclable", "红色": "hazardous", "绿色": "kitchen", "黄色": "other", "多色块": "mixed"}


def stage(source: Path, output: Path) -> Counter:
    if output.exists():
        raise FileExistsError(f"output already exists: {output}")
    rows = []
    counts: Counter = Counter()
    jobs = (("正样本", "positive"), ("负样本", "negative"))
    for folder, sample_type in jobs:
        root = source / folder
        if not root.is_dir():
            raise FileNotFoundError(root)
        for image in sorted(root.rglob("*.jpg")):
            category = image.parent.name
            if sample_type == "positive" and category not in CLASSES:
                raise ValueError(f"unknown positive category: {image}")
            annotation = image.with_suffix(".json")
            data = None
            if annotation.exists():
                data = json.loads(annotation.read_text(encoding="utf-8"))
                if not isinstance(data.get("shapes"), list):
                    raise ValueError(f"invalid shapes: {annotation}")
                if sample_type == "negative" and data["shapes"]:
                    raise ValueError(f"negative image has object boxes; review first: {annotation}")
            elif sample_type == "negative":
                raise FileNotFoundError(f"negative image has no JSON: {annotation}")

            status = "paired" if data is not None else "missing_json"
            subdir = Path(sample_type) / (category if sample_type == "positive" else "background")
            if status == "missing_json":
                subdir = Path("missing_json") / category
            target_dir = output / subdir
            target_dir.mkdir(parents=True, exist_ok=True)
            target_image = target_dir / image.name
            if target_image.exists():
                raise FileExistsError(f"duplicate image name: {target_image}")
            shutil.copy2(image, target_image)

            original_type = ""
            if data is not None:
                flags = data.setdefault("flags", {})
                original_type = flags.get("capture_type", "")
                flags["capture_type"] = sample_type
                flags["expected_class"] = CLASSES[category] if sample_type == "positive" else "background"
                flags["review_status"] = (
                    "pending_complete_block_annotation" if sample_type == "positive" else "pending_background_review"
                )
                data["imagePath"] = image.name
                (target_dir / annotation.name).write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                if sample_type == "negative" and original_type != "negative":
                    counts["negative_metadata_corrected"] += 1
                if sample_type == "positive" and not data["shapes"]:
                    counts["positive_unannotated"] += 1
            counts[f"{sample_type}_{status}"] += 1
            rows.append((str(image), str(target_image), sample_type, category, original_type, status))

    with (output / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("source_image", "staged_image", "sample_type", "category", "original_capture_type", "status"))
        writer.writerows(rows)
    (output / "summary.json").write_text(
        json.dumps(dict(counts), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(dict(stage(args.source, args.output)), ensure_ascii=False, indent=2))
