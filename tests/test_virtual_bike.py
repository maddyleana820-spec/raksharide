"""Engine cut-off, default-on, and the virtual bike (software stand-in for the tracker; proves the software chain only)."""
import time

from conftest import db_of, make_rider


def ticks(c, kmh, n, advance=True):
    """n one-per-second readings. Real time is not slept: reading timestamps are shifted back so they are 1 s apart ending now."""
    out = None
    for i in range(n):
        out = c.post("/api/me/vehicle/virtual/tick", json={"kmh": kmh})
        assert out.status_code == 200, out.data
        if advance:
            shift_back(c, 1.0)
    return out.json


def shift_back(c, secs):
    """Pretend `secs` passed: move stored timestamps (positions, running timers) back so 'now' is later relative to them."""
    app = c.application
    con = db_of(app)
    con.execute("UPDATE positions SET ts=ts-?", (secs,))
    con.execute("UPDATE vehicles SET pos_at=pos_at-?", (secs,))
    con.execute("UPDATE safety_sessions SET created_at=created_at-?, deadline_at=deadline_at-? WHERE status='counting'", (secs, secs))
    con.commit(); con.close()


def ign(c):
    return c.get("/api/me/vehicle/status").json["vehicle"]["ignition"]


def start_virtual(app, **kw):
    c, _ = make_rider(app, **kw)
    r = c.post("/api/me/vehicle/virtual", json={})
    assert r.status_code == 200 and r.json["tracker_id"].startswith("GH-V")
    return c


def test_cut_off_is_on_by_default_when_a_tracker_is_registered(app):
    c, _ = make_rider(app, complete=True)
    assert c.get("/api/me").json["vehicle"]["cut_enabled"] == 0               # nothing to cut without hardware
    c.post("/api/me/vehicle/tracker", json={})
    assert c.get("/api/me").json["vehicle"]["cut_enabled"] == 1
    assert c.put("/api/me/vehicle/settings", json={"cut_enabled": False}).json["vehicle"]["cut_enabled"] == 0     # rider can switch it off
    c.post("/api/me/vehicle/tracker", json={})                                  # rotating the key keeps the rider's choice
    assert c.get("/api/me").json["vehicle"]["cut_enabled"] == 0


def test_virtual_bike_needs_a_vehicle_and_refuses_if_real_tracker_exists(app):
    c, _ = make_rider(app, complete=False)
    assert c.post("/api/me/vehicle/virtual", json={}).status_code == 400
    c2, _ = make_rider(app, email="b@example.com", tracker=True)
    assert c2.post("/api/me/vehicle/virtual", json={}).status_code == 409
    c3, _ = make_rider(app, email="c@example.com")
    assert c3.post("/api/me/vehicle/virtual/tick", json={"kmh": 0}).status_code == 400          # not switched on


def test_tick_validates_speed(app):
    c = start_virtual(app)
    for bad in (-1, 500, "fast", None):
        assert c.post("/api/me/vehicle/virtual/tick", json={"kmh": bad}).status_code == 400


def test_engine_cuts_when_stopped_after_a_phone_drop(app):
    c = start_virtual(app)
    ticks(c, 0, 4)                                                              # standing still
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9}).json
    assert ign(c) == "cut_requested"
    out = ticks(c, 0, 3)
    assert out["ignition"] == "cut" and ign(c) == "cut"
    assert c.get("/api/me/vehicle/status").json["vehicle"]["virtual"] is True
    assert c.get("/api/safety/active").json["session"]["status"] == "counting"  # cutting the engine does not cancel or skip the timer


def test_engine_does_not_cut_while_moving_then_cuts_once_it_stops(app):
    c = start_virtual(app)
    ticks(c, 40, 4)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9})
    assert ticks(c, 40, 6)["ignition"] == "cut_requested"                       # refused every time: still moving
    sid = c.get("/api/safety/active").json["session"]["id"]
    from conftest import login_dispatcher
    con = db_of(c.application)
    assert con.execute("SELECT COUNT(*) FROM safety_log WHERE session_id=? AND event='cut_refused'", (sid,)).fetchone()[0] == 1     # logged once, not spammed
    assert ticks(c, 0, 1)["ignition"] == "cut_requested"                        # one stopped reading is not "proven stopped"
    assert ticks(c, 0, 4)["ignition"] == "cut"


def test_a_slow_crawl_just_under_the_limit_counts_as_stopped_and_just_over_does_not(app):
    c = start_virtual(app)
    c.post("/api/safety/trigger", json={"trigger": "unusual", "lat": 11.3, "lon": 76.9})
    assert ticks(c, 5.0, 6)["ignition"] == "cut_requested"                      # 5.0 is not < 5
    assert ticks(c, 4.9, 4)["ignition"] == "cut"


def test_holding_cancel_restores_the_engine(app):
    c = start_virtual(app)
    ticks(c, 0, 4)
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9}).json
    ticks(c, 0, 3)
    assert ign(c) == "cut"
    assert c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 3000}).status_code == 200
    assert ign(c) == "restore_requested"
    assert ticks(c, 0, 1)["ignition"] == "ok"
    assert ign(c) == "ok"


def test_restore_button_frees_a_cut_engine_with_no_timer(app):
    c = start_virtual(app)
    ticks(c, 0, 4)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9})
    ticks(c, 0, 3)
    from conftest import expire
    # the timer ends (escalates); the engine stays cut until the rider restores it
    expire(app); c.get("/api/safety/active")
    assert ign(c) == "cut"
    assert c.post("/api/me/vehicle/ignition/restore", json={}).status_code == 200
    assert ticks(c, 0, 1)["ignition"] == "ok"


def test_switching_cut_off_off_means_no_cut(app):
    c = start_virtual(app)
    c.put("/api/me/vehicle/settings", json={"cut_enabled": False})
    ticks(c, 0, 4)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9})
    assert ticks(c, 0, 5)["ignition"] == "ok"


def test_no_readings_means_no_cut_if_the_page_closes(app):
    """Readings stop (page closed / no network): stale data must never count as 'stopped'."""
    c = start_virtual(app)
    ticks(c, 0, 4)
    shift_back(c, 30)                                                           # last reading is now 30 s old
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9})
    assert ticks(c, 40, 1, advance=False)["ignition"] == "cut_requested"


def test_a_crash_never_resolves_itself_while_riding_but_a_drop_does(app):
    c = start_virtual(app, email="drop@example.com")
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.3, "lon": 76.9})
    ticks(c, 45, 25)                                                            # keeps riding at 45 km/h for 25 s
    assert c.get("/api/safety/active").json["session"]["status"] == "auto_resolved"
    c2 = start_virtual(app, email="crash@example.com")
    c2.post("/api/safety/trigger", json={"trigger": "crash", "lat": 11.3, "lon": 76.9})
    ticks(c2, 45, 25)
    assert c2.get("/api/safety/active").json["session"]["status"] == "counting"
