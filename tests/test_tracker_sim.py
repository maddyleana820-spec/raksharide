"""The tracker simulator (same logic as the firmware) against the REAL server API: the whole chain without hardware."""
import hwlogic
from conftest import login_dispatcher, make_rider
from integrations.device_simulator import Tracker

LAT, LON = 11.0168, 76.9558


def make_tracker(app, info):
    cl = app.test_client()
    def post(path, body, headers):
        r = cl.post(path, json=body, headers=headers)
        assert r.status_code == 200, (path, r.status_code, r.data)
        return r.json
    return Tracker(info["tracker_id"], info["key"], post)


def run(tr, t0, sec, kmh, **kw):
    t = t0
    while t < t0 + sec:
        tr.tick(t, kw.get("lat", LAT), kw.get("lon", LON), kmh, fix=kw.get("fix", True), pressed=kw.get("pressed", False), heading=kw.get("heading"), impact_g=None)
        t += 0.1
    return t


def test_moving_bike_refuses_to_cut_then_cuts_once_stopped(app):
    c, info = make_rider(app, tracker=True, cut=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 6, 40.0)                                                         # riding at 40 km/h
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": LAT, "lon": LON})   # phone falls while still riding
    t = run(tr, t, 6, 40.0)
    assert tr.relay == "ok", "must NOT cut while the bike is moving"
    assert any("refused" in m for _, m in tr.log)
    t = run(tr, t, 8, 0.0)                                                          # bike comes to rest
    assert tr.relay == "cut"
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut"


def test_no_gps_fix_never_cuts(app):
    """Fix lost (tunnel, jamming, antenna off) well before the timer starts: stale readings must not count as 'stopped'."""
    c, info = make_rider(app, tracker=True, cut=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 3, 0.0)
    t = run(tr, t, 8, 0.0, fix=False, lat=None, lon=None)                             # 8 s with no fix
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": LAT, "lon": LON})
    t = run(tr, t, 15, 0.0, fix=False, lat=None, lon=None)
    assert tr.relay == "ok"
    assert any("no GPS fix" in m for _, m in tr.log)


def test_fresh_stopped_fix_just_before_the_trigger_does_allow_the_cut(app):
    """The other side of the interlock: proven-stopped within the last few seconds is enough."""
    c, info = make_rider(app, tracker=True, cut=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 3, 0.0)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": LAT, "lon": LON})
    run(tr, t, 3, 0.0)
    assert tr.relay == "cut"


def test_hold_three_seconds_cancels_and_restores_the_engine(app):
    c, info = make_rider(app, tracker=True, cut=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 5, 0.0)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": LAT, "lon": LON})
    t = run(tr, t, 6, 0.0)
    assert tr.relay == "cut"
    assert tr.oled(t)[0].startswith("!!") or "EMERGENCY" in tr.oled(t)[0]
    t = run(tr, t, 2.5, 0.0, pressed=True)                                          # clearly not long enough
    t = run(tr, t, 0.5, 0.0, pressed=False)
    assert c.get("/api/safety/active").json["session"]["status"] == "counting"
    t = run(tr, t, 3.4, 0.0, pressed=True)                                          # a real 3 s hold
    t = run(tr, t, 3.0, 0.0, pressed=False)
    assert c.get("/api/safety/active").json["session"]["status"] == "cancelled"
    assert tr.relay == "ok"
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "ok"
    assert login_dispatcher(app).get("/api/incidents?all=1").json["incidents"] == []


def test_short_press_shows_distance_and_direction_on_oled(app):
    c, info = make_rider(app, tracker=True)
    tr = make_tracker(app, info)
    c.post("/api/phone/position", json={"lat": LAT + 0.0009, "lon": LON, "acc": 6})        # ~100 m north
    t = run(tr, 0, 2, 0.0, heading=0.0)
    t = run(tr, t, 0.3, 0.0, pressed=True, heading=0.0)
    t = run(tr, t, 0.5, 0.0, pressed=False, heading=0.0)
    lines = tr.oled(t)
    assert lines[0] == "FIND PHONE"
    assert "100 m" in " ".join(lines) and "toward N" in " ".join(lines) and "^" in " ".join(lines)


def test_oled_countdown_matches_server_clock(app):
    c, info = make_rider(app, tracker=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 2, 0.0)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": LAT, "lon": LON})
    t = run(tr, t, 2, 0.0)
    txt = tr.oled(t)[2].strip()
    assert txt.startswith("01:") or txt.startswith("00:5") or txt.startswith("01:2") or txt.startswith("01:3"), txt


def test_dead_phone_bike_impact_alone_leads_to_emergency_call_if_nobody_holds_the_button(app):
    c, info = make_rider(app, tracker=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 3, 50.0)
    tr.tick(t, LAT, LON, 50.0, impact_g=7.5)                                        # the phone never says a word
    from conftest import expire
    expire(app)
    run(tr, t + 0.1, 2, 0.0)
    assert tr.session["status"] == "escalated"
    assert "ALERT SENT" in tr.oled(t + 3)[0]
    assert len(login_dispatcher(app).get("/api/incidents").json["incidents"]) == 1


def test_fall_event_through_simulator_starts_timer_and_cuts_when_stopped(app):
    """Hit + lying on its side, reported by the tracker alone (no phone): timer starts, engine cut once the bike is proven stopped."""
    c, info = make_rider(app, tracker=True, cut=True)
    tr = make_tracker(app, info)
    t = run(tr, 0, 6, 0.0)
    tr.tick(t, LAT, LON, 0.0, fall_g=5.2)
    t = run(tr, t + 0.1, 8, 0.0)
    assert tr.session and tr.session["trigger"] == "device_fall"
    assert tr.relay == "cut"
    assert any("fall rule" in m for _, m in tr.log)
