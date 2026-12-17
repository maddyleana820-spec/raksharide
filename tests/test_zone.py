"""Dead-zone watch: 'I am entering a stretch with no signal'. Silence for longer than the stretch should take (+ buffer)
nudges the contacts, then after a grace period opens a control-room welfare-check incident with the last known position."""
import time

import riderkit
from conftest import db_of, login_dispatcher, make_rider

START = {"stretch_km": 40, "speed_kmh": 40, "buffer_min": 20}


def begin(c, **kw):
    r = c.post("/api/zone/start", json=dict(START, **kw))
    assert r.status_code == 201, r.data
    return r.json


def age(app, seconds, col="last_seen"):
    """Move the watch's clock into the past (stands in for `seconds` of silence)."""
    con = db_of(app)
    con.execute(f"UPDATE zone_watches SET {col}={col}-? WHERE status IN ('active','overdue','escalated')", (seconds,))
    con.commit(); con.close()


def age_overdue(app, seconds):
    con = db_of(app)
    con.execute("UPDATE zone_watches SET overdue_at=overdue_at-? WHERE status='overdue'", (seconds,))
    con.commit(); con.close()


def outbox(app):
    con = db_of(app)
    rows = [dict(r) for r in con.execute("SELECT * FROM outbox ORDER BY id")]
    con.close()
    return rows


def test_limit_formula_matches_the_worked_example():
    assert riderkit.zone_limit_s(40, 40, 20) == 80 * 60            # 40 km at 40 km/h = 60 min, + 20 min buffer
    assert riderkit.zone_limit_s(10, 20, 5) == 35 * 60


def test_needs_login_and_validates_inputs(app):
    assert app.test_client().post("/api/zone/start", json=START).status_code == 401
    c, _ = make_rider(app)
    for bad in ({"stretch_km": 0}, {"stretch_km": 301}, {"stretch_km": "x"}, {"speed_kmh": 5}, {"speed_kmh": 200}, {"buffer_min": 1}, {"buffer_min": 500}):
        assert c.post("/api/zone/start", json=dict(START, **bad)).status_code == 400, bad
    assert c.post("/api/zone/start", json={"stretch_km": 300, "speed_kmh": 10, "buffer_min": 20}).status_code == 400     # 30 h: refused


def test_start_reports_the_alert_deadline(app):
    c, _ = make_rider(app)
    w = begin(c)
    assert w["status"] == "active" and w["limit_s"] == 4800 and w["grace_s"] == 600
    assert 4790 <= w["remaining_s"] <= 4800
    assert c.post("/api/zone/start", json=START).status_code == 409           # one watch at a time
    assert c.get("/api/zone").json["watch"]["id"] == w["id"]


def test_signs_of_life_keep_the_watch_quiet(app):
    c, info = make_rider(app, tracker=True)
    begin(c)
    age(app, 70 * 60)                                                           # 70 min silent: still inside the 80 min allowance
    assert c.get("/api/zone").json["watch"]["status"] == "active"
    assert c.get("/api/zone").json["watch"]["silent_s"] < 5                    # that GET itself proved the phone has signal
    age(app, 79 * 60)
    c.post("/api/phone/position", json={"lat": 11.30, "lon": 76.90})
    age(app, 79 * 60)
    app.test_client().post("/api/device/sync", json={"tracker_id": info["tracker_id"], "fix": False}, headers={"X-Device-Key": info["key"]})
    assert login_dispatcher(app).get("/api/incidents").json["incidents"] == []
    assert db_of(app).execute("SELECT status FROM zone_watches").fetchone()[0] == "active"


def test_silence_past_the_limit_nudges_the_contact_first(app):
    c, _ = make_rider(app)
    begin(c)
    d = login_dispatcher(app)
    age(app, 81 * 60)
    assert d.get("/api/incidents").json["incidents"] == []                      # the dashboard poll sweeps; nothing escalates yet
    z = db_of(app).execute("SELECT * FROM zone_watches").fetchone()
    assert z["status"] == "overdue"
    sms = [o for o in outbox(app) if o["incident_id"] is None]
    assert len(sms) == 1 and "9123456780" in sms[0]["to_number"] and "low-signal" in sms[0]["body"] and "ask them to open the app" in sms[0]["body"]


def test_still_silent_after_grace_opens_a_welfare_check_incident(app):
    c, info = make_rider(app, tracker=True)
    begin(c)
    c.post("/api/phone/position", json={"lat": 11.3240, "lon": 76.8842})
    t = app.test_client()
    t.post("/api/device/sync", json={"tracker_id": info["tracker_id"], "fix": True, "lat": 11.3500, "lon": 76.8900, "speed_kmh": 42, "heading": 45},
           headers={"X-Device-Key": info["key"]})
    age(app, 85 * 60)
    d = login_dispatcher(app)
    d.get("/api/incidents")                                                     # -> overdue
    age_overdue(app, 601)
    incs = d.get("/api/incidents").json["incidents"]                           # -> escalated
    assert len(incs) == 1
    i = incs[0]
    assert i["source"] == "overdue" and abs(i["lat"] - 11.35) < 1e-6 and i["severity"] == "major"
    assert "welfare check" in i["note"] and "not a confirmed crash" in i["note"] and "asthma" in i["note"] and "heading NE" in i["note"]
    z = i["zone"]
    assert z["status"] == "escalated" and z["stretch_km"] == 40 and z["limit_min"] == 80 and z["silent_min"] >= 85
    assert z["last_heard"]["source"] == "tracker" and z["medical"]["blood_group"] == "O+"
    assert [e["event"] for e in z["timeline"]] == ["started", "overdue", "escalated"]
    bodies = [o["body"] for o in outbox(app) if o["incident_id"] == i["id"]]
    assert len(bodies) == 2 and all("nothing heard from Asha K" in b and "11.35000,76.89000" in b for b in bodies)


def test_signal_back_during_the_grace_period_cancels_quietly(app):
    c, _ = make_rider(app)
    begin(c)
    age(app, 85 * 60)
    login_dispatcher(app).get("/api/incidents")
    assert db_of(app).execute("SELECT status FROM zone_watches").fetchone()[0] == "overdue"
    assert c.get("/api/zone").json["watch"]["status"] == "active"              # phone is online again
    age_overdue(app, 5000)
    assert login_dispatcher(app).get("/api/incidents").json["incidents"] == []


def test_rider_back_online_after_the_alert_updates_everyone(app):
    c, _ = make_rider(app)
    begin(c)
    age(app, 85 * 60)
    d = login_dispatcher(app)
    d.get("/api/incidents"); age_overdue(app, 601)
    iid = d.get("/api/incidents").json["incidents"][0]["id"]
    before = len(outbox(app))
    w = c.get("/api/zone").json["watch"]
    assert w["status"] == "ended" and w["end_reason"] == "regained_after_alert"
    inc = d.get("/api/incidents").json["incidents"][0]
    assert inc["id"] == iid and "back online" in inc["note"]                    # the dispatcher is told, and decides what to close
    assert len(outbox(app)) == before + 2 and "back online" in outbox(app)[-1]["body"]


def test_rider_can_end_the_watch_and_a_new_one_can_start(app):
    c, _ = make_rider(app)
    begin(c)
    assert c.post("/api/zone/end").status_code == 200
    assert c.post("/api/zone/end").status_code == 404
    assert begin(c)["status"] == "active"
    age(app, 90 * 60)                                                           # an ended watch can never alert (checked on the first one)
    con = db_of(app)
    assert con.execute("SELECT status FROM zone_watches ORDER BY id").fetchall()[0][0] == "ended"


def test_stale_fleet_positions_do_not_count_as_life(app):
    c, info = make_rider(app)
    c.post("/api/me/vehicle/tracker", json={})
    vid = db_of(app).execute("SELECT reg_no FROM vehicles").fetchone()[0]
    begin(c)
    age(app, 85 * 60)
    old = time.time() - 3 * 3600                                                # a position stamped before the watch began
    r = app.test_client().post("/api/fleet/position", json={"reg_no": vid, "lat": 11.3, "lon": 76.9, "speed_kmh": 30, "ts": old},
                               headers={"X-Fleet-Key": "fleet-test"})
    assert r.status_code == 200
    login_dispatcher(app).get("/api/incidents")
    assert db_of(app).execute("SELECT status FROM zone_watches").fetchone()[0] == "overdue"


def test_demo_clock_can_be_shortened_but_a_real_watch_cannot(app):
    c, _ = make_rider(app)
    assert begin(c, demo_limit_s=15)["limit_s"] == 4800                         # not simulated: ignored
    c.post("/api/zone/end")
    w = begin(c, simulated=True, demo_limit_s=15, demo_grace_s=6)
    assert w["limit_s"] == 15 and w["grace_s"] == 6 and w["simulated"] is True


def test_no_position_ever_heard_still_alerts_with_an_honest_location(app):
    c, _ = make_rider(app)
    begin(c)
    age(app, 85 * 60)
    d = login_dispatcher(app)
    d.get("/api/incidents"); age_overdue(app, 601)
    i = d.get("/api/incidents").json["incidents"][0]
    assert i["lat"] is None and "unknown" in " ".join(o["body"] for o in outbox(app))


def test_account_export_includes_and_delete_removes_dead_zone_data(app):
    """DPDP-style rights: the rider can download and delete the watch history (it holds last-known positions)."""
    c, _ = make_rider(app, tracker=True)
    begin(c)
    assert len(c.get("/api/me/export").json["dead_zone_watches"]) == 1
    assert c.post("/api/me/delete", json={"password": "correct-horse"}).json["ok"]
    con = db_of(app)
    assert con.execute("SELECT COUNT(*) FROM zone_watches").fetchone()[0] == 0 and con.execute("SELECT COUNT(*) FROM zone_log").fetchone()[0] == 0
