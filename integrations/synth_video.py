"""SYNTHETIC traffic-camera clips (drawn rectangles on a grey road) used to test integrations/camera_worker.py.

!! These are NOT real videos. A rectangle that stops is far easier to spot than a real vehicle in rain at night.
!! Passing these clips shows the worker's LOGIC works end to end; it says nothing about real CCTV accuracy.
"""
import numpy as np

W, H, FPS = 320, 180, 5
SCENARIOS = ["collision_rear", "collision_tbone", "collision_lowcontrast", "overtake", "traffic_stop", "slow_queue", "free_flow", "lighting_drift"]
CRASH = ("collision_rear", "collision_tbone", "collision_lowcontrast")
MIN_CONTRAST = 40        # grey-level gap between a vehicle and the road; 'collision_lowcontrast' uses 8-22 on purpose


def _car(rng, y, x, vx, vy=0.0, w=None, h=None, road=100, contrast=None):
    """A vehicle whose grey level differs from the road by `contrast` (random sign, random hue)."""
    gap = contrast if contrast is not None else MIN_CONTRAST + rng.uniform(0, 80)
    g = road + gap if (road + gap <= 245 and rng.random() < 0.5) or road - gap < 5 else road - gap
    tint = rng.integers(-12, 13, 3)
    return {"x": float(x), "y": float(y), "vx": vx, "vy": vy, "w": w or int(rng.integers(30, 42)),
            "h": h or int(rng.integers(15, 21)), "col": tuple(int(np.clip(g + k, 0, 255)) for k in tint), "dead": False}


def clip(kind, seed, dur=26.0):
    """Yield (t_seconds, BGR frame uint8). The first 4 s are an EMPTY road so a background model can learn."""
    rng = np.random.default_rng(seed)
    base = np.full((H, W, 3), rng.integers(95, 125), np.uint8)
    base[70:110] = base[70:110] - 18                                    # darker carriageway
    road = int(base[90, 5, 0]) - 0
    kw = {"road": road}
    if kind == "collision_lowcontrast":
        kw["contrast"] = float(rng.uniform(8, 22))
    base[89:91, ::24] = 200                                             # lane dashes
    cars, events = [], []                                               # events: (t, fn)
    t0 = 4.0 + rng.uniform(0.0, 1.0)
    if kind in ("collision_rear", "collision_lowcontrast"):
        a = _car(rng, 90, rng.uniform(150, 190), rng.uniform(30, 45), **kw)
        b = _car(rng, 90, -20, rng.uniform(100, 135), **kw)
        cars += [a, b]
        tc = (a["x"] - b["x"] - (a["w"] + b["w"]) / 2) / (b["vx"] - a["vx"])
        events.append((t0 + tc, lambda: [c.update(vx=0.0, vy=0.0) for c in (a, b)]))
    elif kind == "collision_tbone":
        a = _car(rng, 90, 20, rng.uniform(70, 100), **kw)
        b = _car(rng, -10, 0, 0.0, rng.uniform(45, 65), w=18, h=30, **kw)
        cars += [a, b]
        tc = 3.0
        b["x"] = a["x"] + a["vx"] * (t0 + tc - t0) + rng.uniform(-5, 5)
        b["y"] = 90 - b["vy"] * tc
        events.append((t0 + tc, lambda: [c.update(vx=0.0, vy=0.0) for c in (a, b)]))
    elif kind == "overtake":
        a = _car(rng, 92, 120, rng.uniform(40, 55), **kw)
        b = _car(rng, 84, -20, rng.uniform(95, 120), **kw)                    # passes close: blobs MERGE for a moment
        cars += [a, b]
    elif kind == "traffic_stop":
        a = _car(rng, 90, -20, rng.uniform(70, 100), **kw)
        cars.append(a)
        events.append((t0 + rng.uniform(0.5, 2.0), lambda: a.update(vx=0.0)))
    elif kind == "slow_queue":
        for i in range(3):
            cars.append(_car(rng, 90, 20 + i * 60 + rng.uniform(-5, 5), rng.uniform(6, 12), **kw))
    elif kind in ("free_flow", "lighting_drift"):
        cars.append(_car(rng, 78, -20, rng.uniform(60, 90), **kw))
        cars.append(_car(rng, 102, 340, -rng.uniform(60, 90), w=34, h=16, **kw))
    else:
        raise ValueError(kind)
    n = int(dur * FPS)
    for i in range(n):
        t = i / FPS
        for (te, fn) in events:
            if te <= t < te + 1.0 / FPS:
                fn()
        f = base.astype(np.float32)
        if kind == "lighting_drift":
            f *= 1.0 + 0.12 * np.sin(t / 6.0)                           # slow global brightness change
        if t >= t0 - 1.0:
            for c in cars:
                c["x"] += c["vx"] / FPS
                c["y"] += c["vy"] / FPS
                x0, y0 = int(c["x"] - c["w"] / 2), int(c["y"] - c["h"] / 2)
                xa, ya, xb, yb = max(x0, 0), max(y0, 0), min(x0 + c["w"], W), min(y0 + c["h"], H)
                if xb > xa and yb > ya:
                    f[ya:yb, xa:xb] = c["col"]
        f += rng.normal(0, 2.0, f.shape)                                # sensor noise
        yield t, np.clip(f, 0, 255).astype(np.uint8)
