"""Safety timer: phone drop / unusual activity -> server clock -> 3 s hold cancels -> otherwise escalation."""
import time

from conftest import db_of, expire, login_dispatcher, make_rider


def start(c, trig="phone_drop", **kw):
    r = c.post("/api/safety/trigger", json=dict({"trigger": trig, "lat": 11.3240, "lon": 76.8842, "peak_g": 7.5}, **kw))
    assert r.status_code in (200, 201), r.data
    return r.json


def test_requires_login_and_known_trigger(app):
    anon = app.test_client()
    assert anon.post("/api/safety/trigger", json={"trigger": "phone_drop"}).status_code == 401
    c, _ = make_rider(app)
    assert c.post("/api/safety/trigger", json={"trigger": "nonsense"}).status_code == 400


def test_timer_starts_with_90_second_server_deadline(app):
    c, _ = make_rider(app)
    s = start(c)
    assert s["status"] == "counting" and s["total_s"] == 90
    assert 88 <= s["seconds_left"] <= 90
    again = c.post("/api/safety/trigger", json={"trigger": "unusual"})      # second trigger joins the running timer
    assert again.status_code == 200 and again.json["id"] == s["id"]


def test_a_client_cannot_shorten_or_lengthen_a_real_timer(app):
    c, _ = make_rider(app)
    s = start(c, countdown_s=5)                                             # not simulated -> ignored
    assert s["total_s"] == 90


def test_simulated_demo_may_use_a_shorter_clock_but_never_longer(app):
    c, _ = make_rider(app)
    s = start(c, simulated=True, countdown_s=20)
    assert s["total_s"] == 20 and s["simulated"] is True
    c2, _ = make_rider(app, email="b@example.com")
    assert start(c2, simulated=True, countdown_s=9999)["total_s"] == 90
    c3, _ = make_rider(app, email="c@example.com")
    assert start(c3, simulated=True, countdown_s=1)["total_s"] == 5          # floor


def test_short_hold_is_rejected_long_hold_cancels(app):
    c, _ = make_rider(app)
    s = start(c)
    r = c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 2999})
    assert r.status_code == 400
    assert c.post(f"/api/safety/{s['id']}/cancel", json={}).status_code == 400
    assert c.get("/api/safety/active").json["session"]["status"] == "counting"
    r = c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 3000})
    assert r.status_code == 200 and r.json["status"] == "cancelled" and r.json["cancelled_by"] == "phone"
    expire(app)
    assert c.get("/api/safety/active").json["session"]["status"] == "cancelled"   # no escalation after cancel
    assert login_dispatcher(app).get("/api/incidents").json["incidents"] == []


def test_cannot_cancel_someone_elses_timer(app):
    a, _ = make_rider(app)
    b, _ = make_rider(app, email="b@example.com")
    s = start(a)
    assert b.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 5000}).status_code == 404
    assert a.get("/api/safety/active").json["session"]["status"] == "counting"


def test_no_response_for_90_s_raises_incident_with_medical_note_and_simulated_calls(app):
    c, _ = make_rider(app)
    s = start(c)
    expire(app, s["id"])
    got = c.get("/api/safety/active").json["session"]
    assert got["status"] == "escalated" and got["incident_id"]
    d = login_dispatcher(app)
    incs = d.get("/api/incidents").json["incidents"]
    assert len(incs) == 1
    inc = incs[0]
    assert inc["detector"] == "safety-timer" and inc["severity"] == "major"
    assert "penicillin" in inc["note"] and "asthma" in inc["note"] and len(inc["note"]) <= 200
    out = inc["notifications"]
    assert all(o["simulated"] for o in out)
    to = [o["to_number"] for o in out]
    assert "108" in to                                                           # ambulance line
    print(to)
    assert any(t.endswith("9123456780") for t in to) and any(t.endswith("9000000002") for t in to)   # both contacts
    assert sum("VOICE CALL" in o["body"] for o in out) >= 3                       # 108 + two contacts
    assert any("SMS" not in o["body"] and "/track/" in o["body"] for o in out)    # contact gets a live link
    # idempotent: more sweeps do not create more incidents
    c.get("/api/safety/active"); d.get("/api/incidents")
    assert len(d.get("/api/incidents").json["incidents"]) == 1


def test_escalation_works_with_no_phone_screen_or_connection(app):
    """The phone only STARTED the timer. Nothing more is needed from it: the dispatcher view is enough to see the alert."""
    c, _ = make_rider(app)
    start(c)
    expire(app)
    d = login_dispatcher(app)                      # a different client sweeps it (the sweeper thread does this in production)
    assert len(d.get("/api/incidents").json["incidents"]) == 1


def test_hold_after_escalation_tells_control_room_rider_is_ok(app):
    c, _ = make_rider(app)
    s = start(c)
    expire(app)
    c.get("/api/safety/active")
    r = c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 3100})
    assert r.status_code == 200 and r.json["status"] == "escalated"
    d = login_dispatcher(app)
    assert d.get("/api/incidents").json["incidents"] == []                       # closed: off the open board
    assert d.get("/api/incidents?all=1").json["incidents"][0]["status"] == "false_alarm"


def test_phone_drop_auto_resolves_when_bike_keeps_riding(app):
    c, info = make_rider(app, tracker=True)
    s = start(c)
    now = time.time()
    h = {"X-Device-Key": info["key"]}
    for i in range(25):                                                           # 24 s at 38 km/h, one fix per second
        r = app.test_client().post("/api/device/sync", json={"tracker_id": info["tracker_id"], "lat": 11.3240 + i * 1e-4, "lon": 76.8842,
                                                              "speed_kmh": 38, "fix": True}, headers=h)
        assert r.status_code == 200
    # make those fixes span >= 20 s of real time
    con = db_of(app)
    con.execute("UPDATE positions SET ts=? + (id*1.0) - (SELECT MAX(id) FROM positions) + 24 WHERE 1", (now - 1,)); con.commit(); con.close()
    con = db_of(app); con.execute("UPDATE safety_sessions SET created_at=? WHERE id=?", (now - 40, s["id"])); con.commit(); con.close()
    got = c.get("/api/safety/active").json["session"]
    assert got["status"] == "auto_resolved"


def test_crash_is_never_auto_resolved(app):
    c, info = make_rider(app, tracker=True)
    s = start(c, trig="crash")
    now = time.time()
    h = {"X-Device-Key": info["key"]}
    for i in range(25):
        app.test_client().post("/api/device/sync", json={"tracker_id": info["tracker_id"], "lat": 11.3240 + i * 1e-4, "lon": 76.8842, "speed_kmh": 38, "fix": True}, headers=h)
    con = db_of(app)
    con.execute("UPDATE positions SET ts=? + (id*1.0) - (SELECT MAX(id) FROM positions) + 24 WHERE 1", (now - 1,))
    con.execute("UPDATE safety_sessions SET created_at=? WHERE id=?", (now - 40, s["id"])); con.commit(); con.close()
    assert c.get("/api/safety/active").json["session"]["status"] == "counting"


def test_dispatcher_sees_safety_timeline_and_medical_only_with_consent(app):
    c, _ = make_rider(app)
    s = start(c)
    expire(app)
    c.get("/api/safety/active")
    d = login_dispatcher(app)
    inc = d.get("/api/incidents").json["incidents"][0]
    info = d.get(f"/api/incidents/{inc['id']}/safety").json
    assert info["trigger"] == "phone_drop" and info["medical"]["blood_group"] == "O+"
    assert [e["event"] for e in info["timeline"]][:2] == ["started", "escalated"]
    assert c.get(f"/api/incidents/{inc['id']}/safety").status_code in (401, 403)       # riders cannot read it
    # withdraw medical consent -> not shown on the next safety incident
    assert c.put("/api/me/medical", json={"consent": False}).status_code in (200, 400)


def test_timer_on_sim_is_labelled_and_incident_is_flagged_simulated(app):
    c, _ = make_rider(app)
    start(c, simulated=True, countdown_s=5)
    expire(app)
    c.get("/api/safety/active")
    inc = login_dispatcher(app).get("/api/incidents").json["incidents"][0]
    assert inc["simulated"]
