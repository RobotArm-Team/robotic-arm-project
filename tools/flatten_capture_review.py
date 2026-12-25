"""Flatten the review queue to ASCII filenames for annotation applications."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from pathlib import Path


def flatten(source: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    rows = []
    for sample_type in ("positive", "negative"):
        for category in sorted((source / sample_type).iterdir()):
            if not category.is_dir():
                continue
            for index, image in enumerate(sorted(category.glob("*.jpg")), 1):
                data = json.loads(image.with_suffix(".json").read_text(encoding="utf-8"))
                label = data["flags"]["expected_class"]
                stem = f"web_{sample_type}_{label}_{index:04d}"
                target_image = output / f"{stem}.jpg"
                shutil.copy2(image, target_image)
                data["imagePath"] = target_image.name
                (output / f"{stem}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                rows.append((str(image), target_image.name, sample_type, category.name,
                             label, len(data["shapes"])))
    with (output / "source_manifest.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("source_image", "review_image", "sample_type", "source_folder",
                         "expected_class", "candidate_boxes"))
        writer.writerows(rows)
    print(f"{len(rows)} JPG/JSON pairs staged at {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    flatten(args.source, args.output)
