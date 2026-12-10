"""Learned crash classifier - REFERENCE implementation (static/mldetector.js is the phone port).

Pipeline (streaming, same API as detector.CrashDetector: push / add_speed / add_accel):

  1. CANDIDATE   an impact >= CAND_G (3 g - lower than the rule detector's 4 g, so low-speed
                 falls become candidates too)
  2. WINDOW      wait WINDOW_S (4 s) after the impact
  3. FEATURES    13 numbers summarising the 6 s before and 4 s after (see FEATURE_NAMES)
  4. MODEL       tiny MLP (13 -> 16 -> 8 -> 1) -> probability of "crash"
  5. GATE        physical sanity rules kept OUTSIDE the model: if GPS says the vehicle was
                 not moving (< gate_moving_kmh) it cannot be a crash; (v4) if afterwards it
                 did NOT stop (speed kept >= half, or the phone kept shaking) it cannot be one
                 either. Rules generalise by construction; a learned model may not.
  6. ALERT       probability >= threshold (chosen on VALIDATION data, never on test data)

Pure Python on purpose (no numpy/torch at run time) so the JS port can match it exactly.
TRAINED ON SYNTHETIC DATA ONLY - see ml/RESULTS.md and README for what that does and does not mean.
"""
import math
from collections import deque

from detector import severity_of

G = 9.80665
CAND_G = 3.0
WINDOW_S = 4.0
FEATURE_NAMES = [                         # the 13 features used by models v1 and v2 (kept as the first 13 of extract())
    "peak_g", "impact_span_s", "impulse", "speed_before", "has_gps_before", "speed_after",
    "has_gps_after", "speed_drop_frac", "post_std", "pre_std", "still_frac", "post_mad", "pre_speed_std",
]
FEATURE_NAMES_V3 = FEATURE_NAMES + [      # 9 more, used by model v3: shape of the event, not just its size
    "n_peaks", "peak_gap_mean_s", "time_to_still_s", "decel_kmh_per_s", "energy_ratio",
    "pre_peak_g", "jerk_peak_g_per_s", "dur_above_1p5g_s", "post_speed_slope",
]
def _std(xs):
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def extract(accel, speeds, t0, peak):
    """accel: list of (t, a m/s^2); speeds: list of (t, km/h). Returns the feature list."""
    win = [(t, a) for (t, a) in accel if t0 <= t <= t0 + WINDOW_S]
    hi = [t for (t, a) in win if t <= t0 + 1.5 and a >= 2.0 * G]
    span = (max(hi) - min(hi)) if hi else 0.0
    impulse, prev_t = 0.0, None
    for (t, a) in win:
        if t > t0 + 1.0:
            break
        if prev_t is not None:
            impulse += max(a - G, 0.0) * (t - prev_t)
        prev_t = t
    post = [a for (t, a) in accel if t0 + 1.0 <= t <= t0 + WINDOW_S]
    late = [a for (t, a) in accel if t0 + 2.0 <= t <= t0 + WINDOW_S]
    pre = [a for (t, a) in accel if t0 - 3.0 <= t <= t0 - 0.2]
    pre_v = [v for (t, v) in speeds if t0 - 6.0 <= t <= t0]
    aft_v = [v for (t, v) in speeds if t0 + 1.5 <= t <= t0 + WINDOW_S]
    has_b, has_a = (1.0 if pre_v else 0.0), (1.0 if aft_v else 0.0)
    vb = max(pre_v) if pre_v else 0.0
    sa = min(aft_v) if aft_v else vb
    drop = (vb - sa) / max(vb, 1.0) if (pre_v and aft_v) else 0.0
    still = (sum(1 for a in late if abs(a - G) < 0.5) / len(late)) if late else 0.0
    mad = (sum(abs(a - G) for a in post) / len(post)) if post else 0.0
    base = [peak / 1.0, span, impulse, vb, has_b, sa, has_a, drop,
            _std(post), _std(pre), still, mad, _std(pre_v)]
    return base + _shape_features(accel, speeds, t0, pre, post, mad, vb, pre_v, aft_v)


def _shape_features(accel, speeds, t0, pre, post, post_mad, vb, pre_v, aft_v):
    """The 9 extra features. Written with plain loops so static/mldetector.js can mirror it exactly."""
    ws = [(t, a) for (t, a) in accel if t0 <= t <= t0 + 3.0]
    peaks = []                                              # local maxima >= 2 g, at least 0.1 s apart
    for i in range(len(ws)):
        a = ws[i][1]
        if a < 2.0 * G:
            continue
        if i > 0 and a < ws[i - 1][1]:
            continue
        if i + 1 < len(ws) and a <= ws[i + 1][1]:
            continue
        if peaks and ws[i][0] - peaks[-1] < 0.1:
            continue
        peaks.append(ws[i][0])
    gap = (sum(peaks[i + 1] - peaks[i] for i in range(len(peaks) - 1)) / (len(peaks) - 1)) if len(peaks) >= 2 else 0.0
    t_still, run_start = WINDOW_S, None                     # first time the phone is quiet for >= 0.5 s
    for (t, a) in accel:
        if t < t0 + 0.3 or t > t0 + WINDOW_S:
            continue
        if abs(a - G) < 0.5:
            if run_start is None:
                run_start = t
            if t - run_start >= 0.5:
                t_still = run_start - t0
                break
        else:
            run_start = None
    decel = 0.0
    if pre_v and aft_v:
        tm, vm, first = 0.0, 0.0, True
        for (t, v) in speeds:
            if t0 + 1.5 <= t <= t0 + WINDOW_S and (first or v < vm):
                tm, vm, first = t, v, False
        decel = (vb - vm) / max(tm - t0, 0.5)
    pre_mad = (sum(abs(a - G) for a in pre) / len(pre)) if pre else 0.0
    energy = post_mad / (pre_mad + 0.1)
    pre_peak = (max(pre) / G) if pre else 1.0
    jerk = 0.0
    w05 = [(t, a) for (t, a) in accel if t0 <= t <= t0 + 0.5]
    for i in range(1, len(w05)):
        dt = w05[i][0] - w05[i - 1][0]
        if dt > 0:
            jerk = max(jerk, abs(w05[i][1] - w05[i - 1][1]) / dt / G)
    w2 = [(t, a) for (t, a) in accel if t0 <= t <= t0 + 2.0]
    dur = 0.0
    for i in range(1, len(w2)):
        if w2[i][1] >= 1.5 * G:
            dur += w2[i][0] - w2[i - 1][0]
    fx = [(t, v) for (t, v) in speeds if t0 <= t <= t0 + WINDOW_S]
    slope = ((fx[-1][1] - fx[0][1]) / (fx[-1][0] - fx[0][0])) if len(fx) >= 2 and fx[-1][0] > fx[0][0] else 0.0
    return [float(len(peaks)), gap, t_still, decel, energy, pre_peak, jerk, dur, slope]


def _mlp(layers, x):
    h = x
    for i, L in enumerate(layers):
        out = []
        for row, b in zip(L["W"], L["b"]):
            out.append(sum(w * v for w, v in zip(row, h)) + b)
        h = [max(0.0, o) for o in out] if i < len(layers) - 1 else out
    z = h[0]
    return 1.0 / (1.0 + math.exp(-z)) if z > -700 else 0.0


def predict(model, feats):
    """P(crash). `model["members"]` = ensemble (probabilities averaged); a bare `model["layers"]` is one net."""
    x = [(f - m) / s for f, m, s in zip(feats, model["mean"], model["std"])]   # zip stops at the model's own feature count
    members = model.get("members") or [{"layers": model["layers"]}]
    return sum(_mlp(m["layers"], x) for m in members) / len(members)


class HybridDetector:
    def __init__(self, model=None, cooldown_s=10.0):
        self.model = model
        self.cooldown_s = cooldown_s
        self.accel, self.speeds = deque(), deque()
        self.pending = None
        self.cooldown_until = -1e18
        self.candidates = []          # every candidate seen: {t0, features, prob, alert}

    def push(self, t, a, v=None):
        if v is not None:
            self.add_speed(t, v)
        return self.add_accel(t, a)

    def add_speed(self, t, v):
        self.speeds.append((t, v))
        while self.speeds and self.speeds[0][0] < t - 30:
            self.speeds.popleft()

    def add_accel(self, t, a):
        self.accel.append((t, a))
        while self.accel and self.accel[0][0] < t - 12:
            self.accel.popleft()
        if self.pending is None:
            if t >= self.cooldown_until and a / G >= CAND_G:
                self.pending = {"t0": t, "peak": a / G}
            return None
        self.pending["peak"] = max(self.pending["peak"], a / G)
        if t - self.pending["t0"] < WINDOW_S:
            return None
        pend, self.pending = self.pending, None
        self.cooldown_until = t + self.cooldown_s
        feats = extract(self.accel, self.speeds, pend["t0"], pend["peak"])
        rec = {"t0": pend["t0"], "features": feats, "prob": None, "alert": False}
        self.candidates.append(rec)
        m = self.model
        if m is None:
            return None
        p = predict(m, feats)
        rec["prob"] = p
        has_before, vb = feats[4] == 1.0, feats[3]
        if has_before and vb < m.get("gate_moving_kmh", 15.0):
            return None                                        # physical gate: was not moving
        if p < m["threshold"]:
            return None
        gs = m.get("gate_stop")                                # v4: a crash leaves the vehicle stopped (see ml/RESULTS_v4.md)
        if gs:
            stopped = (feats[7] >= gs["drop_min"]) if feats[6] == 1.0 else (feats[10] >= gs["still_min"])
            if not stopped:
                return None
        rec["alert"] = True
        sa = feats[5] if feats[6] == 1.0 else None
        return {"t": pend["t0"], "decided_at": t, "peak_g": round(pend["peak"], 1),
                "speed_before": round(vb, 1) if has_before else None,
                "speed_after": None if sa is None else round(sa, 1),
                "still_std": round(feats[8], 2), "confidence": "high" if p >= 0.9 else "medium",
                "severity": severity_of(pend["peak"], vb if has_before else None),
                "detector": "ml-v%d" % m.get("version", 1), "ml_prob": round(p, 4)}
