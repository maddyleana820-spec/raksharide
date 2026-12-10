"""Fleet / locator-app position feeds: JSON webhook (X-Fleet-Key) and the OsmAnd/Traccar-style GET."""
import time

from conftest import db_of, make_rider


def hdr(key="fleet-test"):
    return {"X-Fleet-Key": key}


def test_fleet_key_required(app):
    c, info = make_rider(app, tracker=True)
    cl = app.test_client()
    p = {"positions": [{"tracker_id": info["tracker_id"], "lat": 11.02, "lon": 76.96, "speed_kmh": 30}]}
    assert cl.post("/api/fleet/position", json=p).status_code == 401
    assert cl.post("/api/fleet/position", json=p, headers=hdr("wrong")).status_code == 401
    assert cl.post("/api/fleet/position", json=p, headers=hdr()).status_code == 200


def test_fleet_batch_updates_vehicle_and_skips_unknown_ids(app):
    c, info = make_rider(app, tracker=True)
    r = app.test_client().post("/api/fleet/position", headers=hdr(), json={"positions": [
        {"tracker_id": info["tracker_id"], "lat": 11.02, "lon": 76.96, "speed_kmh": 12.5},
        {"tracker_id": "GH-UNKNOWN", "lat": 11.0, "lon": 77.0}]})
    assert r.status_code == 200
    b = c.get("/api/me/vehicle/status").json["vehicle"]["bike"]
    assert abs(b["lat"] - 11.02) < 1e-6 and b["speed_kmh"] == 12.5 and b["source"] == "fleet"


def test_fleet_batch_size_is_capped(app):
    c, info = make_rider(app, tracker=True)
    r = app.test_client().post("/api/fleet/position", headers=hdr(), json={"positions": [{"tracker_id": info["tracker_id"], "lat": 11.0, "lon": 77.0}] * 101})
    assert r.status_code == 400


def test_replayed_or_out_of_order_position_does_not_move_the_bike_back(app):
    c, info = make_rider(app, tracker=True)
    now = time.time()
    cl = app.test_client()
    cl.post("/api/fleet/position", headers=hdr(), json={"positions": [{"tracker_id": info["tracker_id"], "lat": 11.05, "lon": 76.96, "ts": now}]})
    cl.post("/api/fleet/position", headers=hdr(), json={"positions": [{"tracker_id": info["tracker_id"], "lat": 11.00, "lon": 76.90, "ts": now - 120}]})
    assert abs(c.get("/api/me/vehicle/status").json["vehicle"]["bike"]["lat"] - 11.05) < 1e-6


def test_future_timestamps_are_clamped(app):
    c, info = make_rider(app, tracker=True)
    app.test_client().post("/api/fleet/position", headers=hdr(), json={"positions": [{"tracker_id": info["tracker_id"], "lat": 11.05, "lon": 76.96, "ts": time.time() + 86400}]})
    con = db_of(app)
    assert con.execute("SELECT MAX(ts) m FROM positions").fetchone()["m"] < time.time() + 10


def test_osmand_get_converts_knots_to_kmh(app):
    c, info = make_rider(app, tracker=True)
    r = app.test_client().get(f"/api/fleet/osmand/fleet-test?id={info['tracker_id']}&lat=11.02&lon=76.96&speed=10&bearing=90")
    assert r.status_code == 200
    b = c.get("/api/me/vehicle/status").json["vehicle"]["bike"]
    assert abs(b["speed_kmh"] - 18.5) < 0.1                                           # 10 kn = 18.52 km/h
    assert app.test_client().get(f"/api/fleet/osmand/wrong?id={info['tracker_id']}&lat=11&lon=77").status_code == 401


def test_osmand_unknown_device_404(app):
    make_rider(app, tracker=True)
    assert app.test_client().get("/api/fleet/osmand/fleet-test?id=NOPE&lat=11&lon=77").status_code == 404


def test_fleet_positions_feed_the_find_and_auto_resolve_logic_like_device_ones(app):
    """A locator app (no tracker firmware) still gives the dispatcher the bike position in the safety info."""
    c, info = make_rider(app, tracker=True)
    app.test_client().post("/api/fleet/position", headers=hdr(), json={"positions": [{"tracker_id": info["tracker_id"], "lat": 11.02, "lon": 76.96, "speed_kmh": 0}]})
    c.post("/api/phone/position", json={"lat": 11.0245, "lon": 76.96})
    st = c.get("/api/me/vehicle/status").json["vehicle"]
    assert 480 <= st["phone_to_bike_m"] <= 520
