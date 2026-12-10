"""Synthetic sensor-trace generator (50 Hz accelerometer, 1 Hz GPS speed).

!! THESE ARE SIMULATED TRACES built from stated assumptions, NOT real crashes.
!! They check that the detector's logic behaves as designed. They are not
!! evidence of real-world accuracy. See README "Results (honest)".

Every scenario draws its parameters at random from the ranges below.
"""
import numpy as np

G = 9.80665
HZ = 50

# kind -> (is_crash, description)
KINDS = {
    "crash_high":        (True,  "Crash at 45-90 km/h, 8-20 g impact"),
    "crash_mid":         (True,  "Crash at 25-45 km/h, 5-10 g impact"),
    "crash_low":         (True,  "Low-speed fall at 10-30 km/h, 3.5-7 g"),
    "drop_stationary":   (False, "Phone dropped while standing still"),
    "drop_walking":      (False, "Phone dropped while walking (3-6 km/h)"),
    "speed_bump":        (False, "Speed bump at 15-50 km/h (2-5 g, rider slows)"),
    "pothole":           (False, "Pothole at 30-70 km/h (3-6 g)"),
    "hard_brake":        (False, "Emergency braking to a stop, no impact"),
    "tossed_in_car":     (False, "Phone thrown onto seat of moving car"),
    "normal_ride":       (False, "Ordinary ride, no event"),
    "phone_off_mount":   (False, "Phone falls off mount while riding (vehicle fine)"),
}


def _spike(a, t, tc, peak_g, sigma=0.04):
    a[:] = np.maximum(a, G * peak_g * np.exp(-((t - tc) / sigma) ** 2))


def make_trace(kind, rng, dur=26.0):
    n = int(dur * HZ)
    t = np.arange(n) / HZ
    te = rng.uniform(10.0, 13.0)             # event time
    v = np.zeros(n)                          # true speed km/h
    sig = np.zeros(n)                        # vibration noise (m/s^2)
    a = np.zeros(n)
    spikes = []                              # (time, g)
    settle_from = None                       # phone lies still after this time
    base = G

    def ride_noise(v0):
        return 0.25 + 0.012 * v0

    if kind.startswith("crash") or kind == "phone_off_mount":
        if kind == "crash_high":
            v0, pk, dec = rng.uniform(45, 90), rng.uniform(8, 20), rng.uniform(1.0, 2.5)
        elif kind == "crash_mid":
            v0, pk, dec = rng.uniform(25, 45), rng.uniform(5, 10), rng.uniform(1.0, 3.0)
        elif kind == "crash_low":
            v0, pk, dec = rng.uniform(10, 30), rng.uniform(3.5, 7), rng.uniform(0.8, 2.0)
        else:  # phone_off_mount: phone's own speed goes to 0, vehicle is fine
            v0, pk, dec = rng.uniform(20, 60), rng.uniform(5, 12), rng.uniform(0.5, 1.5)
        v[:] = np.where(t < te, v0, np.clip(v0 * (1 - (t - te) / dec), 0, None))
        sig[:] = np.where(t < te, ride_noise(v0), 0.04)
        spikes = [(te, pk)]
        if rng.random() < 0.6:
            spikes.append((te + rng.uniform(0.15, 0.4), pk * rng.uniform(0.3, 0.7)))
        tumble = (t > te) & (t < te + 1.2)
        sig[tumble] = 3.0 * np.exp(-(t[tumble] - te) / 0.5)
    elif kind in ("drop_stationary", "drop_walking"):
        v0 = 0.0 if kind == "drop_stationary" else rng.uniform(3, 6)
        v[:] = v0
        sig[:] = np.where(t < te, 0.15 if v0 == 0 else 1.0, 0.04)
        spikes = [(te, rng.uniform(4, 14))]
        if rng.random() < 0.7:
            spikes.append((te + rng.uniform(0.1, 0.3), rng.uniform(2, 6)))
        tumble = (t > te) & (t < te + 0.8)
        sig[tumble] = 2.0 * np.exp(-(t[tumble] - te) / 0.4)
    elif kind in ("speed_bump", "pothole"):
        if kind == "speed_bump":
            v0, f, pk = rng.uniform(15, 50), rng.uniform(0.5, 1.0), rng.uniform(2, 5)
        else:
            v0, f, pk = rng.uniform(30, 70), rng.uniform(0.85, 1.0), rng.uniform(3, 6)
        dip = np.exp(-((t - te) / 1.2) ** 2)
        v[:] = v0 * (1 - (1 - f) * dip)
        sig[:] = ride_noise(v0)
        spikes = [(te, pk)]
        if kind == "speed_bump" and rng.random() < 0.6:
            spikes.append((te + 0.15, pk * 0.7))
    elif kind == "hard_brake":
        v0, dur_b = rng.uniform(30, 70), rng.uniform(3.0, 5.0)
        v[:] = np.where(t < te, v0, np.clip(v0 * (1 - (t - te) / dur_b), 0, None))
        sig[:] = np.where(v > 1, ride_noise(v0), 0.04)
        decel = (v0 / 3.6) / dur_b                      # m/s^2
        base = np.where((t > te) & (t < te + dur_b), np.hypot(G, decel), G)
    elif kind == "tossed_in_car":
        v0, pk = rng.uniform(30, 60), rng.uniform(4, 7)
        v[:] = v0
        sig[:] = ride_noise(v0)
        spikes = [(te, pk)]
    elif kind == "normal_ride":
        v0 = rng.uniform(20, 70)
        v[:] = v0
        sig[:] = ride_noise(v0)
    else:
        raise ValueError(kind)

    a[:] = base + rng.normal(0, 1, n) * sig
    for (tc, pk) in spikes:
        _spike(a, t, tc, pk)

    # GPS: 1 Hz, ~0.5 s latency, +-1 km/h noise, random phase
    phase = rng.uniform(0, 1)
    gps_t = np.arange(phase, dur, 1.0)
    gps_v = np.clip(np.interp(gps_t - 0.5, t, v) + rng.normal(0, 1.0, len(gps_t)), 0, None)
    return t, a, gps_t, gps_v


def merge(t, a, gps_t, gps_v):
    """Yield (t, a, v_or_None) in time order, attaching each GPS fix to the
    first accelerometer sample at/after its timestamp."""
    j = 0
    out = []
    for i in range(len(t)):
        v = None
        while j < len(gps_t) and gps_t[j] <= t[i]:
            v = float(gps_v[j])
            j += 1
        out.append((float(t[i]), float(a[i]), v))
    return out
