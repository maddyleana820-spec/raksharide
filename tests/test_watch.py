"""Phone-drop / unusual-motion watcher (static/safetywatch.js), run under node on simulated traces."""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ml import data  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
G = 9.80665


def run_node(traces):
    p = subprocess.run(["node", os.path.join(ROOT, "tests", "node", "watch_run.js")], input=json.dumps(traces), text=True, capture_output=True, check=True)
    return json.loads(p.stdout)


def physical_drop(rng, fall_s=0.45, rest="still", t_event=6.0, dur=14.0, hz=50):
    """A phone slipping off its mount: carried at ~1 g with mount vibration, free fall (~0 g, small noise), impact, bounce, rest."""
    t = np.arange(int(dur * hz)) / hz
    a = G + rng.normal(0, 0.5, t.size)
    ff = (t >= t_event) & (t < t_event + fall_s)
    a[ff] = np.abs(rng.normal(0.6, 0.4, ff.sum()))
    imp = t_event + fall_s
    for k, (dt, pk) in enumerate(((0, rng.uniform(4, 9)), (0.12, rng.uniform(2, 4)), (0.3, rng.uniform(1.5, 2.5)))):
        a += G * pk * np.exp(-((t - imp - dt) / 0.03) ** 2)
    after = t > imp + 0.6
    a[after] = G + rng.normal(0, 0.05 if rest == "still" else 0.8, after.sum())
    return {"t": t.tolist(), "a": a.tolist()}


def test_physical_phone_drops_start_the_timer():
    rng = np.random.default_rng(1)
    traces = [dict(kind="drop", **physical_drop(rng, fall_s=float(rng.uniform(0.25, 0.7)))) for _ in range(60)]
    res = run_node(traces)["drop"]
    assert sum("phone_drop" in f for f in res) >= 57, "watcher missed too many physical drops"
    assert all(len(f) <= 2 for f in res)


def test_drop_reports_the_real_peak_not_the_rising_edge():
    """The dispatcher reads this number. A drop with a 6-9 g hit must not be reported as the 2.5 g threshold crossing."""
    rng = np.random.default_rng(11)
    traces = [dict(kind="d", **physical_drop(rng)) for _ in range(30)]
    res = run_node(traces)
    peaks = [p[0] for f, p in zip(res["d"], res["peaks:d"]) if f and f[0] == "phone_drop"]
    assert len(peaks) >= 28
    assert sorted(peaks)[len(peaks) // 2] >= 4.5, "median reported peak is too low"


def test_a_one_off_spike_without_free_fall_is_not_a_drop():
    """A pothole-like spike is not a fall: no free-fall stretch first."""
    rng = np.random.default_rng(2)
    traces = []
    for _ in range(40):
        t = np.arange(14 * 50) / 50
        a = G + rng.normal(0, 0.4, t.size) + G * rng.uniform(3, 6) * np.exp(-((t - 6) / 0.04) ** 2)
        traces.append({"kind": "spike", "t": t.tolist(), "a": a.tolist()})
    assert not any(run_node(traces)["spike"])


def test_noise_dips_are_not_free_fall():
    rng = np.random.default_rng(3)
    t = np.arange(20 * 50) / 50
    a = G + rng.normal(0, 0.6, t.size)
    a[300:304] = 0.5            # 0.08 s dip (< 0.12 s) followed by a 3 g bump
    a[306] = 3 * G
    assert not any(run_node([{"kind": "dip", "t": t.tolist(), "a": a.tolist()}])["dip"])


RIDING = ["normal_ride", "rough_road", "speed_bump", "pothole", "hard_brake", "pocket_run", "speed_bump_series", "curb_hit", "railway_crossing", "tossed_in_car"]


def sim_traces(kinds, n, cfg=None, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for k in kinds:
        for _ in range(n):
            t, a, gt, gv = data.make(k, rng, cfg or data.CFG_ID)
            out.append({"kind": k, "t": t.tolist(), "a": a.tolist()})
    return out


def test_false_timer_starts_on_simulated_rides_are_rare_and_reported():
    """Every false start costs the rider a 90 s countdown (and, at a standstill, the engine cut), so this matters.
    Numbers on SYNTHETIC rides only; real rough roads may be worse. Keep this table in README in step with the test."""
    res = run_node(sim_traces(RIDING, 60))
    rates = {k: sum(bool(f) for f in v) / len(v) for k, v in res.items()}
    print("false timer start rate per 26 s simulated ride:", {k: f"{v:.0%}" for k, v in rates.items()})
    mean = sum(rates.values()) / len(rates)
    assert mean <= 0.05, rates
    assert max(rates.values()) <= 0.15, rates
    assert rates["normal_ride"] == 0


def test_watcher_alone_on_crash_traces_is_reported_not_relied_on():
    """The simulated crashes are single sharp impacts with no free fall: that is the CRASH DETECTOR's job. The watcher is a
    separate net for drops and tumbling. This test only records the number so the README can state it; it asserts no minimum,
    because loosening thresholds to catch these would raise false timer starts on real rides."""
    res = run_node(sim_traces(["crash_high", "crash_mid", "crash_rollover"], 60, seed=5))
    caught = {k: sum(bool(f) for f in v) / len(v) for k, v in res.items()}
    print("watcher alone on simulated crash traces:", {k: f"{v:.0%}" for k, v in caught.items()})


def tumbling(rng, hz=50, dur=12.0, t0=5.0, length=2.5):
    """Hand-built physical model of the phone/bike tumbling: acceleration swings between ~0 g and ~3 g as it spins and hits."""
    t = np.arange(int(dur * hz)) / hz
    a = G + rng.normal(0, 0.4, t.size)
    m = (t >= t0) & (t < t0 + length)
    a[m] = G + 2.2 * G * np.sin(2 * np.pi * rng.uniform(2.0, 4.0) * (t[m] - t0) + rng.uniform(0, 6.28)) + rng.normal(0, 1.5, m.sum())
    a = np.abs(a)
    return {"t": t.tolist(), "a": a.tolist()}


def test_sustained_tumbling_triggers_unusual():
    rng = np.random.default_rng(7)
    res = run_node([dict(kind="tumble", **tumbling(rng)) for _ in range(40)])["tumble"]
    assert sum("unusual" in f or "phone_drop" in f for f in res) >= 38
    assert all(len(f) <= 2 for f in res)        # cooldown stops it re-firing every second
