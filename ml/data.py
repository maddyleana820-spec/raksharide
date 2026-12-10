"""Labelled SYNTHETIC trace datasets for the learned detector (domain-randomised).

!! SIMULATED. Built on eval/traces.py (+ 4 extra scenario families). Nothing here is
!! real crash data. Read ml/RESULTS.md for what the numbers can and cannot tell you.

Families
  crash (label 1): crash_high, crash_mid, crash_low, crash_slide (long scrape), crash_nogps (GPS lost at impact)
  not a crash (0): drop_stationary, drop_walking, speed_bump, pothole, hard_brake, tossed_in_car,
                   normal_ride, rough_road, pocket_run, phone_off_mount

phone_off_mount is generated with EXACTLY the same parameters as crash_mid (the phone's own speed
drops to 0 either way). It is IRREDUCIBLY AMBIGUOUS from phone sensors alone: no model can
separate it from a crash, and any apparent separation would be an artefact of my generator.
"""
import multiprocessing as mp
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "eval"))
import traces as T  # noqa: E402
from detector import CrashDetector  # noqa: E402
from ml.hybrid import HybridDetector  # noqa: E402

G, HZ = T.G, T.HZ
POS = ["crash_high", "crash_mid", "crash_low", "crash_slide", "crash_nogps"]
NEG = ["drop_stationary", "drop_walking", "speed_bump", "pothole", "hard_brake", "tossed_in_car",
       "normal_ride", "rough_road", "pocket_run", "phone_off_mount"]
AMBIGUOUS = "phone_off_mount"
KINDS = POS + NEG                                       # the 15 families models v1 and v2 were built on (frozen)
# v3 adds 5 harder families. Hard negatives are things that really do resemble a crash for a short while.
POS3 = POS + ["crash_rollover"]
NEG3 = NEG + ["speed_bump_series", "curb_hit", "railway_crossing", "emergency_stop_jolt"]
KINDS3 = KINDS + ["crash_rollover", "speed_bump_series", "curb_hit", "railway_crossing", "emergency_stop_jolt"]
NEW_KINDS = KINDS3[len(KINDS):]

# smooth = moving-average width in samples (a soft mount / low-pass sensor smears short spikes)
# clip   = accelerometer full-scale in g (cheap phone MEMS parts saturate; 8 g is common)
CFG_ID = dict(gain=(0.75, 1.25), anoise=(0.0, 0.4), gnoise=(0.0, 1.5), lat=(-0.2, 0.8), drop_p=0.15)       # v1 training range
CFG_SHIFT = dict(gain=(0.5, 0.7), anoise=(0.4, 0.8), gnoise=(2.0, 3.5), lat=(1.0, 2.0), drop_p=0.4)      # v1 "shifted" test
# v2 training range: deliberately wide (covers CFG_ID and CFG_SHIFT) + smoothing + saturation
CFG_WIDE = dict(gain=(0.4, 1.4), anoise=(0.0, 0.9), gnoise=(0.0, 3.5), lat=(-0.2, 2.0), drop_p=0.3,
                smooth=(1, 3), clip=(8.0, 16.0))
# UNSEEN test: every knob outside (or at the harsh edge of) the v2 training range
CFG_UNSEEN = dict(gain=(0.3, 0.5), anoise=(0.7, 1.1), gnoise=(3.0, 4.5), lat=(1.8, 2.8), drop_p=0.5,
                  smooth=(4, 5), clip=(6.0, 8.0))


def _gps(t, v, dur, rng):
    phase = rng.uniform(0, 1)
    gt = np.arange(phase, dur, 1.0)
    gv = np.clip(np.interp(gt - 0.5, t, v) + rng.normal(0, 1.0, len(gt)), 0, None)
    return gt, gv


def _ext(kind, rng, dur=26.0):
    n = int(dur * HZ)
    t = np.arange(n) / HZ
    te = rng.uniform(10.0, 13.0)
    ride = lambda v0: 0.25 + 0.012 * v0  # noqa: E731
    if kind == "crash_slide":
        v0, pk, dec = rng.uniform(15, 40), rng.uniform(3, 6), rng.uniform(2.5, 4.5)
        v = np.where(t < te, v0, np.clip(v0 * (1 - (t - te) / dec), 0, None))
        sig = np.where(t < te, ride(v0), 0.05)
        scrape = (t > te) & (t < te + dec + 0.5)
        sig[scrape] = 0.05 + 2.0 * np.exp(-(t[scrape] - te) / 1.5)
        a = G + rng.normal(0, 1, n) * sig
        T._spike(a, t, te, pk)
        T._spike(a, t, te + rng.uniform(0.2, 0.6), pk * 0.6)
    elif kind == "rough_road":
        v0 = rng.uniform(20, 50)
        v = np.full(n, v0)
        a = G + rng.normal(0, 1, n) * rng.uniform(1.2, 2.5)
        for _ in range(rng.integers(4, 9)):
            T._spike(a, t, te + rng.uniform(0, 10), rng.uniform(2.5, 4.5))
    elif kind == "pocket_run":
        v0 = rng.uniform(8, 12)
        v = np.full(n, v0)
        a = G + rng.normal(0, 1, n) * 1.0
        for tc in np.arange(te - 5, te + 7, 0.36):
            T._spike(a, t, tc + rng.normal(0, 0.05), rng.uniform(2.5, 4.0))
    else:
        raise ValueError(kind)
    gt, gv = _gps(t, v, dur, rng)
    return t, a, gt, gv


def _ext3(kind, rng, dur=26.0):
    """v3 families. Same conventions as eval/traces.py: 50 Hz accelerometer, 1 Hz GPS speed, event time te."""
    n = int(dur * HZ)
    t = np.arange(n) / HZ
    te = rng.uniform(10.0, 13.0)
    ride = lambda v0: 0.25 + 0.012 * v0  # noqa: E731
    sig, spikes, base = None, [], G
    if kind == "crash_rollover":                         # 3-5 impacts while tumbling, then still
        v0, dec = rng.uniform(20, 60), rng.uniform(1.5, 3.5)
        v = np.where(t < te, v0, np.clip(v0 * (1 - (t - te) / dec), 0, None))
        sig = np.where(t < te, ride(v0), 0.04)
        tum = (t > te) & (t < te + 3.5)
        sig[tum] = 2.5 * np.exp(-(t[tum] - te) / 1.2)
        tc, pk = te, rng.uniform(5, 10)
        for _ in range(int(rng.integers(3, 6))):
            spikes.append((tc, pk))
            tc += rng.uniform(0.25, 0.8)
            pk *= rng.uniform(0.55, 0.95)
    elif kind == "speed_bump_series":                    # a run of bumps: periodic, vehicle keeps going
        v0, k = rng.uniform(12, 35), int(rng.integers(3, 6))
        v = np.full(n, v0)
        sig = np.full(n, ride(v0))
        tc = te
        for _ in range(k):
            spikes.append((tc, rng.uniform(2.2, 4.2)))
            if rng.random() < 0.6:
                spikes.append((tc + 0.15, rng.uniform(1.5, 3.0)))
            v *= 1 - 0.35 * np.exp(-((t - tc) / 0.8) ** 2)
            tc += rng.uniform(0.7, 1.6)
    elif kind == "curb_hit":                             # one hard jolt, rider carries on
        v0 = rng.uniform(8, 30)
        v = v0 * (1 - rng.uniform(0.1, 0.4) * np.exp(-((t - te - 0.5) / 0.9) ** 2))
        sig = np.full(n, ride(v0))
        sig[(t > te) & (t < te + 0.6)] = 1.0
        spikes = [(te, rng.uniform(3.2, 6.0))]
    elif kind == "railway_crossing":                     # rapid rattle of 5-9 impacts
        v0 = rng.uniform(15, 40)
        v = v0 * (1 - rng.uniform(0.0, 0.3) * np.exp(-((t - te - 1.0) / 1.2) ** 2))
        sig = np.full(n, ride(v0))
        tc = te
        for _ in range(int(rng.integers(5, 10))):
            spikes.append((tc, rng.uniform(2.5, 4.5)))
            tc += rng.uniform(0.12, 0.3)
    elif kind == "emergency_stop_jolt":                  # hard stop with a nose-dive jolt at the end: looks crash-like
        v0, db = rng.uniform(20, 50), rng.uniform(2.0, 3.5)
        v = np.where(t < te, v0, np.clip(v0 * (1 - (t - te) / db), 0, None))
        sig = np.where(v > 1, ride(v0), 0.04)
        decel = (v0 / 3.6) / db
        base = np.where((t > te) & (t < te + db), np.hypot(G, decel), G)
        spikes = [(te + db, rng.uniform(2.8, 4.2))]
    else:
        raise ValueError(kind)
    a = base + rng.normal(0, 1, n) * sig
    for (tc, pk) in spikes:
        T._spike(a, t, tc, pk)
    gt, gv = _gps(t, v, dur, rng)
    return t, a, gt, gv


def make(kind, rng, cfg):
    dur = 26.0
    if kind == "phone_off_mount":                      # identical to crash_mid on purpose
        t, a, gt, gv = T.make_trace("crash_mid", rng, dur)
    elif kind == "crash_nogps":
        t, a, gt, gv = T.make_trace("crash_high" if rng.random() < 0.5 else "crash_mid", rng, dur)
        keep = gt < t[int(np.argmax(a))] - 0.3
        gt, gv = gt[keep], gv[keep]
    elif kind in ("crash_slide", "rough_road", "pocket_run"):
        t, a, gt, gv = _ext(kind, rng, dur)
    elif kind in NEW_KINDS:
        t, a, gt, gv = _ext3(kind, rng, dur)
    else:
        t, a, gt, gv = T.make_trace(kind, rng, dur)
    # --- domain randomisation: phone mount damping, sensor noise, GPS noise / latency / dropouts
    gain = rng.uniform(*cfg["gain"])
    dev = a - G
    if cfg.get("smooth"):
        k = int(rng.integers(cfg["smooth"][0], cfg["smooth"][1] + 1))
        if k > 1:
            dev = np.convolve(dev, np.ones(k) / k, mode="same")
    a = G + gain * dev
    if cfg.get("clip"):
        a = np.minimum(a, rng.uniform(*cfg["clip"]) * G)          # sensor saturation
    a = a + rng.normal(0, rng.uniform(*cfg["anoise"]), len(a))
    gv = np.clip(gv + rng.normal(0, rng.uniform(*cfg["gnoise"]), len(gv)), 0, None)
    gt = gt + rng.uniform(*cfg["lat"])
    if rng.random() < cfg["drop_p"]:
        s = rng.uniform(2, dur - 4)
        k = ~((gt >= s) & (gt <= s + rng.uniform(1, 3)))
        gt, gv = gt[k], gv[k]
    ok = (gt >= 0) & (gt < dur)
    return t, np.maximum(a, 0.0), gt[ok], gv[ok]


def label(kind):
    return 1 if kind in POS3 else 0


def run_one(kind, seed, cfg):
    rng = np.random.default_rng(seed)
    t, a, gt, gv = make(kind, rng, cfg)
    samples = T.merge(t, a, gt, gv)
    rd, hd = CrashDetector(), HybridDetector(model=None)
    rules = False
    for (ts, av, v) in samples:
        if rd.push(ts, av, v):
            rules = True
        hd.push(ts, av, v)
    c = hd.candidates[0] if hd.candidates else None
    return {"kind": kind, "y": label(kind), "rules": rules,
            "impact4": bool((a / G >= 4.0).any()), "has_cand": c is not None,
            "feats": c["features"] if c else None}


def _job(args):
    return run_one(*args)


def build(n_per_kind, seed, cfg, cache=None, kinds=None):
    """List of per-trace records. Cached on disk (pickle) because it takes ~a minute."""
    import pickle
    if cache and os.path.exists(cache):
        return pickle.load(open(cache, "rb"))
    ks = kinds or KINDS
    jobs = [(k, seed * 1_000_003 + KINDS3.index(k) * 100_003 + i, cfg) for k in ks for i in range(n_per_kind)]
    with mp.Pool(min(4, os.cpu_count() or 1)) as p:
        recs = p.map(_job, jobs, chunksize=64)
    if cache:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        pickle.dump(recs, open(cache, "wb"))
    return recs
