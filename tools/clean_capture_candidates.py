"""Make a less cluttered, still unverified LabelMe review workspace.

For a single-colour capture, retain only the highest-confidence box of the
expected class. Mixed captures retain all model boxes for manual correction.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
from collections import Counter
from pathlib import Path


SCORE = re.compile(r"conf=([0-9.]+)")


def score(shape: dict) -> float:
    match = SCORE.search(shape.get("description", ""))
    return float(match.group(1)) if match else 0.0


def clean(source: Path, output: Path) -> Counter:
    if output.exists():
        raise FileExistsError(output)
    rows = []
    counts: Counter = Counter()
    for sample_type in ("positive", "negative"):
        for image in sorted((source / sample_type).rglob("*.jpg")):
            annotation = image.with_suffix(".json")
            data = json.loads(annotation.read_text(encoding="utf-8"))
            expected = data["flags"].get("expected_class", "")
            raw = data["shapes"]
            matching = [shape for shape in raw if shape["label"] == expected]
            if sample_type == "negative":
                selected = []
                priority = "background_review"
            elif expected == "mixed":
                selected = raw
                priority = "mixed_manual_review" if raw else "no_model_boxes"
            else:
                selected = [max(matching, key=score)] if matching else []
                if not selected:
                    priority = "missing_expected_class_box"
                elif len(raw) > 1:
                    priority = "extra_or_wrong_class_boxes_removed"
                else:
                    priority = "check_full_cube_outline"
            data["shapes"] = selected
            data["flags"]["review_status"] = "candidate_needs_manual_review"
            target = output / sample_type / image.parent.name
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(image, target / image.name)
            (target / annotation.name).write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            counts[priority] += 1
            rows.append((priority, sample_type, str(target / image.name), expected,
                         len(raw), len(matching), len(selected)))
    with (output / "review_queue.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("priority", "sample_type", "image", "expected_class",
                         "model_boxes", "expected_class_boxes", "retained_boxes"))
        writer.writerows(sorted(rows))
    (output / "summary.json").write_text(
        json.dumps(dict(counts), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(dict(clean(args.source, args.output)), ensure_ascii=False, indent=2))
