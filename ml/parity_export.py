"""Write simulated traces + the Python hybrid detector's output (for BOTH exported models) to
ml/_cache/parity.json for `node ml/parity_check.js`."""
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ml import data  # noqa: E402
from ml.hybrid import HybridDetector  # noqa: E402

out = []
for fname in ("ml_model.json", "ml_model_v1.json", "ml_model_v3.json"):
    model = json.load(open(os.path.join(ROOT, "static", fname)))
    rng = np.random.default_rng(2024)
    for kind in data.KINDS3:
        for i in range(6):
            cfg = (data.CFG_ID, data.CFG_SHIFT, data.CFG_WIDE, data.CFG_UNSEEN)[i % 4]
            t, a, gt, gv = data.make(kind, rng, cfg)
            samples = [(round(x, 4), round(y, 5), v) for (x, y, v) in data.T.merge(t, a, gt, gv)]
            det = HybridDetector(model)
            ev = None
            for (ts, av, v) in samples:
                r = det.push(ts, av, v)
                ev = ev or r
            out.append({"model": fname, "kind": kind, "samples": [list(x) for x in samples],
                        "expected_event": ev, "candidates": det.candidates})
os.makedirs(os.path.join(ROOT, "ml", "_cache"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "ml", "_cache", "parity.json"), "w"))
print(f"wrote {len(out)} traces")
