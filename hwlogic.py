"""Reference implementation of the logic that runs on the handlebar tracker.

The firmware (hardware/firmware/goldenhour_tracker/gh_logic.h) re-implements exactly this in C++; tests/test_hw_logic.py
generates test vectors from THIS file and checks the C++ gives the same answers. The server and the device simulator
use this file directly.

Three things live here:
  find_info()     distance + direction from the tracker to the phone, for the OLED
  interlock_ok()  may the relay cut the ignition right now?  (only when the bike is verifiably stopped)
  ButtonFSM       short press = find my phone, hold 3 s = "I'm OK, cancel"
"""
import math

HOLD_MS = 3000            # hold this long to cancel the emergency
DEBOUNCE_MS = 40
MIN_SHORT_MS = 60
INTERLOCK_MAX_KMH = 5.0   # the bike must be slower than this ...
INTERLOCK_STABLE_S = 4.0  # ... for this long (every GPS sample in the window) ...
INTERLOCK_MIN_SAMPLES = 3 # ... with at least this many valid samples ...
INTERLOCK_MAX_AGE_S = 2.5 # ... and the newest one no older than this
CARDINALS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
EARTH_R_M = 6371008.8


def distance_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R_M * math.asin(math.sqrt(min(1.0, a)))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Initial compass bearing from point 1 to point 2, 0 = north, clockwise, in [0, 360)."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def sector(deg):
    """Which of 8 45-degree sectors an angle falls in (0 = straight ahead / north, clockwise)."""
    return int(((deg % 360.0) + 22.5) // 45.0) % 8


def format_distance(m):
    return "%d m" % round(m) if m < 1000 else "%.1f km" % (m / 1000.0)


def find_info(lat, lon, heading, phone_lat, phone_lon):
    """Where is the phone, seen from the tracker? `heading` = which way the bike points (deg), or None if unknown.
    Without a heading we can only say 'north-east'; with one we can draw an arrow relative to where you face."""
    d = distance_m(lat, lon, phone_lat, phone_lon)
    b = bearing_deg(lat, lon, phone_lat, phone_lon) if d > 0.5 else 0.0
    out = {"distance_m": round(d, 1), "bearing_deg": round(b, 1), "cardinal": CARDINALS[sector(b)],
           "text": format_distance(d), "relative_deg": None, "arrow": None}
    if heading is not None and d > 0.5:
        rel = (b - heading + 540.0) % 360.0 - 180.0          # -180..180, + = to the right
        out["relative_deg"] = round(rel, 1)
        out["arrow"] = sector(rel)                           # 0 ahead, 2 right, 4 behind, 6 left
    return out


def interlock_ok(samples, max_kmh=INTERLOCK_MAX_KMH, stable_s=INTERLOCK_STABLE_S,
                 min_samples=INTERLOCK_MIN_SAMPLES, max_age_s=INTERLOCK_MAX_AGE_S):
    """samples: [(age_s, speed_kmh, valid)] = GPS speed readings, age = seconds before now. True only if the bike is
    PROVEN stopped. No fix, stale fix, too few readings, or any reading above the limit => False (do not cut)."""
    recent = [(a, v) for (a, v, ok) in samples if ok and 0.0 <= a <= stable_s]
    if len(recent) < min_samples:
        return False
    if min(a for a, _ in recent) > max_age_s:
        return False
    return all(v < max_kmh for _, v in recent)


class ButtonFSM:
    """Feed it (t_ms, pressed) readings. Emits 'short' on release of a press shorter than HOLD_MS (and longer than
    MIN_SHORT_MS), and 'long' ONCE the moment the press reaches HOLD_MS (while still held, so the rider gets feedback
    without having to let go). Contact bounce shorter than DEBOUNCE_MS is ignored."""

    def __init__(self, hold_ms=HOLD_MS):
        self.hold_ms, self.state, self.since, self.down_at, self.fired = hold_ms, False, None, None, False
        self.cand, self.cand_at = False, 0

    def update(self, t_ms, pressed):
        ev = None
        if pressed != self.cand:                       # raw reading changed: start the debounce timer
            self.cand, self.cand_at = pressed, t_ms
        if self.cand != self.state and t_ms - self.cand_at >= DEBOUNCE_MS:
            self.state = self.cand
            if self.state:
                self.down_at, self.fired = self.cand_at, False
            else:
                held = self.cand_at - self.down_at
                if not self.fired and held >= MIN_SHORT_MS:
                    ev = "short"
                self.down_at = None
        if self.state and not self.fired and self.down_at is not None and t_ms - self.down_at >= self.hold_ms:
            self.fired = True
            ev = "long"
        return ev

    def held_ms(self, t_ms):
        return (t_ms - self.down_at) if (self.state and self.down_at is not None) else 0
