"""Camera integration: webhook auth/validation, fusion with rider alerts, snapshots, and the video worker."""
import base64
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "integrations"))
import cameras as cam  # noqa: E402
from app import create_app  # noqa: E402

KEY = "test-key"
CAM1 = 1                                   # Sample CCTV - Coonoor Ghat Hairpin 7 at 11.3249, 76.8851
NEAR = {"lat": 11.3240, "lon": 76.8842, "peak_g": 9.1, "speed_kmh": 58, "severity": "critical", "name": "Rider"}


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "RATE_LIMIT_PER_MIN": 0,
                       "DISPATCH_PIN": "4321", "SECRET_KEY": "x", "CAMERA_KEY": KEY})


@pytest.fixture()
def c(app):
    return app.test_client()


def ev(c, etype="collision", conf=0.9, key=KEY, **extra):
    return c.post("/api/camera/events", json={"camera_id": CAM1, "event_type": etype, "confidence": conf, **extra},
                  headers={"X-Camera-Key": key})


def login(c):
    assert c.post("/login", data={"pin": "4321"}).status_code == 302


def incidents(c):
    return c.get("/api/incidents?all=1").json["incidents"]


def test_camera_key_is_required(c):
    assert ev(c, key="wrong").status_code == 401
    assert c.post("/api/camera/events", json={}).status_code == 401


def test_camera_api_can_be_switched_off(tmp_path):
    a = create_app({"DATABASE": str(tmp_path / "o.db"), "TESTING": True, "CAMERA_KEY": ""})
    assert a.test_client().post("/api/camera/events", json={}, headers={"X-Camera-Key": ""}).status_code == 503


@pytest.mark.parametrize("body,code", [
    ({"camera_id": 1, "event_type": "ufo", "confidence": 0.9}, 400),
    ({"camera_id": 1, "event_type": "collision", "confidence": 1.5}, 400),
    ({"camera_id": 1, "event_type": "collision", "confidence": "high"}, 400),
    ({"camera_id": 999, "event_type": "collision", "confidence": 0.9}, 404),
    ({"event_type": "collision", "confidence": 0.9}, 400),
    ({"lat": 51.5, "lon": -0.1, "event_type": "collision", "confidence": 0.9}, 400),
    ({"camera_id": 1, "event_type": "collision", "confidence": 0.9, "snapshot_jpeg_b64": "bm90IGEganBlZw=="}, 400),
])
def test_bad_camera_events_are_rejected(c, body, code):
    assert c.post("/api/camera/events", json=body, headers={"X-Camera-Key": KEY}).status_code == code


def test_serious_event_alone_opens_unverified_incident(c):
    r = ev(c, "collision", 0.9)
    assert r.status_code == 201 and r.json["action"] == "incident_created"
    login(c)
    inc = incidents(c)[0]
    assert inc["source"] == "camera" and inc["detector"] == "camera" and inc["confidence"] == "unverified"
    assert inc["peak_g"] is None and "verify" in inc["note"]
    assert inc["camera_evidence"][0]["event_type"] == "collision"


def test_low_confidence_and_log_only_events_do_not_open_incidents(c):
    assert ev(c, "collision", 0.4).json["action"] == "logged"
    assert ev(c, "stopped_vehicle", 0.99).json["action"] == "logged"
    login(c)
    assert incidents(c) == []


def test_camera_corroborates_rider_alert_instead_of_duplicating(c):
    c.post("/api/alerts", json={**NEAR, "client_id": "r1"})
    r = ev(c, "collision", 0.8)
    assert r.json["action"] == "corroborates_incident"
    login(c)
    inc = incidents(c)
    assert len(inc) == 1 and inc[0]["source"] != "camera"
    assert inc[0]["camera_evidence"] and inc[0]["camera_evidence"][0]["distance_m"] < 400


def test_second_event_from_same_camera_merges(c):
    first = ev(c).json
    second = ev(c).json
    assert second["action"] == "merged_into_camera_incident" and second["incident_id"] == first["incident_id"]
    login(c)
    assert len(incidents(c)) == 1


def test_far_away_camera_event_is_not_fused(c):
    c.post("/api/alerts", json={**NEAR, "client_id": "r1", "lat": 11.0168, "lon": 76.9558})   # ~35 km away
    assert ev(c).json["action"] == "incident_created"
    login(c)
    assert len(incidents(c)) == 2


def test_snapshot_is_stored_and_served_only_to_dispatcher(c):
    jpg = cam.demo_frame("collision", seed=1)
    r = ev(c, snapshot_jpeg_b64=base64.b64encode(jpg).decode())
    assert r.status_code == 201
    assert c.get("/api/snapshots/1").status_code == 401        # not logged in
    login(c)
    s = c.get("/api/snapshots/1")
    assert s.status_code == 200 and s.mimetype == "image/jpeg" and s.data == jpg
    assert incidents(c)[0]["camera_evidence"][0]["snapshot_ids"] == [1]


def test_rider_dashcam_snapshot_attached_to_alert(c):
    jpg = cam.demo_frame("collision", seed=2)
    c.post("/api/alerts", json={**NEAR, "client_id": "r2", "snapshot": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()})
    c.post("/api/alerts", json={**NEAR, "client_id": "r3", "snapshot": "data:image/jpeg;base64,AAAA"})   # junk is ignored
    login(c)
    by = {i["client_id"]: i for i in incidents(c)}
    assert len(by["r2"]["snapshot_ids"]) == 1 and by["r3"]["snapshot_ids"] == []


def test_camera_registry_and_demo_event(c):
    assert c.get("/api/cameras").status_code in (302, 401)
    login(c)
    cams = c.get("/api/cameras").json["cameras"]
    assert len(cams) >= 3 and all(x["source"].startswith("SAMPLE") for x in cams)
    assert c.post("/api/cameras", json={"name": "Mine", "lat": 11.2, "lon": 76.9}).status_code == 201
    assert c.post("/api/cameras", json={"name": "Bad", "lat": 0, "lon": 0}).status_code == 400
    r = c.post("/api/demo/camera-event", json={}).json
    assert r["action"] == "incident_created"
    inc = incidents(c)[0]
    assert inc["simulated"] == 1 and inc["camera_evidence"][0]["simulated"] and inc["camera_evidence"][0]["snapshot_ids"]


def test_possible_duplicates_are_flagged(c):
    c.post("/api/alerts", json={**NEAR, "client_id": "r1"})
    c.post("/api/alerts", json={**NEAR, "client_id": "r2", "lat": 11.3245})
    login(c)
    inc = incidents(c)
    assert all(len(i["related_incidents"]) == 1 for i in inc)


# ------------------------------------------------------------------ the video worker
def test_analyser_flags_synthetic_collision_but_not_overtake():
    import synth_video as sv
    from camera_worker import SceneAnalyzer

    def events(kind, seed):
        an, out = SceneAnalyzer(), []
        for t, fr in sv.clip(kind, seed):
            out += an.process(fr, t)
        return out
    hits = [any(e["event_type"] == "collision" for e in events("collision_tbone", s)) for s in (1000, 1001, 1002)]
    assert sum(hits) >= 2
    assert not any(e["event_type"] == "collision" for e in events("overtake", 1000))
    assert not any(e["event_type"] == "collision" for e in events("traffic_stop", 1000))


def test_worker_to_server_end_to_end(app):
    """The real worker code posts a detected synthetic collision to a real HTTP server; an incident appears."""
    from werkzeug.serving import make_server
    import synth_video as sv
    from camera_worker import SceneAnalyzer, post_event
    import cv2
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        an, posted = SceneAnalyzer(), []
        for t, fr in sv.clip("collision_tbone", 1001):
            for e in an.process(fr, t):
                ok, buf = cv2.imencode(".jpg", fr)
                posted.append(post_event(f"http://127.0.0.1:{srv.port}", KEY, CAM1, e, buf.tobytes(), simulated=True))
        assert any(p["action"] == "incident_created" for p in posted)
        cl = app.test_client()
        cl.post("/login", data={"pin": "4321"})
        inc = cl.get("/api/incidents").json["incidents"]
        assert len(inc) == 1 and inc[0]["source"] == "camera" and inc[0]["camera_evidence"][0]["snapshot_ids"]
    finally:
        srv.shutdown()
