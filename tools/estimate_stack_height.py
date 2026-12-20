"""CPU-only stack estimator calibrated for the December 640x480 view."""
import csv
import argparse
import time
from collections import deque
from urllib.request import urlopen
from pathlib import Path
import cv2
import numpy as np

cv2.ocl.setUseOpenCL(False)


def estimate(image):
    if image is None or image.shape != (480, 640, 3):
        return "unknown"
    pixels = image.astype(np.float32)

    def edge(y):
        band = pixels[y:y+8]
        return np.abs(band[:, 205:420] - band[:, 201:416]).mean((0, 2)).max()

    # Require evidence of a block at the fixed base. No empty-table calibration yet.
    if min(edge(310), edge(230)) < 25:
        return "unknown"
    if edge(50) < 25:
        return 1 if edge(110) < 25 else 2
    # The top is cropped. The left edge of a top face runs outward,
    # while a front face usually narrows toward the bottom.
    gray = cv2.cvtColor(image[:65, 120:490], cv2.COLOR_BGR2GRAY)
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return "unknown"
    sides = [(min(x, u), (u-x)*50/(v-y)) for x,y,u,v in lines.reshape(-1,4)
             if abs(v-y)>27 and abs(x-u)<18 and 45 < min(x,u) < 150]
    if not sides:
        return "unknown"
    slope = min(sides)[1]
    return 4 if slope > 2 else 3 if slope < 1.5 else "unknown"


def live(url, preview, limit):
    recent = deque(maxlen=5)
    count = 0
    try:
        while not limit or count < limit:
            count += 1
            try:
                with urlopen(url, timeout=2) as response:
                    data = response.read()
                frame = cv2.imdecode(np.frombuffer(data, np.uint8), 1) if data else None
                if frame is None or frame.shape != (480, 640, 3):
                    raise ValueError("Expected 640x480 JPEG")
                raw = estimate(frame)
            except (OSError, ValueError, cv2.error) as error:
                recent.clear()
                print("stable=unknown", error, flush=True)
                if preview:
                    cv2.destroyAllWindows()
                time.sleep(.5)
                continue
            recent.append(raw)
            stable = raw if len(recent) == 5 and recent.count(raw) >= 4 else "unknown"
            status = f"raw={raw}  stable={stable}"
            print(status, flush=True)
            if preview:
                cv2.putText(frame, status, (10,455), cv2.FONT_HERSHEY_SIMPLEX,
                            .75, (0,0,255), 2)
                cv2.imshow("Stack height - Q to quit", frame)
                if cv2.waitKey(1) & 255 in (81, 113):
                    break
            time.sleep(.15)
    except KeyboardInterrupt:
        pass
    finally:
        if preview:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("csv_path", nargs="?", type=Path)
    parser.add_argument("--frame-url")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--max-frames", type=int, default=0)
    args = parser.parse_args()
    if args.frame_url and not (args.folder or args.csv_path):
        live(args.frame_url, args.preview, args.max_frames)
    elif args.folder and args.csv_path and not args.frame_url and args.folder.is_dir():
        with args.csv_path.open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.writer(out)
            writer.writerow(["file", "layers"])
            for path in sorted(args.folder.glob("*.jpg")):
                result = estimate(cv2.imdecode(np.fromfile(path, np.uint8), 1))
                writer.writerow([path.name, result])
                print(path.name, result)
    else:
        parser.error("Supply --frame-url URL or INPUT_FOLDER OUTPUT.csv")
