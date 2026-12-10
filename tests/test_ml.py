"""Tests for the experimental learned detector (ml/hybrid.py). Needs numpy only (no torch)."""
import copy
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import create_app  # noqa: E402
from ml import data  # noqa: E402
from ml.hybrid import FEATURE_NAMES, FEATURE_NAMES_V3, HybridDetector, predict  # noqa: E402

FILES = ["ml_model.json", "ml_model_v1.json", "ml_model_v3.json"]
MODELS = {f: json.load(open(os.path.join(ROOT, "static", f))) for f in FILES}
MODEL = MODELS["ml_model.json"]


def run(kind, seed=0, cfg=None, model=MODEL):
    rng = np.random.default_rng(seed)
    t, a, gt, gv = data.make(kind, rng, cfg or data.CFG_ID)
    det, ev = HybridDetector(model), None
    for ts, av, v in data.T.merge(t, a, gt, gv):
        ev = ev or det.push(ts, av, v)
    return ev, det


@pytest.mark.parametrize("f", FILES)
def test_model_file_is_consistent(f):
    m = MODELS[f]
    names = FEATURE_NAMES_V3 if m["version"] >= 3 else FEATURE_NAMES
    assert m["features"] == names
    assert len(m["mean"]) == len(m["std"]) == len(names)
    assert 0 < m["threshold"] < 1
    assert m["default_detector"] == "rules"              # ML must stay opt-in until real-phone trials
    assert m["version"] in (1, 2, 3) and len(m["members"]) >= 1
    assert all(len(mem["layers"][0]["W"][0]) == len(names) for mem in m["members"])
    assert "SYNTHETIC" in m["trained_on"]


def test_predict_is_a_probability():
    p = predict(MODEL, [0.0] * len(FEATURE_NAMES))
    assert 0.0 <= p <= 1.0


@pytest.mark.parametrize("f", FILES)
@pytest.mark.parametrize("seed", range(5))
def test_obvious_crash_alerts(f, seed):
    m = MODELS[f]
    ev, _ = run("crash_high", seed, model=m)
    assert ev is not None and ev["detector"] == "ml-v%d" % m["version"] and ev["ml_prob"] >= m["threshold"]
    assert ev["severity"] in ("moderate", "major", "critical")


@pytest.mark.parametrize("f", FILES)
@pytest.mark.parametrize("kind", ["drop_stationary", "drop_walking", "hard_brake", "normal_ride", "pothole"])
def test_everyday_events_rarely_alert(f, kind):
    """A rate, not a single draw: the models are probabilistic and RESULTS_v3.md reports ~0.5% false alarms on
    potholes for v3 (so one of any 200 draws can fire, e.g. seed 2). Allow <= 2 of 100 fresh draws."""
    fired = sum(run(kind, 100 + s, model=MODELS[f])[0] is not None for s in range(100))
    assert fired <= 2, f"{f} fired on {fired}/100 {kind} traces"


def test_deterministic():
    a, _ = run("crash_mid", 3)
    b, _ = run("crash_mid", 3)
    assert a == b


def test_gate_blocks_alert_when_gps_says_not_moving():
    # Same impact, but force the 'was moving' feature below the gate: the ML probability alone must not alert.
    m = copy.deepcopy(MODEL)
    m["gate_moving_kmh"] = 1000.0                          # nothing counts as 'moving'
    ev, det = run("crash_high", 0, model=m)
    assert ev is None
    assert any(c["prob"] is not None and c["prob"] >= m["threshold"] and not c["alert"] for c in det.candidates)


def test_no_model_means_no_alerts():
    ev, det = run("crash_high", 0, model=None)
    assert ev is None and det.candidates


def test_api_stores_detector_fields(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "RATE_LIMIT_PER_MIN": 0,
                      "DISPATCH_PIN": "4321", "SECRET_KEY": "x"})
    c = app.test_client()
    base = {"lat": 11.3240, "lon": 76.8842, "peak_g": 9.1, "speed_kmh": 58, "severity": "critical"}
    assert c.post("/api/alerts", json={**base, "client_id": "m1", "detector": "ml-v2", "ml_prob": 0.93}).status_code in (200, 201)
    assert c.post("/api/alerts", json={**base, "client_id": "r1"}).status_code in (200, 201)
    assert c.post("/api/alerts", json={**base, "client_id": "x1", "detector": "<script>", "ml_prob": 0.5}).status_code in (200, 201)
    c.post("/login", data={"pin": "4321"})
    rows = {i["client_id"]: i for i in c.get("/api/incidents").json["incidents"]}
    assert rows["m1"]["detector"] == "ml-v2" and rows["m1"]["ml_prob"] == 0.93
    assert rows["r1"]["detector"] == "rules" and rows["r1"]["ml_prob"] is None
    assert rows["x1"]["detector"] == "rules" and rows["x1"]["ml_prob"] is None   # junk is not stored


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE incidents(id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT UNIQUE, created_at REAL, "
               "lat REAL, lon REAL, accuracy_m REAL, speed_kmh REAL, peak_g REAL, severity TEXT, confidence TEXT, "
               "source TEXT, simulated INTEGER DEFAULT 0, name TEXT, phone TEXT, blood_group TEXT, contact TEXT, "
               "note TEXT, status TEXT DEFAULT 'new', ambulance_id INTEGER, hospital_id INTEGER, eta_min REAL, "
               "dispatched_at REAL, on_scene_at REAL, transporting_at REAL, closed_at REAL)")
    db.commit(); db.close()
    create_app({"DATABASE": path, "TESTING": True})
    cols = [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(incidents)")]
    assert "detector" in cols and "ml_prob" in cols


# ------------------------------------------------------------------ v4 stop gate
STOP = {"drop_min": 0.5, "still_min": 0.5}


def _always_fires(model):
    """Copy of a model whose threshold is ~0: the network would raise an alert on every candidate, so only the gates decide."""
    m = copy.deepcopy(model)
    m["threshold"] = 1e-9
    m["gate_moving_kmh"] = 15.0
    return m


@pytest.mark.parametrize("kind,min_blocked", [("curb_hit", 0.95), ("railway_crossing", 0.95), ("speed_bump", 0.95), ("pothole", 0.95),
                                              ("speed_bump_series", 0.65)])   # the series is the known weak spot: ~74% blocked, see RESULTS_v4.md
def test_stop_gate_blocks_events_where_the_vehicle_keeps_going(kind, min_blocked):
    """With the network forced to say 'crash' every time, the gate alone must veto look-alikes where the vehicle keeps going."""
    m = _always_fires(MODELS["ml_model_v3.json"])
    m["gate_stop"] = STOP
    m2 = _always_fires(MODELS["ml_model_v3.json"])                       # same model, no stop gate
    n = 60
    blocked = sum(run(kind, 300 + s, model=m)[0] is None for s in range(n))
    open_ = sum(run(kind, 300 + s, model=m2)[0] is None for s in range(n))
    assert blocked >= open_                                              # the gate never lets more through
    assert blocked >= min_blocked * n, f"{kind}: stop gate blocked only {blocked}/{n}"


@pytest.mark.parametrize("kind", ["crash_high", "crash_mid", "crash_rollover"])
def test_stop_gate_does_not_block_real_crashes(kind):
    m = _always_fires(MODELS["ml_model_v3.json"])
    m["gate_stop"] = STOP
    fired = sum(run(kind, 400 + s, model=m)[0] is not None for s in range(30))
    assert fired >= 28, f"{kind}: stop gate blocked {30 - fired}/30 crashes"
