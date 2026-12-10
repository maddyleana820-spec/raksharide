"""GoldenHour crash detector - REFERENCE implementation.

static/detector.js is a line-for-line port that runs on the phone. The two are
checked against each other by eval/export_parity.py + eval/parity_check.js.

Why not just "big acceleration = crash"?
A phone dropped on the floor, a speed bump and a pothole all produce 4-10 g
spikes. What they do NOT produce is a vehicle that was moving and then
suddenly isn't. So a crash needs ALL of:

  1. impact   - acceleration magnitude >= impact_g (default 4 g)
  2. moving   - GPS speed >= moving_kmh (20) just before the impact
  3. stopped  - GPS speed fell by >= drop_frac (60 %) within window_s (4 s)
  4. settled  - phone is fairly still after the impact (std-dev < still_std)

If GPS is unavailable we fall back to a much stricter rule (>= 8 g AND the phone
is almost perfectly still) and mark the alert confidence = "low".

KNOWN FAILURE MODES (also listed in the README, measured in eval/):
  - phone flies off the mount and lies still while the vehicle carries on
    -> false alarm (the 20 s countdown lets the rider cancel)
  - low-speed falls below moving_kmh are missed by design
  - GPS speed lags ~1 s and is poor in deep ghat sections / tunnels
"""
import math
from collections import deque

G = 9.80665

DEFAULTS = {
    "impact_g": 4.0,
    "window_s": 4.0,
    "moving_kmh": 20.0,
    "drop_frac": 0.6,
    "still_std": 2.0,
    "nogps_peak_g": 8.0,
    "nogps_still_std": 0.5,
    "cooldown_s": 10.0,
}


def severity_of(peak_g, speed_before):
    if (speed_before is not None and speed_before >= 50 and peak_g >= 8) or peak_g >= 12:
        return "critical"
    if (speed_before is not None and speed_before >= 35) or peak_g >= 7:
        return "major"
    return "moderate"


def _pstdev(xs):
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


class CrashDetector:
    def __init__(self, **overrides):
        self.p = {**DEFAULTS, **overrides}
        self.accel = deque()    # (t, magnitude m/s^2)
        self.speeds = deque()   # (t, km/h)
        self.pending = None
        self.cooldown_until = -1e18

    # convenience wrapper: one accelerometer sample, optional GPS speed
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
        p = self.p
        if self.pending is None:
            if t >= self.cooldown_until and a / G >= p["impact_g"]:
                self.pending = {"t0": t, "peak": a / G}
            return None
        pend = self.pending
        pend["peak"] = max(pend["peak"], a / G)
        if t - pend["t0"] < p["window_s"]:
            return None
        self.pending = None
        self.cooldown_until = t + p["cooldown_s"]
        return self._decide(pend, t)

    def _decide(self, pend, now):
        p = self.p
        t0, peak = pend["t0"], pend["peak"]
        post = [a for (ts, a) in self.accel if t0 + 1.0 <= ts <= t0 + p["window_s"]]
        std = _pstdev(post) if len(post) >= 5 else None
        pre = [v for (ts, v) in self.speeds if t0 - 6.0 <= ts <= t0]
        vb = max(pre) if pre else None
        aft = [v for (ts, v) in self.speeds if t0 + 1.5 <= ts <= t0 + p["window_s"]]
        sa = min(aft) if aft else None
        if std is None:
            return None

        confidence = None
        if vb is not None:
            if vb < p["moving_kmh"]:
                return None                      # wasn't moving: drop / fumble
            if sa is not None:
                if (vb - sa) >= p["drop_frac"] * vb and std < p["still_std"]:
                    confidence = "high"
            elif peak >= 6.0 and std < p["nogps_still_std"]:
                confidence = "medium"            # moving, but no GPS fix after
        else:
            if peak >= p["nogps_peak_g"] and std < p["nogps_still_std"]:
                confidence = "low"
        if confidence is None:
            return None
        return {
            "t": t0, "decided_at": now, "peak_g": round(peak, 1),
            "speed_before": None if vb is None else round(vb, 1),
            "speed_after": None if sa is None else round(sa, 1),
            "still_std": round(std, 2), "confidence": confidence,
            "severity": severity_of(peak, vb),
        }
