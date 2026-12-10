"""Write a few traces + the Python detector's verdict to eval/parity.json so that
`node eval/parity_check.js` can confirm the JS port behaves identically."""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from detector import CrashDetector  # noqa: E402
from traces import KINDS, make_trace, merge  # noqa: E402

rng = np.random.default_rng(123)
out = []
for kind in KINDS:
    for _ in range(6):
        samples = merge(*make_trace(kind, rng))
        det = CrashDetector()
        ev = None
        for (t, a, v) in samples:
            ev = det.push(t, a, v)
            if ev:
                break
        out.append({"kind": kind, "samples": [[round(t, 4), round(a, 5), v] for (t, a, v) in samples],
                    "expected": ev})
with open(os.path.join(HERE, "parity.json"), "w") as f:
    json.dump(out, f)
print(f"wrote {len(out)} traces to eval/parity.json")
