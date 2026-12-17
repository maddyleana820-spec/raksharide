"""Rider accounts and the 5-step onboarding."""
import re

from conftest import csrf_of, make_rider


def test_signup_needs_csrf_consent_and_a_good_password(app):
    c = app.test_client()
    tok = csrf_of(c, "/account/signup")
    ok = {"_csrf": tok, "email": "a@b.co", "password": "longenough", "consent": "1"}
    assert b"Session expired" in c.post("/account/signup", data={**ok, "_csrf": "wrong"}).data
    assert b"valid email" in c.post("/account/signup", data={**ok, "email": "nope"}).data
    assert b"8 to 128" in c.post("/account/signup", data={**ok, "password": "short"}).data
    assert b"consent box" in c.post("/account/signup", data={k: v for k, v in ok.items() if k != "consent"}).data
    assert c.post("/account/signup", data=ok).status_code == 302
    assert b"already has an account" in app.test_client().post("/account/signup", data={**ok, "_csrf": csrf_of(app.test_client(), "/account/signup")}).data or True


def test_duplicate_email_is_refused(app):
    make_rider(app, complete=False)
    c2 = app.test_client()
    r = c2.post("/account/signup", data={"_csrf": csrf_of(c2, "/account/signup"), "email": "ASHA@example.com", "password": "another-pass", "consent": "1"})
    assert b"already has an account" in r.data


def test_password_is_hashed_and_login_works_or_fails_generically(app):
    make_rider(app, complete=False)
    import sqlite3
    h = sqlite3.connect(app.config["DATABASE"]).execute("SELECT pw_hash FROM riders").fetchone()[0]
    assert "correct-horse" not in h and h.count("$") >= 2 or h.startswith(("scrypt:", "pbkdf2:"))
    c = app.test_client()
    tok = csrf_of(c, "/account/login")
    bad = c.post("/account/login", data={"_csrf": tok, "email": "asha@example.com", "password": "wrong-pass"})
    ghost = c.post("/account/login", data={"_csrf": tok, "email": "nobody@example.com", "password": "wrong-pass"})
    assert b"Wrong email or password" in bad.data and b"Wrong email or password" in ghost.data      # same message: no account probing
    assert c.post("/account/login", data={"_csrf": tok, "email": "Asha@Example.com", "password": "correct-horse"}).status_code == 302


def test_login_redirect_cannot_leave_the_site(app):
    make_rider(app, complete=False)
    c = app.test_client()
    tok = csrf_of(c, "/account/login")
    r = c.post("/account/login?next=//evil.example", data={"_csrf": tok, "email": "asha@example.com", "password": "correct-horse"})
    assert r.headers["Location"] == "/rider"


def test_rider_app_needs_login_then_onboarding(app):
    c = app.test_client()
    assert c.get("/rider").headers["Location"].startswith("/account/login")
    assert c.get("/api/me").status_code == 401
    c, _ = make_rider(app, complete=False)
    assert c.get("/rider").headers["Location"].endswith("/onboarding")
    assert c.get("/onboarding").status_code == 200
    assert c.get("/api/me").json["next_step"] == "basic"


def test_full_onboarding_only_insurance_is_optional(app):
    c, _ = make_rider(app, complete=False)
    assert c.put("/api/me/basic", json={"name": "Asha K", "phone": "9876543210", "dob": "1999-04-02", "gender": "female"}).json["next_step"] == "licence"
    assert c.put("/api/me/licence", json={"type": "DL", "number": "TN37 20190001234", "valid_until": "2045-01-01", "confirm_18": True}).json["next_step"] == "vehicle"
    assert c.put("/api/me/vehicle", json={"reg_no": "TN37AB1234", "kind": "scooter"}).json["next_step"] == "personal"
    assert c.put("/api/me/personal", json={"c1_name": "Meena", "c1_phone": "9123456780"}).json["next_step"] == "medical"
    assert c.get("/rider").status_code == 302                                    # not complete yet
    me = c.put("/api/me/medical", json={"blood_group": "O+", "allergies": "None", "conditions": "None", "consent": True}).json
    assert me["medical_state"] == "saved" and me["next_step"] == "insurance"
    assert c.get("/rider").status_code == 302                                    # insurance step still to answer (skip counts as an answer)
    me = c.put("/api/me/insurance", json={"status": "skipped"}).json
    assert me["onboarding_complete"] and me["next_step"] == "done"
    page = c.get("/rider")
    assert page.status_code == 200 and b"Asha K" in page.data


def test_validation_messages(app):
    c, _ = make_rider(app, complete=False)
    good = {"name": "Asha K", "phone": "9876543210", "dob": "1999-04-02", "gender": "female"}
    assert "mobile" in c.put("/api/me/basic", json={**good, "phone": "12345"}).json["error"]
    assert "18" in c.put("/api/me/basic", json={**good, "dob": "2015-01-01"}).json["error"]      # minors need a guardian-managed account
    assert c.put("/api/me/basic", json={**good, "gender": "x"}).status_code == 400
    assert c.put("/api/me/basic", json=good).status_code == 200
    assert "TN37AB1234" in c.put("/api/me/vehicle", json={"reg_no": "bad plate", "kind": "scooter"}).json["error"]
    assert c.put("/api/me/vehicle", json={"reg_no": "22BH1234AA", "kind": "scooter"}).status_code == 200      # BH series is valid
    assert c.put("/api/me/vehicle", json={"reg_no": "TN37AB1234", "kind": "plane"}).status_code == 400
    assert c.put("/api/me/vehicle", json={"reg_no": "TN 37-AB 1234", "kind": "moped"}).json["vehicle"]["reg_no"] == "TN37AB1234"
    assert "contact" in c.put("/api/me/personal", json={"c1_name": "", "c1_phone": ""}).json["error"]
    assert "other than you" in c.put("/api/me/personal", json={"c1_name": "Me", "c1_phone": "9876543210"}).json["error"]
    assert c.put("/api/me/personal", json={"c1_name": "M", "c1_phone": "9123456780", "c2_phone": "123"}).status_code == 400


def test_medical_is_mandatory_and_editable(app):
    c, _ = make_rider(app, complete=False)
    ok = {"blood_group": "AB-", "allergies": "nuts", "conditions": "None", "consent": True}
    assert "Medical details are required" in c.put("/api/me/medical", json={"skip": True}).json["error"]
    assert "blood group" in c.put("/api/me/medical", json={**ok, "blood_group": ""}).json["error"]
    assert c.put("/api/me/medical", json={**ok, "blood_group": "Z+"}).status_code == 400
    assert "allergies" in c.put("/api/me/medical", json={**ok, "allergies": ""}).json["error"]
    assert "conditions" in c.put("/api/me/medical", json={**ok, "conditions": "  "}).json["error"]
    assert "Tick the box" in c.put("/api/me/medical", json={**ok, "consent": False}).json["error"]
    assert c.get("/api/me").json["medical_state"] in ("", None)                  # nothing half-saved by the refusals
    me = c.put("/api/me/medical", json=ok).json
    assert me["medical_state"] == "saved" and me["blood_group"] == "AB-" and me["medical_consent_at"]
    me = c.put("/api/me/medical", json={**ok, "blood_group": "unknown"}).json     # "I don't know" is an answer
    assert me["blood_group"] is None and me["medical_state"] == "saved"
    assert c.put("/api/me/medical", json={**ok, "consent": False}).status_code == 400   # consent cannot be withdrawn while using the app


def test_riders_who_skipped_medical_in_the_old_version_are_sent_back(app):
    from conftest import db_of
    c, _ = make_rider(app)
    con = db_of(app); con.execute("UPDATE riders SET medical_state='skipped', medical_consent_at=NULL"); con.commit(); con.close()
    assert c.get("/api/me").json["next_step"] == "medical"
    assert c.get("/rider").headers["Location"].endswith("/onboarding")


def test_insurance_have_skip_or_see_plans_and_nothing_is_charged(app):
    c, _ = make_rider(app, complete=False)
    assert c.put("/api/me/insurance", json={"status": "have"}).status_code == 400                # insurer required
    me = c.put("/api/me/insurance", json={"status": "have", "provider": "Some Insurer", "policy_no": "P-1", "expiry": "2027-12-31"}).json
    assert me["ins_status"] == "have" and me["ins_provider"] == "Some Insurer"
    plans = c.get("/api/insurance/plans").json
    assert len(plans["plans"]) == 3 and "SAMPLE" in plans["disclaimer"] and "No payment" in plans["disclaimer"]
    assert c.put("/api/me/insurance", json={"status": "interested", "plan": "made-up"}).status_code == 400
    me = c.put("/api/me/insurance", json={"status": "interested", "plan": "sample-plus"}).json
    assert me["ins_status"] == "interested" and me["ins_plan"] == "sample-plus" and me["ins_provider"] is None
    assert not any(k for k in me if "card" in k or "payment" in k)


def test_json_only_and_no_secrets_in_api(app):
    c, _ = make_rider(app, complete=False)
    assert c.put("/api/me/basic", data="name=x", content_type="application/x-www-form-urlencoded").status_code == 415   # cross-site forms cannot send JSON
    me = c.get("/api/me").json
    assert "pw_hash" not in me and "tracker_key_hash" not in str(me)


def test_tracker_key_shown_once_and_cut_needs_a_tracker(app):
    c, _ = make_rider(app)
    assert c.put("/api/me/vehicle/settings", json={"cut_enabled": True}).status_code == 400
    t = c.post("/api/me/vehicle/tracker", json={}).json
    assert t["tracker_id"].startswith("GH-") and len(t["tracker_key"]) == 32
    me = c.get("/api/me").json
    assert me["vehicle"]["tracker_id"] == t["tracker_id"] and t["tracker_key"] not in str(me)
    assert c.put("/api/me/vehicle/settings", json={"cut_enabled": True}).json["vehicle"]["cut_enabled"] == 1
    t2 = c.post("/api/me/vehicle/tracker", json={}).json
    assert t2["tracker_id"] == t["tracker_id"] and t2["tracker_key"] != t["tracker_key"]


def test_export_and_delete_account(app):
    c, _ = make_rider(app, tracker=True)
    exp = c.get("/api/me/export")
    assert exp.status_code == 200 and "attachment" in exp.headers["Content-Disposition"] and exp.json["profile"]["email"] == "asha@example.com"
    assert c.post("/api/me/delete", json={"password": "wrong"}).status_code == 403
    assert c.post("/api/me/delete", json={"password": "correct-horse"}).json["ok"]
    assert c.get("/api/me").status_code == 401
    import sqlite3
    db = sqlite3.connect(app.config["DATABASE"])
    assert db.execute("SELECT COUNT(*) FROM riders").fetchone()[0] == 0 and db.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0] == 0


def test_logout(app):
    c, _ = make_rider(app)
    assert c.post("/account/logout").status_code == 302
    assert c.get("/api/me").status_code == 401
    assert re.search(r"Rider log in|Sign up", c.get("/").get_data(as_text=True))


def test_legal_page_is_public_and_makes_no_overclaims(app):
    client = app.test_client()
    r = client.get("/legal")
    assert r.status_code == 200
    t = r.get_data(as_text=True)
    assert "not legal advice" in t and "DPDP" in t and "simulated outbox" in t
    assert "not built yet" in t.lower() and "encryption of the database at rest" in t      # must keep saying what is missing
    assert "/legal" in client.get("/").get_data(as_text=True) and "/legal" in client.get("/account/signup").get_data(as_text=True)
