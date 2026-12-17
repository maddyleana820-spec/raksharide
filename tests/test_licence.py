"""Licence (DL / LL) step: format + consistency checks only. It does NOT verify the licence with any authority."""
import datetime

import pytest

import riderkit
from conftest import db_of, make_rider

DOB = datetime.date(1999, 4, 2)
TODAY = datetime.date(2026, 12, 10)


def check(kind="DL", number="TN37 20190001234", valid="2045-01-01", dob=DOB):
    return riderkit.check_licence(kind, number, valid, dob, today=TODAY)


def test_good_dl_is_normalised():
    n, exp, err = check()
    assert err is None and n == "TN37201900001234"[:2] + "37" + "2019" + "0001234" and exp == datetime.date(2045, 1, 1)
    assert check(number="tn-37-2019-0001234")[0] == n and check(number="TN37/2019/0001234")[0] == n


@pytest.mark.parametrize("number", ["", "TN37 2019 000123", "TN37 20190001234 9", "1234567890123456", "XX37 20190001234", "TN37 18990001234", "TN37 20310001234"])
def test_bad_dl_numbers_rejected(number):
    assert check(number=number)[2]


def test_licence_year_before_you_could_hold_one_is_rejected():
    assert "before you could" in check(number="TN37 20100001234")[2]          # born 1999: a 2010 licence is impossible
    assert check(number="TN37 20150001234")[2] is None                        # 16th birthday year: allowed (gearless vehicles)


def test_expired_or_missing_expiry_rejected():
    assert "expired" in check(valid="2026-12-09")[2]
    assert check(valid="2026-12-10")[2] is None                               # valid through today
    assert check(valid="")[2] and check(valid="not-a-date")[2] and check(valid="2200-01-01")[2]


def test_learner_licence_format_is_loose_and_says_so_in_the_docstring():
    assert check("LL", "TN37/LL/2025/123456")[2] is None
    assert check("LL", "123")[2]
    assert "NOT verified" in riderkit.check_licence.__doc__ or "nothing here asks" in riderkit.check_licence.__doc__
    assert check("PASSPORT", "TN37 20190001234")[2]


def test_endpoint_needs_basic_first_and_the_18_confirmation(app):
    c, _ = make_rider(app, complete=False)
    body = {"type": "DL", "number": "TN37 20190001234", "valid_until": "2045-01-01", "confirm_18": True}
    assert "basic details" in c.put("/api/me/licence", json=body).json["error"]
    c.put("/api/me/basic", json={"name": "Asha K", "phone": "9876543210", "dob": "1999-04-02", "gender": "female"})
    assert "Tick the box" in c.put("/api/me/licence", json={**body, "confirm_18": False}).json["error"]
    assert c.get("/api/me").json["next_step"] == "licence"
    me = c.put("/api/me/licence", json=body).json
    assert me["lic_type"] == "DL" and me["lic_confirmed_at"] and me["next_step"] == "vehicle"


def test_full_number_is_never_returned_only_masked(app):
    c, _ = make_rider(app)
    me = c.get("/api/me").json
    assert "lic_number" not in me and me["lic_number_masked"].endswith(me["lic_number_masked"][-4:]) and "*" in me["lic_number_masked"]
    assert "TN372019" not in c.get("/api/me/export").get_data(as_text=True)
    con = db_of(app)
    assert con.execute("SELECT lic_number FROM riders").fetchone()[0].startswith("TN372019")      # stored for the account only


def test_one_licence_one_account(app):
    a, _ = make_rider(app, email="a@example.com", licence="TN37 20190000001")
    b, _ = make_rider(app, email="b@example.com", complete=False, licence="TN37 20190000002")
    b.put("/api/me/basic", json={"name": "Bala", "phone": "9876543211", "dob": "1999-04-02", "gender": "male"})
    r = b.put("/api/me/licence", json={"type": "DL", "number": "TN37 20190000001", "valid_until": "2045-01-01", "confirm_18": True})
    assert r.status_code == 400 and "another account" in r.json["error"]


def test_licence_is_never_shown_to_the_control_room(app):
    from conftest import expire, login_dispatcher
    c, _ = make_rider(app)
    c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.0, "lon": 77.0})
    expire(app); c.get("/api/safety/active")
    d = login_dispatcher(app)
    blob = d.get("/api/incidents").get_data(as_text=True) + d.get("/api/export/incidents.csv").get_data(as_text=True)
    assert "TN372019" not in blob and "lic_" not in blob


def test_unconfirmed_licence_keeps_onboarding_incomplete(app):
    c, _ = make_rider(app)
    con = db_of(app); con.execute("UPDATE riders SET lic_confirmed_at=NULL"); con.commit(); con.close()
    assert c.get("/api/me").json["next_step"] == "licence" and not c.get("/api/me").json["onboarding_complete"]
    assert c.get("/rider").headers["Location"].endswith("/onboarding")


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    from app import create_app
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE riders(id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, pw_hash TEXT, created_at REAL, consent_at REAL, name TEXT, phone TEXT, dob TEXT, gender TEXT, city TEXT, address TEXT,"
                      "c1_name TEXT, c1_phone TEXT, c1_rel TEXT, c2_name TEXT, c2_phone TEXT, c2_rel TEXT, done_basic INTEGER DEFAULT 0, done_personal INTEGER DEFAULT 0, medical_state TEXT DEFAULT '', blood_group TEXT);"
                      "CREATE TABLE vehicles(id INTEGER PRIMARY KEY AUTOINCREMENT, rider_id INTEGER, reg_no TEXT, kind TEXT, tracker_id TEXT UNIQUE, cut_enabled INTEGER DEFAULT 0, ignition TEXT DEFAULT 'ok');"
                      "INSERT INTO riders(email, name) VALUES ('old@example.com','Old Rider');")
    con.commit(); con.close()
    create_app({"DATABASE": path, "TESTING": True, "SECRET_KEY": "x"})
    con = sqlite3.connect(path)
    assert {"lic_number", "lic_confirmed_at"} <= {r[1] for r in con.execute("PRAGMA table_info(riders)")}
    assert "virtual" in {r[1] for r in con.execute("PRAGMA table_info(vehicles)")}
    assert con.execute("SELECT name FROM riders").fetchone()[0] == "Old Rider"          # data kept
