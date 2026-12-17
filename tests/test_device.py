"""Handlebar tracker API: auth, sync, relay commands (with the stationary interlock), button (find phone / hold to cancel), own impact sensor."""
from conftest import COIMBATORE, db_of, expire, login_dispatcher, make_rider

import hwlogic


def sync(app, info, **kw):
    body = {"tracker_id": info["tracker_id"], "lat": COIMBATORE[0], "lon": COIMBATORE[1], "speed_kmh": 0, "fix": True}
    body.update(kw)
    return app.test_client().post("/api/device/sync", json=body, headers={"X-Device-Key": info["key"]})


def button(app, info, held_ms, **kw):
    body = {"tracker_id": info["tracker_id"], "held_ms": held_ms, "lat": COIMBATORE[0], "lon": COIMBATORE[1], "heading": 0}
    body.update(kw)
    return app.test_client().post("/api/device/button", json=body, headers={"X-Device-Key": info["key"]})


def test_device_auth(app):
    c, info = make_rider(app, tracker=True)
    cl = app.test_client()
    assert cl.post("/api/device/sync", json={"tracker_id": info["tracker_id"]}).status_code == 401                      # no key
    assert cl.post("/api/device/sync", json={"tracker_id": info["tracker_id"]}, headers={"X-Device-Key": "nope"}).status_code == 401
    assert cl.post("/api/device/sync", json={"tracker_id": "GH-NOPE"}, headers={"X-Device-Key": info["key"]}).status_code == 401
    assert cl.post("/api/device/button", json={"tracker_id": info["tracker_id"], "held_ms": 4000}).status_code == 401
    assert sync(app, info).status_code == 200


def test_tracker_key_is_stored_hashed_and_shown_once(app):
    c, info = make_rider(app, tracker=True)
    con = db_of(app)
    row = con.execute("SELECT * FROM vehicles WHERE tracker_id=?", (info["tracker_id"],)).fetchone()
    assert info["key"] not in " ".join(str(x) for x in tuple(row))
    again = c.post("/api/me/vehicle/tracker", json={}).json                    # re-register rotates the key, old one stops working
    assert again["tracker_key"] != info["key"]
    assert sync(app, info).status_code == 401


def test_sync_updates_bike_position_and_returns_params(app):
    c, info = make_rider(app, tracker=True)
    r = sync(app, info, lat=11.0200, lon=76.9600, speed_kmh=0, battery=88).json
    assert r["hold_ms"] == 3000 and r["interlock"]["max_kmh"] == hwlogic.INTERLOCK_MAX_KMH and r["session"] is None
    st = c.get("/api/me/vehicle/status").json["vehicle"]
    assert st["tracker_online"] and abs(st["bike"]["lat"] - 11.02) < 1e-6 and st["battery"] == 88


def test_out_of_india_or_garbage_position_ignored(app):
    c, info = make_rider(app, tracker=True)
    sync(app, info, lat=11.0200, lon=76.9600)
    sync(app, info, lat=0.0, lon=0.0)
    sync(app, info, lat="x", lon=None)
    b = c.get("/api/me/vehicle/status").json["vehicle"]["bike"]
    assert abs(b["lat"] - 11.02) < 1e-6


def test_find_phone_short_press_gives_distance_and_direction(app):
    c, info = make_rider(app, tracker=True)
    assert button(app, info, 200).json["available"] is False                       # phone has not reported yet
    assert c.post("/api/phone/position", json={"lat": COIMBATORE[0] + 0.0045, "lon": COIMBATORE[1], "acc": 8}).status_code == 200   # ~500 m north
    r = button(app, info, 200, heading=0).json
    assert r["action"] == "find" and r["available"] and 480 <= r["distance_m"] <= 520
    assert r["cardinal"] == "N" and r["arrow"] == 0 and r["text"].startswith("5")        # 0 = straight ahead
    r = button(app, info, 200, heading=90).json                                     # facing east: a phone to the north is on the LEFT
    assert r["arrow"] == 6 and -100 <= r["relative_deg"] <= -80
    r = button(app, info, 200, heading=180).json                                    # facing south: it is behind you
    assert r["arrow"] == 4
    assert button(app, info, 200, heading=None).json["arrow"] is None               # no compass: cardinal only


def test_find_phone_flags_stale_position(app):
    c, info = make_rider(app, tracker=True)
    c.post("/api/phone/position", json={"lat": COIMBATORE[0] + 0.001, "lon": COIMBATORE[1]})
    con = db_of(app); con.execute("UPDATE riders SET phone_at=phone_at-600"); con.commit(); con.close()
    r = button(app, info, 100).json
    assert r["stale"] is True and r["phone_age_s"] >= 600


def test_short_press_never_cancels(app):
    c, info = make_rider(app, tracker=True)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    for ms in (50, 1500, 2999):
        assert button(app, info, ms).json["action"] == "find"
    assert c.get("/api/safety/active").json["session"]["status"] == "counting"


def test_three_second_hold_on_tracker_cancels(app):
    c, info = make_rider(app, tracker=True)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    r = button(app, info, 3000).json
    assert r["action"] == "cancel" and r["cancelled"] is True
    s = c.get("/api/safety/active").json["session"]
    assert s["status"] == "cancelled" and s["cancelled_by"] == "tracker"
    expire(app)
    assert login_dispatcher(app).get("/api/incidents?all=1").json["incidents"] == []


def test_phone_screen_broken_scenario_tracker_alone_cancels_and_alone_escalates(app):
    """Impact sensor on the bike starts the timer with NO phone involvement; either hold on the bike cancels or the timer escalates."""
    c, info = make_rider(app, tracker=True)
    r = sync(app, info, event={"type": "impact", "peak_g": 6.2}).json
    assert r["session"]["status"] == "counting" and r["session"]["trigger"] == "device_impact"
    assert button(app, info, 3200).json["cancelled"] is True

    c2, info2 = make_rider(app, email="b@example.com", tracker=True)
    sync(app, info2, event={"type": "impact", "peak_g": 7})
    expire(app)
    r = sync(app, info2).json                                                       # next tracker sync sweeps and sees the escalation
    assert r["session"]["status"] == "escalated"
    assert len(login_dispatcher(app).get("/api/incidents").json["incidents"]) == 1


def test_ignition_cut_can_be_switched_off(app):
    c, info = make_rider(app, tracker=True, cut=False)                              # registering turns it on; the rider turned it off
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    assert sync(app, info).json["commands"] == []
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "ok"


def test_ignition_cut_command_only_when_enabled_and_then_needs_tracker_ack(app):
    c, info = make_rider(app, tracker=True, cut=True)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut_requested"     # only REQUESTED: nothing is cut yet
    r = sync(app, info).json
    cmds = [x for x in r["commands"] if x["cmd"] == "ignition_cut"]
    assert len(cmds) == 1
    # tracker refuses (bike still moving): stays requested, refusal is logged
    h = {"X-Device-Key": info["key"]}
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": cmds[0]["id"], "ok": False, "detail": "moving 31 km/h"}, headers=h)
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut_requested"
    sid = c.get("/api/safety/active").json["session"]["id"]
    con = db_of(app)
    assert any(e["event"] == "cut_refused" for e in con.execute("SELECT * FROM safety_log WHERE session_id=?", (sid,)))
    # tracker's GPS now shows it stopped: it cuts and confirms
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": cmds[0]["id"], "ok": True, "detail": "stopped"}, headers=h)
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut"


def test_hold_cancel_restores_ignition(app):
    c, info = make_rider(app, tracker=True, cut=True)
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0}).json
    cmd = sync(app, info).json["commands"][0]
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": cmd["id"], "ok": True}, headers={"X-Device-Key": info["key"]})
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut"
    assert c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 3000}).status_code == 200
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "restore_requested"
    cmds = sync(app, info).json["commands"]
    assert any(x["cmd"] == "ignition_restore" for x in cmds)
    restore = [x for x in cmds if x["cmd"] == "ignition_restore"][0]
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": restore["id"], "ok": True}, headers={"X-Device-Key": info["key"]})
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "ok"


def test_cancel_before_tracker_acts_removes_pending_cut(app):
    c, info = make_rider(app, tracker=True, cut=True)
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0}).json
    c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 4000})
    cmds = sync(app, info).json["commands"]
    assert not any(x["cmd"] == "ignition_cut" for x in cmds)


def test_long_hold_frees_a_cut_engine_even_when_no_timer_is_running(app):
    c, info = make_rider(app, tracker=True, cut=True)
    con = db_of(app); con.execute("UPDATE vehicles SET ignition='cut'"); con.commit(); con.close()
    r = button(app, info, 3500).json
    assert r.get("ignition_restore") is True
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "restore_requested"


def test_tracker_cannot_act_on_another_riders_vehicle(app):
    a, ia = make_rider(app, tracker=True)
    b, ib = make_rider(app, email="b@example.com", tracker=True)
    a.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    assert button(app, ib, 4000).json["cancelled"] is False                          # B's tracker cannot cancel A's timer
    assert a.get("/api/safety/active").json["session"]["status"] == "counting"


def test_tracker_fall_event_starts_the_timer_cuts_engine_and_never_auto_resolves(app):
    """The tracker's own tilt rule (hit, then lying on its side for 2 s, stopped) works with no phone involved."""
    c, info = make_rider(app, tracker=True, cut=True)
    r = sync(app, info, event={"type": "fall", "peak_g": 5.3}).json
    assert r["session"]["status"] == "counting" and r["session"]["trigger"] == "device_fall"
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "cut_requested"
    assert any(x["cmd"] == "ignition_cut" for x in r["commands"])
    assert "device_fall" in __import__("riderkit").NO_AUTO_RESOLVE                     # a detected fall is never auto-dismissed
    expire(app)
    assert sync(app, info).json["session"]["status"] == "escalated"
    inc = login_dispatcher(app).get("/api/incidents").json["incidents"]
    assert len(inc) == 1 and inc[0]["source"] == "safety"
    assert inc[0]["safety"]["trigger"] == "device_fall"


def test_tracker_fall_can_be_cancelled_by_the_3s_hold(app):
    c, info = make_rider(app, tracker=True)
    sync(app, info, event={"type": "fall", "peak_g": 4.4})
    assert button(app, info, 3200).json["cancelled"] is True


def test_refused_restore_is_logged_as_restore_not_cut(app):
    """Proximity lock (phone must be near the bike to restart it): the tracker may refuse ignition_restore with a reason."""
    c, info = make_rider(app, tracker=True, cut=True)
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0}).json
    cmd = sync(app, info).json["commands"][0]
    h = {"X-Device-Key": info["key"]}
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": cmd["id"], "ok": True}, headers=h)
    c.post(f"/api/safety/{s['id']}/cancel", json={"held_ms": 3000})
    restore = [x for x in sync(app, info).json["commands"] if x["cmd"] == "ignition_restore"][0]
    app.test_client().post("/api/device/ack", json={"tracker_id": info["tracker_id"], "command_id": restore["id"], "ok": False, "detail": "phone too far"}, headers=h)
    assert c.get("/api/me/vehicle/status").json["vehicle"]["ignition"] == "restore_requested"       # still pending, nothing pretended
    evs = [e["event"] for e in db_of(app).execute("SELECT * FROM safety_log WHERE session_id=?", (s["id"],))]
    assert "restore_refused" in evs and evs.count("cut_refused") == 0
