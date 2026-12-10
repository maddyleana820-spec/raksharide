"""v4 product features: bystander report, family tracking link, hospital pre-alert, CSV export, crash hotspots."""
import csv
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402

SPOT = {"lat": 11.3240, "lon": 76.8842}


@pytest.fixture()
def client(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True,
                      "RATE_LIMIT_PER_MIN": 0, "DISPATCH_PIN": "4321", "SECRET_KEY": "x"})
    return app.test_client()


def login(c):
    assert c.post("/login", data={"pin": "4321"}).status_code == 302


def test_new_pages_render_without_login(client):
    for url in ("/report", "/track/some-random-token"):
        assert client.get(url).status_code == 200
    assert client.get("/track/cam-1").status_code == 404          # guessable camera ids are never exposed
    assert b"/report" in client.get("/").data


def test_bystander_report_is_flagged_unverified(client):
    r = client.post("/api/alerts", json={**SPOT, "client_id": "by1", "reporter": "bystander",
                                         "severity": "critical", "note": "truck vs bike"})
    assert r.status_code == 201
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    assert inc["source"] == "bystander" and inc["detector"] == "bystander"
    assert inc["confidence"] == "reported"            # never "high": a stranger's report is not verified
    assert inc["name"] is None and inc["phone"] is None


def test_bystander_cannot_claim_a_learned_detector_or_simulate_camera(client):
    client.post("/api/alerts", json={**SPOT, "client_id": "by2", "reporter": "bystander",
                                     "detector": "ml-v9", "confidence": "high"})
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    assert inc["detector"] == "bystander" and inc["confidence"] == "reported"


def test_ml_v3_is_an_accepted_detector_label(client):
    client.post("/api/alerts", json={**SPOT, "client_id": "m3", "detector": "ml-v3", "ml_prob": 0.91, "peak_g": 8})
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    assert inc["detector"] == "ml-v3" and inc["ml_prob"] == 0.91


def test_family_sms_contains_tracking_link_and_status_has_no_pii(client):
    client.post("/api/alerts", json={**SPOT, "client_id": "tok123", "name": "Asha", "phone": "9999999999",
                                     "contact": "8888888888", "blood_group": "O+", "severity": "major"})
    login(client)
    inc = client.get("/api/incidents").json["incidents"][0]
    sms = [n for n in inc["notifications"] if n["to_number"] == "8888888888"]
    assert sms and "/track/tok123" in sms[0]["body"] and sms[0]["simulated"] == 1
    pub = client.get("/api/alerts/tok123/status").json
    assert set(pub) == {"client_id", "status", "created_at", "ambulance", "eta_min", "hospital"}


def test_dispatch_sends_hospital_prealert(client):
    client.post("/api/alerts", json={**SPOT, "client_id": "hp1", "severity": "critical", "blood_group": "B+"})
    login(client)
    iid = client.get("/api/incidents").json["incidents"][0]["id"]
    res = client.get("/api/resources").json
    hosp = next(h for h in res["hospitals"] if h.get("phone"))
    amb = next(a for a in res["ambulances"] if a["status"] == "available")
    r = client.post(f"/api/incidents/{iid}/dispatch", json={"ambulance_id": amb["id"], "hospital_id": hosp["id"]})
    assert r.status_code == 200
    msgs = [n for n in r.json["notifications"] if n["to_number"] == hosp["phone"]]
    assert msgs and "pre-alert" in msgs[0]["body"] and "critical" in msgs[0]["body"] and "B+" in msgs[0]["body"]
    assert msgs[0]["simulated"] == 1


def test_csv_export_is_auth_only_and_has_no_personal_data(client):
    client.post("/api/alerts", json={**SPOT, "client_id": "c1", "name": "Asha Secret", "phone": "9876543210",
                                     "contact": "8888888888", "blood_group": "AB-"})
    assert client.get("/api/export/incidents.csv").status_code == 401
    login(client)
    r = client.get("/api/export/incidents.csv")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    body = r.get_data(as_text=True)
    for secret in ("Asha", "9876543210", "8888888888", "AB-"):
        assert secret not in body
    rows = list(csv.DictReader(io.StringIO(body)))
    assert len(rows) == 1 and rows[0]["source"] == "app" and "name" not in rows[0]


def test_blackspots_need_two_real_incidents_and_exclude_sim_and_false_alarms(client):
    login(client)
    assert client.get("/api/blackspots").json["blackspots"] == []
    client.post("/api/alerts", json={**SPOT, "client_id": "b1"})
    assert client.get("/api/blackspots").json["blackspots"] == []           # one incident is not a pattern
    client.post("/api/alerts", json={**SPOT, "lat": 11.3243, "client_id": "b2"})
    client.post("/api/alerts", json={**SPOT, "client_id": "b3", "simulated": True})
    spots = client.get("/api/blackspots").json["blackspots"]
    assert len(spots) == 1 and spots[0]["count"] == 2                       # the simulated one is not counted
    client.post("/api/alerts/b2/cancel")
    assert client.get("/api/blackspots").json["blackspots"] == []           # false alarm drops out
    c2 = create_app({"DATABASE": ":memory:", "TESTING": True}).test_client()
    assert c2.get("/api/blackspots").status_code == 401
