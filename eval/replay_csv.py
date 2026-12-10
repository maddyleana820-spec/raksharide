"""Replay a trace recorded on the phone page (Record button) through the detector.

CSV columns: t,ax,ay,az,speed_kmh   (speed_kmh may be empty)

    python eval/replay_csv.py my_drop_test.csv
"""
import csv
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from detector import CrashDetector  # noqa: E402


def main(path):
    det = CrashDetector()
    n, peak, event = 0, 0.0, None
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            t = float(row["t"])
            a = math.sqrt(float(row["ax"]) ** 2 + float(row["ay"]) ** 2 + float(row["az"]) ** 2)
            v = float(row["speed_kmh"]) if row.get("speed_kmh") not in (None, "") else None
            n += 1
            peak = max(peak, a / 9.80665)
            ev = det.push(t, a, v)
            if ev and not event:
                event = ev
    print(f"{path}: {n} samples, peak {peak:.1f} g")
    print("ALERT:" if event else "no alert", event or "")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
