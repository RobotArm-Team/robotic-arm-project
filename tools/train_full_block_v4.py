"""Train the v4 detector after validating the exported dataset."""
import argparse
from pathlib import Path

from training_preflight import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--device", required=True, help="cpu or an explicit GPU index")
    parser.add_argument("--model", type=Path, default=Path("models/block-full-v3-map32-best.pt"))
    args = parser.parse_args()
    if args.device != "cpu" and not args.device.isdecimal():
        parser.error("specify cpu or a nonnegative GPU index")
    data = args.data.resolve(strict=True)
    print(check(data))
    from ultralytics import YOLO

    model = YOLO(str(args.model.resolve(strict=True)))
    model.train(data=str(data), epochs=100, imgsz=640, batch=16, workers=0,
                project="artifacts/training", name="full-block-v4-corners-r1",
                seed=20261220, deterministic=True, device=args.device)


if __name__ == "__main__":
    main()
