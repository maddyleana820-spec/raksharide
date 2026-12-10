"""Evaluate integrations/camera_worker.py on SYNTHETIC clips.   python eval/camera_eval.py [N_per_scenario]
Writes eval/CAMERA_RESULTS.md. SYNTHETIC rectangles: this checks the logic, NOT real-camera accuracy."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "integrations"))
import synth_video as sv  # noqa: E402
from camera_worker import SceneAnalyzer  # noqa: E402


def run(kind, seed):
    an, evs = SceneAnalyzer(), []
    for t, fr in sv.clip(kind, seed):
        evs += an.process(fr, t)
    return evs


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    rows, res = [], {}
    for kind in sv.SCENARIOS:
        coll = stop = 0
        delays = []
        for s in range(n):
            ev = run(kind, 1000 + s)
            c = [e for e in ev if e["event_type"] == "collision"]
            coll += bool(c)
            stop += any(e["event_type"] == "stopped_vehicle" for e in ev)
            if c:
                delays.append(c[0]["t"])
        res[kind] = coll / n
        rows.append(f"| {kind}{' (CRASH)' if kind in sv.CRASH else ''} | {coll / n:.0%} | {stop / n:.0%} |")
    out = ["# Camera worker - evaluation on SYNTHETIC video", "",
           f"{n} randomised clips per scenario (rectangles on a grey road, seeds 1000+). **Not real footage.** "
           "A real camera adds rain, night glare, shadows, occlusion, camera shake and dense traffic that none of this models.", "",
           "| Scenario | 'collision' alert rate | 'stopped_vehicle' (log only) |", "|---|---|---|", *rows, "",
           "Crashes: want high in the first column. Everything else: want 0% in the first column "
           "(`traffic_stop` and `slow_queue` legitimately produce 'stopped_vehicle' log entries; the server never opens an incident for those).", ""]
    open(os.path.join(ROOT, "eval", "CAMERA_RESULTS.md"), "w").write("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main()
