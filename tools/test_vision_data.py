import json

import pytest

from tools.stage_web_captures import stage
from tools.training_preflight import check


def test_stage_corrects_metadata_without_changing_source(tmp_path):
    positive = tmp_path / "正样本" / "红色"
    negative = tmp_path / "负样本"
    positive.mkdir(parents=True)
    negative.mkdir()
    (positive / "a.jpg").touch()
    (negative / "b.jpg").touch()
    original = negative / "b.json"
    original.write_text('{"flags":{"capture_type":"positive"},"shapes":[]}')
    out = tmp_path / "out"
    counts = stage(tmp_path, out)
    assert counts["negative_metadata_corrected"] == 1
    assert (out / "missing_json" / "红色" / "a.jpg").exists()
    assert json.loads(next(out.rglob("b.json")).read_text(encoding="utf-8"))["flags"]["capture_type"] == "negative"
    assert json.loads(original.read_text())["flags"]["capture_type"] == "positive"
    original.write_text('{"shapes":[{}]}')
    with pytest.raises(ValueError, match="object boxes"):
        stage(tmp_path, tmp_path / "new")


def test_preflight_checks_all_splits_and_accepts_background(tmp_path):
    data = tmp_path / "data.yaml"
    data.write_text("names: [recyclable, hazardous, kitchen, other]\n"
                    "train: images/train\nval: images/val\ntest: images/test\n")
    for split in ("train", "val", "test"):
        images = tmp_path / "images" / split
        labels = tmp_path / "labels" / split
        images.mkdir(parents=True)
        labels.mkdir(parents=True)
        (images / "sample.jpg").touch()
        label = labels / "sample.txt"
        label.write_text("" if split == "val" else "1 .5 .5 .2 .2")
    assert check(data) == {"train": 1, "val": 1, "test": 1}
    for bad in ("0 nan .2 .1 .1", "4 .5 .5 .2 .2", "1 .9 .5 .6 .6", "0 .5"):
        label.write_text(bad)
        with pytest.raises(ValueError, match="invalid box"):
            check(data)
    label.unlink()
    with pytest.raises(FileNotFoundError):
        check(data)
    (images / "sample.jpg").unlink()
    with pytest.raises(ValueError, match="empty split"):
        check(data)
