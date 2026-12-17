"""Reference implementation of the logic that runs on the handlebar tracker.

The firmware (hardware/firmware/goldenhour_tracker/gh_logic.h) re-implements exactly this in C++; tests/test_hw_logic.py
generates test vectors from THIS file and checks the C++ gives the same answers. The server and the device simulator
use this file directly.

Things that live here:
  find_info()      distance + direction from the tracker to the phone, for the OLED
  interlock_ok()   may the relay cut the ignition right now?  (only when the bike is verifiably stopped)
  ButtonFSM        short press = find my phone, hold 3 s = "I'm OK, cancel"
  tilt_deg(), not_moving(), FallDetector   "the bike is lying down after a hit, and not moving": a second crash signal
  sos_text(), SmsModem, LocalEmergency     send the SOS by SMS through a 4G modem (A7670C) when the server cannot be reached
  rssi_to_m(), ProximityGate               is the phone within ~2 m of the bike? (Bluetooth signal strength)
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


# ---------------------------------------------------------------- tilt / fall detection
# "Crash" on the bike = a hit of >= 4 g, then the bike lies tilted >= 65 degrees for >= 2 s, and it is not moving. (The older
# 8 g impact-only rule still exists as a separate trigger: a very hard hit alone starts the timer.)
FALL_TILT_DEG = 65.0
FALL_REARM_DEG = 40.0              # after firing, the bike must come back below this before it can fire again
FALL_HOLD_MS = 2000
FALL_IMPACT_G = 4.0
FALL_IMPACT_WINDOW_MS = 10000      # the hit must be this recent when the 2 s of tilt completes
MOVING_KMH = 5.0
MOVING_MAX_AGE_S = 3.0


def tilt_deg(ref, cur):
    """Angle in degrees between the gravity vector measured while the bike stood upright (`ref`) and now (`cur`), both (x, y, z)."""
    na = math.sqrt(ref[0] ** 2 + ref[1] ** 2 + ref[2] ** 2)
    nb = math.sqrt(cur[0] ** 2 + cur[1] ** 2 + cur[2] ** 2)
    if na < 1e-6 or nb < 1e-6:
        return 0.0
    c = (ref[0] * cur[0] + ref[1] * cur[1] + ref[2] * cur[2]) / (na * nb)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def not_moving(samples, max_kmh=MOVING_KMH, max_age_s=MOVING_MAX_AGE_S):
    """False only if the newest valid GPS reading (<= max_age_s old) says the bike is still going. No fix => True: after a crash
    the GPS often drops, and the fall detector also needs a hit + 2 s of lying tilted, so 'no evidence of motion' is enough here.
    (Opposite of interlock_ok, which needs PROOF of standing still before it will cut an engine.)"""
    recent = [(a, v) for (a, v, ok) in samples if ok and 0.0 <= a <= max_age_s]
    if not recent:
        return True
    return min(recent)[1] < max_kmh


class FallDetector:
    """Feed it (t_ms, g, tilt_deg, stopped) at the IMU rate. Returns 'fall' ONCE when: a hit >= FALL_IMPACT_G happened in the last
    FALL_IMPACT_WINDOW_MS, the tilt has stayed >= FALL_TILT_DEG for FALL_HOLD_MS, and `stopped` is true. Re-arms when tilt < FALL_REARM_DEG."""

    def __init__(self):
        self.impact_at, self.tilt_since, self.fired = None, None, False

    def update(self, t_ms, g, tilt, stopped):
        if g >= FALL_IMPACT_G:
            self.impact_at = t_ms
        if tilt < FALL_REARM_DEG:
            self.fired = False
        if tilt >= FALL_TILT_DEG:
            if self.tilt_since is None:
                self.tilt_since = t_ms
        else:
            self.tilt_since = None
        if (not self.fired and self.tilt_since is not None and t_ms - self.tilt_since >= FALL_HOLD_MS
                and self.impact_at is not None and t_ms - self.impact_at <= FALL_IMPACT_WINDOW_MS and stopped):
            self.fired = True
            return "fall"
        return None


# ---------------------------------------------------------------- SOS by SMS through a 4G modem (no phone, no Wi-Fi)
SMS_MAX_CHARS = 159


def ascii_clean(s, n):
    """Printable ASCII only, no quotes or backslashes (they would break AT commands), cut to n characters."""
    return "".join(ch for ch in str(s) if 0x20 <= ord(ch) <= 0x7e and ch not in '"\\')[:n]


def sos_text(name, reg, fix, lat, lon, hh, mm, kmh):
    where = "https://maps.google.com/?q=%.5f,%.5f" % (lat, lon) if fix else "location unknown (no GPS fix)"
    when = " Time %02d:%02d" % (hh, mm) if hh >= 0 else ""
    return ("ACCIDENT ALERT! %s, bike %s. %s%s Speed %d km/h" % (ascii_clean(name, 20), ascii_clean(reg, 12), where, when, int(kmh + 0.5)))[:SMS_MAX_CHARS]


class SmsModem:
    """Non-blocking text-mode SMS sender for a SIMCom A7670C / SIM7600 style modem. No delay() anywhere, so the button and the
    display keep working while it talks to the modem. Use:  tx = m.poll(t_ms) -> write it to the modem if not None;
    m.on_line(t_ms, line) for every line the modem sends (the '>' prompt counts as a line). Failed messages are retried every
    retry_ms up to max_tries times, then dropped (and counted). A message that timed out may actually have been sent: a duplicate
    SOS is the safe error."""
    IDLE, WAIT_CMGF, WAIT_PROMPT, WAIT_SENT = 0, 1, 2, 3

    def __init__(self, retry_ms=60000, step_ms=8000, send_ms=60000, max_tries=5, cap=4):
        self.retry_ms, self.step_ms, self.send_ms, self.max_tries, self.cap = retry_ms, step_ms, send_ms, max_tries, cap
        self.q, self.state, self.out, self.step_at, self.next_at, self.got_plus = [], self.IDLE, None, 0, 0, False
        self.sent, self.dropped = 0, 0

    def queue(self, number, text):
        if len(self.q) >= self.cap:
            return False
        self.q.append([number, text, 0])
        return True

    def pending(self):
        return len(self.q)

    def poll(self, t):
        if self.out is not None:
            o, self.out = self.out, None
            return o
        if self.state == self.IDLE:
            if self.q and t >= self.next_at:
                self.state, self.step_at = self.WAIT_CMGF, t
                return "AT+CMGF=1\r"
        elif t - self.step_at >= (self.send_ms if self.state == self.WAIT_SENT else self.step_ms):
            self._fail(t)
            if self.out is not None:
                o, self.out = self.out, None
                return o
        return None

    def on_line(self, t, line):
        line = line.strip()
        if not line:
            return
        bad = line == "ERROR" or line.startswith("+CMS ERROR")
        if self.state == self.WAIT_CMGF:
            if line == "OK":
                self.state, self.step_at, self.out = self.WAIT_PROMPT, t, 'AT+CMGS="%s"\r' % self.q[0][0]
            elif bad:
                self._fail(t)
        elif self.state == self.WAIT_PROMPT:
            if line.startswith(">"):
                self.state, self.step_at, self.got_plus, self.out = self.WAIT_SENT, t, False, self.q[0][1] + "\x1a"
            elif bad:
                self._fail(t)
        elif self.state == self.WAIT_SENT:
            if line.startswith("+CMGS:"):
                self.got_plus = True
            elif line == "OK" and self.got_plus:
                self.q.pop(0)
                self.sent += 1
                self.state, self.next_at = self.IDLE, t
            elif bad:
                self._fail(t)

    def _fail(self, t):
        was = self.state
        self.q[0][2] += 1
        if self.q[0][2] >= self.max_tries:
            self.q.pop(0)
            self.dropped += 1
        self.state, self.next_at = self.IDLE, t + self.retry_ms
        self.out = "\x1b" if was in (self.WAIT_PROMPT, self.WAIT_SENT) else None      # ESC: leave the modem's '>' prompt


class LocalEmergency:
    """The tracker's own countdown, started when ITS sensors see a crash. At the end: if the server was reachable it already runs
    the authoritative timer ('handoff'); if not, the tracker must raise the alarm itself ('sms'). A 3 s hold cancels it."""

    def __init__(self, countdown_ms=90000):
        self.countdown_ms, self.t0 = countdown_ms, None

    def start(self, t):
        if self.t0 is None:
            self.t0 = t
            return True
        return False

    def cancel(self):
        was = self.t0 is not None
        self.t0 = None
        return was

    def update(self, t, online):
        if self.t0 is not None and t - self.t0 >= self.countdown_ms:
            self.t0 = None
            return "handoff" if online else "sms"
        return None

    def left_ms(self, t):
        return max(0, self.countdown_ms - (t - self.t0)) if self.t0 is not None else 0


# ---------------------------------------------------------------- is the phone next to the bike? (Bluetooth signal strength)
PROX_TX_POWER_DBM = -59.0     # typical RSSI at 1 m for a phone-class advertiser. CALIBRATE per phone: it varies by +-10 dB.
PROX_PATH_LOSS_N = 2.0        # free space; indoors / around a bike body it is more like 2.5-3
PROX_WINDOW = 10
PROX_MAX_M = 2.0
PROX_MAX_AGE_MS = 5000
PROX_MIN_SAMPLES = 6


def rssi_to_m(rssi, tx_power=PROX_TX_POWER_DBM, n=PROX_PATH_LOSS_N):
    return 10.0 ** ((tx_power - rssi) / (10.0 * n))


class ProximityGate:
    """Average the newest readings (fresh ones only) and convert to metres. Unknown (None) unless enough fresh readings exist.
    RSSI is noisy and body-shadowed: this is accurate to a few metres at best, fine for 'is the phone about here?', not for 'exactly 2.0 m'."""

    def __init__(self):
        self.buf = []

    def add(self, t, rssi):
        self.buf.append((t, rssi))
        if len(self.buf) > PROX_WINDOW:
            self.buf.pop(0)

    def distance_m(self, t):
        fresh = [r for (ts, r) in self.buf if 0 <= t - ts <= PROX_MAX_AGE_MS]
        if len(fresh) < PROX_MIN_SAMPLES:
            return None
        return rssi_to_m(sum(fresh) / len(fresh))

    def near(self, t, max_m=PROX_MAX_M):
        d = self.distance_m(t)
        return d is not None and d <= max_m
