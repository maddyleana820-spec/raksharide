import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402

GHAT = {"lat": 11.3240, "lon": 76.8842, "peak_g": 9.1, "speed_kmh": 58, "severity": "critical",
        "name": "Test Rider", "phone": "9999999999", "blood_group": "O+", "contact": "8888888888"}


@pytest.fixture()
def client(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True,
                      "RATE_LIMIT_PER_MIN": 0, "DISPATCH_PIN": "4321", "SECRET_KEY": "x"})
    return app.test_client()


def login(c):
    r = c.post("/login", data={"pin": "4321"})
    assert r.status_code == 302


def alert(c, cid="abc", **over):
    return c.post("/api/alerts", json={**GHAT, "client_id": cid, **over})


def test_pages_render(client):
    assert client.get("/").status_code == 200
    assert client.get("/rider").status_code == 302                 # needs a rider account now ...
    assert client.get("/rider?guest=1").status_code == 200          # ... except the no-account demo
    assert client.get("/sw.js").headers["Service-Worker-Allowed"] == "/"
    assert client.get("/healthz").json["ok"]


def test_dispatch_requires_login(client):
    assert client.get("/dispatch").status_code == 302
    assert client.get("/api/incidents").status_code == 401
    assert client.post("/login", data={"pin": "nope"}).status_code == 200
    login(client)
    assert client.get("/dispatch").status_code == 200


def test_alert_is_idempotent(client):
    r1 = alert(client)
    r2 = alert(client)
    assert r1.status_code == 201 and r2.status_code == 200
    login(client)
    assert len(client.get("/api/incidents").json["incidents"]) == 1


def test_alert_validation(client):
    assert client.post("/api/alerts", data="x").status_code == 400
    assert alert(client, "a", lat=51.5, lon=-0.12).status_code == 400          # not India
    assert alert(client, "b", lat=11.3, lon=None).status_code == 400           # half a location
    r = alert(client, "c", lat=None, lon=None)                                # no location: allowed
    assert r.status_code == 201


def test_no_location_incident_has_no_suggestions(client):
    alert(client, "c", lat=None, lon=None)
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    assert "suggest_hospitals" not in inc


def test_suggestions_critical_prefers_capable_hospital(client):
    alert(client)
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    top = inc["suggest_hospitals"]
    assert len(top) == 3
    assert top[0]["score"] <= top[1]["score"] <= top[2]["score"]
    # the closest unit to the Kallar-section crash should be Mettupalayam or Coonoor
    assert inc["suggest_ambulances"][0]["callsign"] in ("AMB-01", "AMB-02", "AMB-03")
    # busy ambulance (AMB-05) must never be offered
    assert all(a["callsign"] != "AMB-05" for a in inc["suggest_ambulances"])


def test_full_lifecycle_and_metrics(client):
    alert(client)
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    amb = inc["suggest_ambulances"][0]["id"]
    hosp = inc["suggest_hospitals"][0]["id"]
    r = client.post(f"/api/incidents/{inc['id']}/dispatch", json={"ambulance_id": amb, "hospital_id": hosp})
    assert r.status_code == 200 and r.json["status"] == "dispatched"
    assert r.json["time_to_dispatch_s"] is not None and r.json["eta_min"] is not None
    # ambulance can't be double-booked, incident can't be dispatched twice
    alert(client, "second")
    inc2 = [i for i in client.get("/api/incidents").json["incidents"] if i["client_id"] == "second"][0]
    assert client.post(f"/api/incidents/{inc2['id']}/dispatch",
                       json={"ambulance_id": amb, "hospital_id": hosp}).status_code == 409
    assert client.post(f"/api/incidents/{inc['id']}/dispatch",
                       json={"ambulance_id": amb, "hospital_id": hosp}).status_code == 409
    # rider sees assignment
    st = client.get("/api/alerts/abc/status").json
    assert st["status"] == "dispatched" and st["ambulance"] and st["hospital"]
    for s in ("on_scene", "transporting", "closed"):
        assert client.post(f"/api/incidents/{inc['id']}/status", json={"status": s}).status_code == 200
    m = client.get("/api/incidents?all=1").json["metrics"]
    assert m["total"] == 2 and m["median_time_to_dispatch_s"] is not None
    # ambulance freed after close
    amb_status = {a["id"]: a["status"] for a in client.get("/api/resources").json["ambulances"]}
    assert amb_status[amb] == "available"


def test_cannot_skip_dispatch(client):
    alert(client)
    login(client)
    iid = client.get("/api/incidents").json["incidents"][0]["id"]
    assert client.post(f"/api/incidents/{iid}/status", json={"status": "on_scene"}).status_code == 409
    assert client.post(f"/api/incidents/{iid}/status", json={"status": "bogus"}).status_code == 400


def test_rider_cancel_marks_false_alarm(client):
    alert(client)
    assert client.post("/api/alerts/abc/cancel").json["status"] == "false_alarm"
    login(client)
    assert client.get("/api/incidents").json["incidents"] == []
    assert client.get("/api/incidents?all=1").json["metrics"]["false_alarms"] == 1


def test_contact_notification_is_logged_as_simulated(client):
    alert(client)
    login(client)
    n = client.get("/api/incidents").json["incidents"][0]["notifications"]
    assert len(n) == 1 and n[0]["simulated"] == 1 and "Test Rider" in n[0]["body"]


def test_sms_inbound(client):
    body = "GH1 11.3240 76.8842 9.1 58 Test Rider"
    r = client.post("/api/sms/inbound", data={"From": "+919999999999", "Body": body})
    assert r.status_code == 201
    assert client.post("/api/sms/inbound", data={"From": "+919999999999", "Body": body}).status_code == 200
    assert client.post("/api/sms/inbound", data={"From": "x", "Body": "hello"}).status_code == 400
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    assert inc["source"] == "sms" and inc["severity"] == "critical" and inc["name"] == "Test Rider"


def test_text_is_stored_raw_and_escaped_client_side(client):
    # server stores text as given (truncated); the UI escapes on render (see dispatch.js esc())
    alert(client, name="<img src=x onerror=alert(1)>" + "A" * 500)
    login(client)
    n = client.get("/api/incidents").json["incidents"][0]["name"]
    assert len(n) <= 120


def test_reset(client):
    alert(client)
    login(client)
    assert client.post("/api/demo/reset").status_code == 200
    assert client.get("/api/incidents?all=1").json["incidents"] == []


def test_rate_limit(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "r.db"), "RATE_LIMIT_PER_MIN": 3, "SECRET_KEY": "x"})
    c = app.test_client()
    codes = [alert(c, f"id{i}").status_code for i in range(5)]
    assert codes[:3] == [201, 201, 201] and codes[3:] == [429, 429]
