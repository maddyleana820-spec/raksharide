import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "RATE_LIMIT_PER_MIN": 0, "DISPATCH_PIN": "4321",
                       "SECRET_KEY": "x", "FLEET_KEY": "fleet-test", "SAFETY_COUNTDOWN_S": 90})


def csrf_of(c, path):
    html = c.get(path).get_data(as_text=True)
    return html.split('name="_csrf" value="')[1].split('"')[0]


def make_rider(app, email="asha@example.com", complete=True, tracker=False, cut=False, licence=None):
    """A logged-in rider client with a finished profile (and optionally a registered tracker)."""
    import zlib
    licence = licence or "TN37 2019%07d" % (zlib.crc32(email.encode()) % 10**7)      # unique per rider (one licence, one account)
    c = app.test_client()
    tok = csrf_of(c, "/account/signup")
    r = c.post("/account/signup", data={"_csrf": tok, "email": email, "password": "correct-horse", "consent": "1"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/onboarding")
    if complete:
        assert c.put("/api/me/basic", json={"name": "Asha K", "phone": "98765 43210", "dob": "1999-04-02", "gender": "female", "city": "Coonoor"}).status_code == 200
        assert c.put("/api/me/licence", json={"type": "DL", "number": licence, "valid_until": "2045-01-01", "confirm_18": True}).status_code == 200
        assert c.put("/api/me/vehicle", json={"reg_no": "tn 37 ab 1234", "kind": "motorcycle", "make_model": "Honda Shine"}).status_code == 200
        assert c.put("/api/me/personal", json={"c1_name": "Meena", "c1_phone": "+91 91234 56780", "c1_rel": "mother",
                                               "c2_name": "Ravi", "c2_phone": "9000000002"}).status_code == 200
        assert c.put("/api/me/medical", json={"blood_group": "O+", "allergies": "penicillin", "conditions": "asthma", "consent": True}).status_code == 200
        assert c.put("/api/me/insurance", json={"status": "skipped"}).status_code == 200
    info = {}
    if tracker:
        t = c.post("/api/me/vehicle/tracker", json={}).json
        info = {"tracker_id": t["tracker_id"], "key": t["tracker_key"]}
        assert c.put("/api/me/vehicle/settings", json={"cut_enabled": bool(cut)}).status_code == 200      # registering turns it ON by default
    return c, info


def login_dispatcher(app):
    c = app.test_client()
    assert c.post("/login", data={"pin": "4321"}).status_code == 302
    return c


def db_of(app):
    import sqlite3
    con = sqlite3.connect(app.config["DATABASE"])
    con.row_factory = sqlite3.Row
    return con


def expire(app, sid=None):
    """Move a counting timer's deadline into the past (stands in for 90 s passing)."""
    con = db_of(app)
    con.execute("UPDATE safety_sessions SET deadline_at=? WHERE status='counting'" + (" AND id=%d" % sid if sid else ""), (1.0,))
    con.commit()
    con.close()


COIMBATORE = (11.0168, 76.9558)


def dev(c_info, **extra):
    d = {"tracker_id": c_info["tracker_id"]}
    d.update(extra)
    return d, {"X-Device-Key": c_info["key"]}
