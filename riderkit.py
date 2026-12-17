"""Rider accounts, onboarding, the safety timer, the handlebar tracker link and fleet GPS feeds.

Big picture (read this first)
  * The COUNTDOWN LIVES ON THE SERVER. The phone (or the tracker's own impact sensor) only says "something happened";
    the server owns the 90 s clock. So the emergency still goes out if the phone's screen is broken, the phone is lost,
    or its battery dies. Cancelling needs the rider to hold the button for 3 s, on the phone OR on the handlebar tracker.
  * IGNITION CUT IS INTERLOCKED. The server only *asks* the tracker to cut. The tracker itself cuts only when its own GPS
    proves the bike is stopped (hwlogic.interlock_ok). A cut while moving can throw the rider, and a phone drop at speed is
    common, so there is deliberately no way to cut a moving bike. The relay is wired normally-closed (see hardware/README.md).
  * ESCALATION is simulated for the voice calls and SMS (nothing leaves this server); the control-room incident is real.

Everything here is a prototype: see README "Honest limitations".
"""
import datetime
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time

from flask import (abort, current_app, jsonify, redirect, render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import hwlogic

COUNTDOWN_S = 90                 # default time the rider has to cancel (config SAFETY_COUNTDOWN_S)
RIDING_KMH, RIDING_S = 15.0, 20.0   # bike moving this fast for this long after a phone drop = the rider is clearly riding
TRIGGERS = ("phone_drop", "unusual", "crash", "manual", "device_impact", "device_fall")
NO_AUTO_RESOLVE = ("crash", "device_impact", "device_fall", "manual")      # a detected crash is never auto-dismissed
CUT_TRIGGERS = ("phone_drop", "unusual", "crash", "device_impact", "device_fall")
INDIA = (6.0, 38.0, 68.0, 98.0)

# Dead-zone watch: "I am about to ride a stretch with no signal". If nothing (phone, tracker, fleet app) is heard from the
# rider for longer than the stretch should take (+ a buffer), nudge the contacts, then after a grace period open a
# control-room welfare-check incident with the last known position.
ZONE_DEFAULT_SPEED_KMH = 40.0
ZONE_DEFAULT_BUFFER_MIN = 20.0
ZONE_GRACE_S = 600
ZONE_MAX_LIMIT_S = 12 * 3600


def zone_limit_s(stretch_km, speed_kmh, buffer_min):
    """How long the rider may stay silent: the stretch at an assumed speed, plus a buffer. 40 km at 40 km/h + 20 min = 80 min."""
    return round(stretch_km / speed_kmh * 3600 + buffer_min * 60)

SCHEMA = """
CREATE TABLE IF NOT EXISTS riders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, pw_hash TEXT, created_at REAL, consent_at REAL,
  name TEXT, phone TEXT, dob TEXT, gender TEXT, city TEXT, address TEXT,
  c1_name TEXT, c1_phone TEXT, c1_rel TEXT, c2_name TEXT, c2_phone TEXT, c2_rel TEXT,
  done_basic INTEGER DEFAULT 0, done_personal INTEGER DEFAULT 0,
  lic_type TEXT, lic_number TEXT, lic_valid_until TEXT, lic_confirmed_at REAL,
  medical_state TEXT DEFAULT '', blood_group TEXT, allergies TEXT, conditions TEXT, medications TEXT, organ_donor TEXT, medical_consent_at REAL,
  ins_status TEXT DEFAULT '', ins_provider TEXT, ins_policy_no TEXT, ins_expiry TEXT, ins_plan TEXT, ins_updated_at REAL,
  phone_lat REAL, phone_lon REAL, phone_acc REAL, phone_at REAL);
CREATE TABLE IF NOT EXISTS vehicles(
  id INTEGER PRIMARY KEY AUTOINCREMENT, rider_id INTEGER, reg_no TEXT, kind TEXT, make_model TEXT, colour TEXT,
  tracker_id TEXT UNIQUE, tracker_key_hash TEXT, fleet_ref TEXT, cut_enabled INTEGER DEFAULT 0,
  lat REAL, lon REAL, speed_kmh REAL, heading REAL, pos_at REAL, pos_source TEXT, battery REAL, last_seen REAL,
  ignition TEXT DEFAULT 'ok', virtual INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS positions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, vehicle_id INTEGER, ts REAL, lat REAL, lon REAL, speed_kmh REAL, heading REAL, source TEXT);
CREATE INDEX IF NOT EXISTS positions_v ON positions(vehicle_id, ts);
CREATE TABLE IF NOT EXISTS safety_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, rider_id INTEGER, vehicle_id INTEGER, trigger TEXT, source TEXT,
  created_at REAL, deadline_at REAL, status TEXT, cancelled_by TEXT, resolved_at REAL, incident_id INTEGER,
  lat REAL, lon REAL, accuracy_m REAL, peak_g REAL, speed_kmh REAL, simulated INTEGER DEFAULT 0, detail TEXT);
CREATE TABLE IF NOT EXISTS safety_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts REAL, event TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS zone_watches(
  id INTEGER PRIMARY KEY AUTOINCREMENT, rider_id INTEGER, vehicle_id INTEGER, started_at REAL, limit_s REAL, grace_s REAL,
  stretch_km REAL, speed_kmh REAL, buffer_min REAL, status TEXT, last_seen REAL, last_source TEXT,
  last_lat REAL, last_lon REAL, last_speed REAL, last_heading REAL, start_lat REAL, start_lon REAL,
  overdue_at REAL, escalated_at REAL, incident_id INTEGER, ended_at REAL, end_reason TEXT, simulated INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS zone_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, watch_id INTEGER, ts REAL, event TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS device_commands(
  id INTEGER PRIMARY KEY AUTOINCREMENT, vehicle_id INTEGER, session_id INTEGER, cmd TEXT, created_at REAL,
  sent_at REAL, acked_at REAL, ack_ok INTEGER, ack_detail TEXT);
"""

# columns added after the first release: applied to databases created before them
MIGRATIONS = {"riders": [("lic_type", "TEXT"), ("lic_number", "TEXT"), ("lic_valid_until", "TEXT"), ("lic_confirmed_at", "REAL")],
              "vehicles": [("virtual", "INTEGER DEFAULT 0")]}


def migrate(db):
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols:
            if name not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")


# SAMPLE plans so the "see plans" step has something to show. Invented: not real products, prices or insurers.
SAMPLE_PLANS = [
    {"id": "sample-basic", "name": "Sample Basic", "cover": "Personal accident, Rs 2 lakh", "note": "Invented example"},
    {"id": "sample-plus", "name": "Sample Plus", "cover": "Personal accident Rs 5 lakh + hospital cash", "note": "Invented example"},
    {"id": "sample-ride", "name": "Sample Rider Complete", "cover": "Accident, hospital cash, helmet and gear cover", "note": "Invented example"},
]
GENDERS = ("female", "male", "other", "prefer_not")
KINDS = ("motorcycle", "scooter", "moped", "e-bike", "other")
BLOOD = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")


# ---------------------------------------------------------------- validation helpers
def clean_phone(x):
    s = re.sub(r"[\s\-()]", "", str(x or ""))
    s = re.sub(r"^(\+?91|0)(?=\d{10}$)", "", s)
    return s if re.fullmatch(r"[6-9]\d{9}", s) else None


def clean_email(x):
    s = str(x or "").strip().lower()
    return s if re.fullmatch(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}", s) and len(s) <= 120 else None


def clean_reg(x):
    s = re.sub(r"[\s\-]", "", str(x or "").upper())
    return s if (re.fullmatch(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{4}", s) or re.fullmatch(r"\d{2}BH\d{4}[A-Z]{1,2}", s)) else None


def parse_dob(x):
    try:
        return datetime.date.fromisoformat(str(x))
    except ValueError:
        return None


def age_years(d, today=None):
    t = today or datetime.date.today()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))


STATE_CODES = set("AN AP AR AS BR CH CG DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB PY RJ SK TN TR TS UA UK UP WB".split())


def check_licence(kind, number, valid_until, dob, today=None):
    """Returns (normalised_number, valid_until_date, error). FORMAT AND CONSISTENCY ONLY: nothing here asks the transport
    department whether the licence exists or belongs to this person, and a licence does not prove age (a learner's licence
    can be issued before 18 for some vehicles). Modern DL numbers: SS RR YYYY NNNNNNN (state, RTO, year, serial)."""
    today = today or datetime.date.today()
    s = re.sub(r"[\s\-/]", "", str(number or "").upper())
    exp = parse_dob(valid_until)
    if kind not in ("DL", "LL"):
        return None, None, "Choose Driving Licence (DL) or Learner's Licence (LL)."
    if kind == "DL":
        m = re.fullmatch(r"([A-Z]{2})(\d{2})(\d{4})(\d{7})", s)
        if not m:
            return None, None, "Enter the DL number like TN37 20190001234 (state, RTO, year, 7 digits). Older-format licences are not accepted in this prototype."
        if m.group(1) not in STATE_CODES:
            return None, None, "That state code is not valid."
        year = int(m.group(3))
        if year > today.year or year < 1950:
            return None, None, "The year in the DL number looks wrong."
        if dob and year < dob.year + 16:
            return None, None, "The year in that licence number is before you could have held a licence. Check the number and your date of birth."
    elif not re.fullmatch(r"[A-Z0-9]{8,20}", s):
        return None, None, "Enter the learner's licence number (8 to 20 letters and digits)."
    if not exp:
        return None, None, "Enter the date the licence is valid until."
    if exp < today:
        return None, None, "That licence has expired."
    if exp > today.replace(year=today.year + 60):
        return None, None, "Check the expiry date."
    return s, exp, None


def txt(x, n=120):
    s = re.sub(r"[\x00-\x1f]", " ", str(x)).strip()[:n] if x not in (None, "") else ""
    return s or None


def public_rider(r, v=None):
    """What the rider sees about themselves. Never includes the password hash."""
    if not r:
        return None
    d = {k: r[k] for k in r.keys() if k not in ("pw_hash", "lic_number")}
    d["lic_number_masked"] = ("*" * max(0, len(r["lic_number"]) - 4) + r["lic_number"][-4:]) if r["lic_number"] else None
    d["onboarding_complete"] = onboarding_complete(r, v)
    d["vehicle"] = vehicle_public(v) if v else None
    return d


def vehicle_public(v):
    d = {k: v[k] for k in v.keys() if k not in ("tracker_key_hash",)}
    d["tracker_registered"] = bool(v["tracker_id"])
    return d


def medical_done(r):
    return r["medical_state"] == "saved" and bool(r["medical_consent_at"])


def onboarding_complete(r, v):
    return bool(r["done_basic"] and r["lic_confirmed_at"] and r["done_personal"] and v is not None and medical_done(r) and r["ins_status"])


def next_step(r, v):
    if not r["done_basic"]:
        return "basic"
    if not r["lic_confirmed_at"]:
        return "licence"
    if v is None:
        return "vehicle"
    if not r["done_personal"]:
        return "personal"
    if not medical_done(r):
        return "medical"
    if not r["ins_status"]:
        return "insurance"
    return "done"


def register(app, ctx):
    """Add everything to the Flask app. `ctx` holds the helpers that live inside create_app()."""
    get_db, num, rate_limited = ctx["get_db"], ctx["num"], ctx["rate_limited"]
    create_incident, notify, dispatcher_required = ctx["create_incident"], ctx["notify"], ctx["dispatcher_required"]
    base_url = ctx["base_url"]
    cfg = app.config
    cfg.setdefault("SAFETY_COUNTDOWN_S", COUNTDOWN_S)
    cfg.setdefault("FLEET_KEY", "fleet-demo-key")
    cfg.setdefault("SAFETY_SWEEPER", True)
    cfg.setdefault("PERMANENT_SESSION_LIFETIME", 60 * 60 * 24 * 30)

    # ------------------------------------------------------------ db helpers
    def init(db):
        db.executescript(SCHEMA)
        migrate(db)

    def rider_row(db, rid=None):
        rid = rid if rid is not None else session.get("rider")
        return db.execute("SELECT * FROM riders WHERE id=?", (rid,)).fetchone() if rid else None

    def vehicle_row(db, rider_id):
        return db.execute("SELECT * FROM vehicles WHERE rider_id=? ORDER BY id LIMIT 1", (rider_id,)).fetchone()

    def log(db, sid, event, detail=None):
        db.execute("INSERT INTO safety_log(session_id,ts,event,detail) VALUES (?,?,?,?)", (sid, time.time(), event, detail))

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    def csrf_ok():
        return secrets.compare_digest(request.form.get("_csrf", ""), session.get("csrf", "x"))

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["rider_logged_in"] = lambda: bool(session.get("rider"))

    def rider_required(fn):
        from functools import wraps

        @wraps(fn)
        def wrapper(*a, **kw):
            if not session.get("rider") or not rider_row(get_db()):
                session.pop("rider", None)
                if request.path.startswith("/api/"):
                    return jsonify(error="login required"), 401
                return redirect(url_for("account_login", next=request.path))
            return fn(*a, **kw)
        return wrapper

    def body():
        if not request.is_json:                                  # JSON only: a cross-site form post cannot send this
            abort(415)
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            abort(400)
        return d

    def err(msg, code=400):
        return jsonify(error=msg), code

    # ------------------------------------------------------------ pages: signup / login / onboarding
    @app.route("/account/signup", methods=["GET", "POST"])
    def account_signup():
        error = None
        if request.method == "POST":
            if not csrf_ok():
                error = "Session expired, please try again."
            elif rate_limited():
                error = "Too many attempts. Wait a minute."
            else:
                email, pw = clean_email(request.form.get("email")), request.form.get("password", "")
                if not email:
                    error = "Enter a valid email address."
                elif len(pw) < 8 or len(pw) > 128:
                    error = "Password must be 8 to 128 characters."
                elif not request.form.get("consent"):
                    error = "Please tick the consent box to continue."
                else:
                    db = get_db()
                    try:
                        cur = db.execute("INSERT INTO riders(email,pw_hash,created_at,consent_at) VALUES (?,?,?,?)",
                                         (email, generate_password_hash(pw), time.time(), time.time()))
                        db.commit()
                        session.clear()
                        session["rider"] = cur.lastrowid
                        session.permanent = True
                        return redirect(url_for("onboarding"))
                    except sqlite3.IntegrityError:
                        error = "That email already has an account. Log in instead."
        return render_template("account_signup.html", error=error)

    @app.route("/account/login", methods=["GET", "POST"])
    def account_login():
        error, nxt = None, request.args.get("next", "/rider")
        if request.method == "POST":
            if not csrf_ok():
                error = "Session expired, please try again."
            elif rate_limited():
                error = "Too many attempts. Wait a minute."
            else:
                db = get_db()
                r = db.execute("SELECT * FROM riders WHERE email=?", (clean_email(request.form.get("email")) or "",)).fetchone()
                # check_password_hash on a dummy hash when the account is missing, so timing does not reveal which emails exist
                ok = check_password_hash(r["pw_hash"] if r else generate_password_hash("x"), request.form.get("password", ""))
                if r and ok:
                    session.clear()
                    session["rider"] = r["id"]
                    session.permanent = True
                    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/rider")
                error = "Wrong email or password."
        return render_template("account_login.html", error=error, next=nxt)

    @app.post("/account/logout")
    def account_logout():
        session.pop("rider", None)
        return redirect(url_for("home"))

    @app.get("/onboarding")
    @rider_required
    def onboarding():
        return render_template("onboarding.html")

    # ------------------------------------------------------------ rider profile API
    @app.get("/api/me")
    @rider_required
    def api_me():
        db = get_db()
        r = rider_row(db)
        v = vehicle_row(db, r["id"])
        d = public_rider(r, v)
        d["next_step"] = next_step(r, v)
        return jsonify(d)

    @app.get("/api/insurance/plans")
    def api_plans():
        return jsonify(plans=SAMPLE_PLANS, disclaimer="SAMPLE plans for the demo. Not real products. No payment is taken in this app.")

    @app.put("/api/me/basic")
    @rider_required
    def api_basic():
        d, db = body(), get_db()
        name, phone = txt(d.get("name"), 60), clean_phone(d.get("phone"))
        dob, gender = parse_dob(d.get("dob")), d.get("gender")
        if not name or len(name) < 2:
            return err("Enter your name.")
        if not phone:
            return err("Enter a valid 10-digit Indian mobile number.")
        if not dob or dob > datetime.date.today():
            return err("Enter your date of birth.")
        if age_years(dob) < 18:
            return err("Riders under 18 need a parent or guardian to manage their account, which this app does not support yet.")
        if age_years(dob) > 100:
            return err("Check the date of birth.")
        if gender not in GENDERS:
            return err("Choose an option for gender.")
        db.execute("UPDATE riders SET name=?, phone=?, dob=?, gender=?, city=?, done_basic=1 WHERE id=?",
                   (name, phone, dob.isoformat(), gender, txt(d.get("city"), 60), session["rider"]))
        db.commit()
        return api_me()

    @app.put("/api/me/licence")
    @rider_required
    def api_licence():
        d, db = body(), get_db()
        r = rider_row(db)
        dob = parse_dob(r["dob"]) if r["dob"] else None
        if not r["done_basic"] or not dob:
            return err("Fill in your basic details first.")
        if age_years(dob) < 18:
            return err("Riders must be 18 or older.")
        if not d.get("confirm_18"):
            return err("Tick the box to confirm you are 18 or older and hold this licence.")
        num_, exp, e = check_licence(d.get("type"), d.get("number"), d.get("valid_until"), dob)
        if e:
            return err(e)
        if db.execute("SELECT 1 FROM riders WHERE lic_number=? AND id<>?", (num_, r["id"])).fetchone():
            return err("That licence number is already registered to another account.")
        db.execute("UPDATE riders SET lic_type=?, lic_number=?, lic_valid_until=?, lic_confirmed_at=? WHERE id=?",
                   (d["type"], num_, exp.isoformat(), time.time(), r["id"]))
        db.commit()
        return api_me()

    @app.put("/api/me/vehicle")
    @rider_required
    def api_vehicle():
        d, db = body(), get_db()
        reg = clean_reg(d.get("reg_no"))
        if not reg:
            return err("Enter the registration number like TN37AB1234 (or 22BH1234AA).")
        kind = d.get("kind") if d.get("kind") in KINDS else None
        if not kind:
            return err("Choose the vehicle type.")
        v = vehicle_row(db, session["rider"])
        try:
            if v:
                db.execute("UPDATE vehicles SET reg_no=?, kind=?, make_model=?, colour=?, fleet_ref=? WHERE id=?",
                           (reg, kind, txt(d.get("make_model"), 60), txt(d.get("colour"), 30), txt(d.get("fleet_ref"), 60), v["id"]))
            else:
                db.execute("INSERT INTO vehicles(rider_id,reg_no,kind,make_model,colour,fleet_ref) VALUES (?,?,?,?,?,?)",
                           (session["rider"], reg, kind, txt(d.get("make_model"), 60), txt(d.get("colour"), 30), txt(d.get("fleet_ref"), 60)))
            db.commit()
        except sqlite3.IntegrityError:
            return err("That fleet reference is already linked to another vehicle.", 409)
        return api_me()

    @app.put("/api/me/personal")
    @rider_required
    def api_personal():
        d, db = body(), get_db()
        c1p, c2p = clean_phone(d.get("c1_phone")), clean_phone(d.get("c2_phone"))
        r = rider_row(db)
        if not txt(d.get("c1_name"), 60) or not c1p:
            return err("Add at least one emergency contact with a valid mobile number.")
        if c1p == r["phone"]:
            return err("The emergency contact must be someone other than you.")
        if d.get("c2_phone") and not c2p:
            return err("The second contact's number is not valid (leave it empty to skip).")
        db.execute("UPDATE riders SET address=?, c1_name=?, c1_phone=?, c1_rel=?, c2_name=?, c2_phone=?, c2_rel=?, done_personal=1 WHERE id=?",
                   (txt(d.get("address"), 200), txt(d.get("c1_name"), 60), c1p, txt(d.get("c1_rel"), 30),
                    txt(d.get("c2_name"), 60) if c2p else None, c2p, txt(d.get("c2_rel"), 30) if c2p else None, session["rider"]))
        db.commit()
        return api_me()

    @app.put("/api/me/medical")
    @rider_required
    def api_medical():
        d, db = body(), get_db()
        if d.get("skip"):
            return err("Medical details are required: the ambulance crew needs them. Write None where something does not apply.")
        blood = d.get("blood_group")
        if blood not in BLOOD and blood != "unknown":
            return err("Choose your blood group (or 'I don't know').")
        blood = None if blood == "unknown" else blood
        allergies, conditions = txt(d.get("allergies"), 150), txt(d.get("conditions"), 150)
        if not allergies:
            return err("Enter your allergies, or write None.")
        if not conditions:
            return err("Enter any medical conditions, or write None.")
        if not d.get("consent"):
            return err("Tick the box to allow ambulance crew and the hospital to see this in an emergency. It is required to use the safety timer.")
        db.execute("UPDATE riders SET medical_state='saved', blood_group=?, allergies=?, conditions=?, medications=?, organ_donor=?, medical_consent_at=? WHERE id=?",
                   (blood, allergies, conditions, txt(d.get("medications"), 150),
                    d.get("organ_donor") if d.get("organ_donor") in ("yes", "no") else None, time.time(), session["rider"]))
        db.commit()
        return api_me()

    @app.put("/api/me/insurance")
    @rider_required
    def api_insurance():
        d, db = body(), get_db()
        st = d.get("status")
        if st not in ("have", "skipped", "interested"):
            return err("Choose: I have insurance, Skip, or See plans.")
        provider = policy = expiry = plan = None
        if st == "have":
            provider, policy = txt(d.get("provider"), 60), txt(d.get("policy_no"), 40)
            if not provider:
                return err("Enter the insurer's name.")
            if d.get("expiry"):
                e = parse_dob(d.get("expiry"))
                if not e:
                    return err("Expiry must be a date.")
                expiry = e.isoformat()
        if st == "interested":
            plan = d.get("plan")
            if plan not in [p["id"] for p in SAMPLE_PLANS]:
                return err("Choose one of the sample plans.")
        db.execute("UPDATE riders SET ins_status=?, ins_provider=?, ins_policy_no=?, ins_expiry=?, ins_plan=?, ins_updated_at=? WHERE id=?",
                   (st, provider, policy, expiry, plan, time.time(), session["rider"]))
        db.commit()
        return api_me()

    @app.get("/api/me/export")
    @rider_required
    def api_export_me():
        db = get_db()
        r = rider_row(db)
        v = vehicle_row(db, r["id"])
        sess = [dict(s) for s in db.execute("SELECT id, trigger, source, created_at, status, cancelled_by, incident_id FROM safety_sessions WHERE rider_id=?", (r["id"],))]
        zones = [dict(z) for z in db.execute("SELECT id, started_at, stretch_km, limit_s, status, end_reason, ended_at FROM zone_watches WHERE rider_id=? ORDER BY id", (r["id"],))]
        resp = jsonify(profile=public_rider(r, v), safety_sessions=sess, dead_zone_watches=zones)
        resp.headers["Content-Disposition"] = "attachment; filename=my_raksharide_data.json"
        return resp

    @app.post("/api/me/delete")
    @rider_required
    def api_delete_me():
        d, db = body(), get_db()
        r = rider_row(db)
        if not check_password_hash(r["pw_hash"], str(d.get("password", ""))):
            return err("Wrong password.", 403)
        v = vehicle_row(db, r["id"])
        if v:
            db.execute("DELETE FROM positions WHERE vehicle_id=?", (v["id"],))
            db.execute("DELETE FROM device_commands WHERE vehicle_id=?", (v["id"],))
            db.execute("DELETE FROM vehicles WHERE id=?", (v["id"],))
        for s in db.execute("SELECT id FROM safety_sessions WHERE rider_id=?", (r["id"],)).fetchall():
            db.execute("DELETE FROM safety_log WHERE session_id=?", (s["id"],))
        db.execute("DELETE FROM safety_sessions WHERE rider_id=?", (r["id"],))
        db.execute("DELETE FROM zone_log WHERE watch_id IN (SELECT id FROM zone_watches WHERE rider_id=?)", (r["id"],))
        db.execute("DELETE FROM zone_watches WHERE rider_id=?", (r["id"],))
        db.execute("DELETE FROM riders WHERE id=?", (r["id"],))
        db.commit()
        session.clear()
        return jsonify(ok=True, note="Account, vehicle and tracker data deleted. Emergency incident records already sent to the control room are kept for the control room's records.")

    # ------------------------------------------------------------ tracker registration + settings
    @app.post("/api/me/vehicle/tracker")
    @rider_required
    def api_register_tracker():
        """Create (or rotate) the tracker credentials. The key is shown ONCE; only its hash is stored."""
        db = get_db()
        v = vehicle_row(db, session["rider"])
        if not v:
            return err("Add your vehicle first.")
        first = not v["tracker_id"]
        tid = v["tracker_id"] or "GH-" + secrets.token_hex(3).upper()
        key = secrets.token_hex(16)
        db.execute("UPDATE vehicles SET tracker_id=?, tracker_key_hash=?, virtual=0, cut_enabled=CASE WHEN ? THEN 1 ELSE cut_enabled END WHERE id=?",
                   (tid, hashlib.sha256(key.encode()).hexdigest(), 1 if first else 0, v["id"]))
        db.commit()
        return jsonify(tracker_id=tid, tracker_key=key, note="Put these in the tracker's config. The key is not shown again.")

    @app.put("/api/me/vehicle/settings")
    @rider_required
    def api_vehicle_settings():
        d, db = body(), get_db()
        v = vehicle_row(db, session["rider"])
        if not v:
            return err("Add your vehicle first.")
        want = bool(d.get("cut_enabled"))
        if want and not v["tracker_id"]:
            return err("Register a tracker first: the engine cut-off needs the relay hardware.")
        db.execute("UPDATE vehicles SET cut_enabled=? WHERE id=?", (1 if want else 0, v["id"]))
        db.commit()
        return api_me()

    @app.get("/api/me/vehicle/status")
    @rider_required
    def api_vehicle_status():
        db = get_db()
        sweep(db)
        r = rider_row(db)
        v = vehicle_row(db, r["id"])
        now = time.time()
        if not v:
            return jsonify(vehicle=None)
        bike = None
        if v["lat"] is not None:
            bike = {"lat": v["lat"], "lon": v["lon"], "speed_kmh": v["speed_kmh"], "age_s": round(now - v["pos_at"]) if v["pos_at"] else None, "source": v["pos_source"]}
        phone_to_bike = None
        if bike and r["phone_lat"] is not None:
            phone_to_bike = round(hwlogic.distance_m(r["phone_lat"], r["phone_lon"], v["lat"], v["lon"]))
        return jsonify(vehicle={"reg_no": v["reg_no"], "tracker_id": v["tracker_id"], "cut_enabled": bool(v["cut_enabled"]),
                                "ignition": v["ignition"], "tracker_online": bool(v["last_seen"] and now - v["last_seen"] < 30),
                                "battery": v["battery"], "bike": bike, "phone_to_bike_m": phone_to_bike, "virtual": bool(v["virtual"])})

    # ---- virtual bike: a software stand-in for the tracker so the engine cut-off can be seen working with no hardware.
    # It applies the SAME rule as the real tracker (gh interlock: proven stopped by recent speed readings) to the speed the
    # rider chooses on the page. It proves the software chain; it does not prove any relay on any real bike.
    @app.post("/api/me/vehicle/virtual")
    @rider_required
    def api_virtual_bike():
        db = get_db()
        v = vehicle_row(db, session["rider"])
        if not v:
            return err("Add your vehicle first.")
        if v["tracker_id"] and not v["virtual"]:
            return err("A real tracker is registered for this vehicle. The virtual bike is only for trying the app without hardware.", 409)
        tid = v["tracker_id"] or "GH-V" + secrets.token_hex(3).upper()
        db.execute("UPDATE vehicles SET tracker_id=?, tracker_key_hash=?, virtual=1, cut_enabled=1 WHERE id=?",
                   (tid, hashlib.sha256(secrets.token_bytes(16)).hexdigest(), v["id"]))   # nobody holds a key for it
        db.commit()
        return jsonify(ok=True, tracker_id=tid, note="Virtual bike on. Pick Moving or Stopped on the rider page; the engine cut-off is on.")

    def virtual_commands(db, v, now):
        samples = [(now - p["ts"], p["speed_kmh"] if p["speed_kmh"] is not None else 999.0, p["speed_kmh"] is not None)
                   for p in db.execute("SELECT ts, speed_kmh FROM positions WHERE vehicle_id=? AND source='virtual' AND ts>=? ORDER BY ts", (v["id"], now - 6))]
        for c in db.execute("SELECT * FROM device_commands WHERE vehicle_id=? AND acked_at IS NULL ORDER BY id", (v["id"],)).fetchall():
            if c["sent_at"] is None:
                db.execute("UPDATE device_commands SET sent_at=? WHERE id=?", (now, c["id"]))
            if c["cmd"] == "ignition_cut":
                if hwlogic.interlock_ok(samples):
                    apply_ack(db, v, c, True, "virtual bike stopped, relay open")
                else:
                    apply_ack(db, v, c, False, "refused: bike not proven stopped")
            elif c["cmd"] == "ignition_restore":
                apply_ack(db, v, c, True, "virtual relay closed")

    @app.post("/api/me/vehicle/virtual/tick")
    @rider_required
    def api_virtual_tick():
        d, db = body(), get_db()
        v = vehicle_row(db, session["rider"])
        if not v or not v["virtual"]:
            return err("Turn on the virtual bike first.", 400)
        kmh = num(d.get("kmh"))
        if kmh is None or not (0 <= kmh <= 200):
            return err("kmh must be between 0 and 200.")
        r = rider_row(db)
        lat, lon = v["lat"], v["lon"]
        if lat is None:
            lat, lon = (r["phone_lat"], r["phone_lon"]) if r["phone_lat"] is not None else (11.3240, 76.8842)
        now = time.time()
        record_position(db, v, lat, lon, kmh, None, None, "virtual")
        db.execute("UPDATE vehicles SET last_seen=?, speed_kmh=? WHERE id=?", (now, kmh, v["id"]))
        virtual_commands(db, db.execute("SELECT * FROM vehicles WHERE id=?", (v["id"],)).fetchone(), now)
        sweep(db, now)
        db.commit()
        return jsonify(ok=True, ignition=db.execute("SELECT ignition FROM vehicles WHERE id=?", (v["id"],)).fetchone()["ignition"])

    @app.post("/api/me/vehicle/ignition/restore")
    @rider_required
    def api_restore_ignition():
        db = get_db()
        v = vehicle_row(db, session["rider"])
        if not v or v["ignition"] == "ok":
            return jsonify(ok=True, ignition=v["ignition"] if v else None)
        queue_command(db, v["id"], None, "ignition_restore")
        db.execute("UPDATE vehicles SET ignition='restore_requested' WHERE id=?", (v["id"],))
        db.commit()
        return jsonify(ok=True, ignition="restore_requested")

    @app.post("/api/phone/position")
    @rider_required
    def api_phone_position():
        """The phone reports where it is while a trip is on, so the handlebar tracker can point you to it after a drop."""
        d, db = body(), get_db()
        lat, lon = num(d.get("lat")), num(d.get("lon"))
        if lat is None or lon is None or not (INDIA[0] <= lat <= INDIA[1] and INDIA[2] <= lon <= INDIA[3]):
            return err("bad position")
        db.execute("UPDATE riders SET phone_lat=?, phone_lon=?, phone_acc=?, phone_at=? WHERE id=?",
                   (lat, lon, num(d.get("acc")), time.time(), session["rider"]))
        touch_zone(db, session["rider"], lat, lon, None, None, "phone")
        db.commit()
        return jsonify(ok=True)

    # ------------------------------------------------------------ positions (tracker direct, or a fleet / locator app)
    def record_position(db, v, lat, lon, speed, heading, ts, source):
        now = time.time()
        ts = min(ts or now, now + 5)
        if lat is None or lon is None or not (INDIA[0] <= lat <= INDIA[1] and INDIA[2] <= lon <= INDIA[3]):
            return False
        if v["pos_at"] and ts < v["pos_at"] - 1:                         # out-of-order / replayed: keep the newer one
            return False
        db.execute("INSERT INTO positions(vehicle_id,ts,lat,lon,speed_kmh,heading,source) VALUES (?,?,?,?,?,?,?)",
                   (v["id"], ts, lat, lon, speed, heading, source))
        db.execute("DELETE FROM positions WHERE vehicle_id=? AND id <= (SELECT MAX(id) FROM positions WHERE vehicle_id=?) - 200", (v["id"], v["id"]))
        db.execute("UPDATE vehicles SET lat=?, lon=?, speed_kmh=?, heading=?, pos_at=?, pos_source=? WHERE id=?",
                   (lat, lon, speed, heading, ts, source, v["id"]))
        touch_zone(db, v["rider_id"], lat, lon, speed, heading, "tracker" if source == "device" else source, ts)
        return True

    def fleet_auth():
        key = cfg["FLEET_KEY"]
        return bool(key) and secrets.compare_digest(request.headers.get("X-Fleet-Key", ""), key)

    def find_vehicle(db, item):
        for col, k in (("tracker_id", "tracker_id"), ("reg_no", "reg_no"), ("fleet_ref", "fleet_ref")):
            val = item.get(k)
            if val:
                val = clean_reg(val) if col == "reg_no" else str(val)
                v = db.execute(f"SELECT * FROM vehicles WHERE {col}=?", (val,)).fetchone() if val else None
                if v:
                    return v
        return None

    @app.post("/api/fleet/position")
    def api_fleet_position():
        """Fleet system / locator app webhook. Header X-Fleet-Key. One object or {"positions": [...]} (max 100).
        Each: {reg_no | tracker_id | fleet_ref, lat, lon, speed_kmh?, heading?, ts?}"""
        if rate_limited():
            return err("too many requests", 429)
        if not fleet_auth():
            return err("bad or missing fleet key", 401)
        d = body()
        items = d.get("positions") if isinstance(d.get("positions"), list) else [d]
        if len(items) > 100:                                             # refuse rather than silently drop the tail
            return err("at most 100 positions per request")
        db, saved, unknown = get_db(), 0, 0
        for it in items:
            if not isinstance(it, dict):
                continue
            v = find_vehicle(db, it)
            if not v:
                unknown += 1
                continue
            if record_position(db, v, num(it.get("lat")), num(it.get("lon")), num(it.get("speed_kmh")), num(it.get("heading")), num(it.get("ts")), "fleet"):
                saved += 1
        db.commit()
        return jsonify(saved=saved, unknown_vehicle=unknown)

    @app.route("/api/fleet/osmand/<key>", methods=["GET", "POST"])
    def api_fleet_osmand(key):
        """Traccar Client / OsmAnd-protocol locator apps: GET .../api/fleet/osmand/<key>?id=..&lat=..&lon=..&speed=..&bearing=..&timestamp=..
        `speed` is in KNOTS in this protocol. The key is in the path because these apps just append query parameters.
        NOT tested against a real Traccar Client (only against requests in that format)."""
        if rate_limited():
            return err("too many requests", 429)
        if not cfg["FLEET_KEY"] or not secrets.compare_digest(key, cfg["FLEET_KEY"]):
            return err("bad key", 401)
        q = request.values
        db = get_db()
        v = find_vehicle(db, {"tracker_id": q.get("id"), "fleet_ref": q.get("id"), "reg_no": q.get("id")})
        if not v:
            return err("unknown device id", 404)
        knots = num(q.get("speed"))
        ok = record_position(db, v, num(q.get("lat")), num(q.get("lon")), None if knots is None else round(knots * 1.852, 1),
                             num(q.get("bearing")), num(q.get("timestamp")), "fleet")
        db.commit()
        return jsonify(saved=bool(ok))

    # ------------------------------------------------------------ safety sessions
    def queue_command(db, vehicle_id, sid, cmd):
        db.execute("INSERT INTO device_commands(vehicle_id,session_id,cmd,created_at) VALUES (?,?,?,?)", (vehicle_id, sid, cmd, time.time()))

    def session_json(s, now=None):
        now = now or time.time()
        return {"id": s["id"], "status": s["status"], "trigger": s["trigger"], "created_at": s["created_at"], "deadline_at": s["deadline_at"],
                "seconds_left": max(0, round(s["deadline_at"] - now, 1)) if s["status"] == "counting" else 0,
                "total_s": round(s["deadline_at"] - s["created_at"]), "server_now": now, "incident_id": s["incident_id"],
                "cancelled_by": s["cancelled_by"], "simulated": bool(s["simulated"])}

    def active_session(db, rider_id):
        return db.execute("SELECT * FROM safety_sessions WHERE rider_id=? AND status='counting' ORDER BY id DESC LIMIT 1", (rider_id,)).fetchone()

    def start_session(db, r, v, trigger, source, lat, lon, acc, peak, speed, simulated, countdown_s=None):
        existing = active_session(db, r["id"])
        if existing:
            return existing, False
        now = time.time()
        total = cfg["SAFETY_COUNTDOWN_S"]
        if simulated and countdown_s:                                    # demos may run a shorter clock; real alerts never can
            total = max(5, min(total, float(countdown_s)))
        cur = db.execute("INSERT INTO safety_sessions(rider_id,vehicle_id,trigger,source,created_at,deadline_at,status,lat,lon,accuracy_m,peak_g,speed_kmh,simulated) "
                         "VALUES (?,?,?,?,?,?,'counting',?,?,?,?,?,?)",
                         (r["id"], v["id"] if v else None, trigger, source, now, now + total, lat, lon, acc, peak, speed, 1 if simulated else 0))
        sid = cur.lastrowid
        log(db, sid, "started", f"{trigger} from {source}, {round(total)} s to respond")
        if v and v["cut_enabled"] and v["tracker_id"] and trigger in CUT_TRIGGERS and v["ignition"] == "ok":
            queue_command(db, v["id"], sid, "ignition_cut")
            db.execute("UPDATE vehicles SET ignition='cut_requested' WHERE id=?", (v["id"],))
            log(db, sid, "cut_requested", "tracker will cut ONLY once its GPS shows the bike has stopped")
        elif v and v["tracker_id"] and not v["cut_enabled"]:
            log(db, sid, "cut_skipped", "engine cut-off is switched off for this vehicle")
        db.commit()
        return db.execute("SELECT * FROM safety_sessions WHERE id=?", (sid,)).fetchone(), True

    def restore_if_needed(db, sid, vehicle_id):
        v = db.execute("SELECT * FROM vehicles WHERE id=?", (vehicle_id,)).fetchone() if vehicle_id else None
        if not v or v["ignition"] == "ok":
            return
        db.execute("DELETE FROM device_commands WHERE vehicle_id=? AND cmd='ignition_cut' AND acked_at IS NULL", (vehicle_id,))
        queue_command(db, vehicle_id, sid, "ignition_restore")
        db.execute("UPDATE vehicles SET ignition='restore_requested' WHERE id=?", (vehicle_id,))
        log(db, sid, "restore_requested", "ignition will be restored")

    def cancel_session(db, sid, by):
        cur = db.execute("UPDATE safety_sessions SET status='cancelled', cancelled_by=?, resolved_at=? WHERE id=? AND status='counting'", (by, time.time(), sid))
        if not cur.rowcount:
            return False
        s = db.execute("SELECT * FROM safety_sessions WHERE id=?", (sid,)).fetchone()
        log(db, sid, "cancelled", f"rider held the button for 3 s on the {by}")
        restore_if_needed(db, sid, s["vehicle_id"])
        db.commit()
        return True

    def riding_since(db, vehicle_id, since):
        """Did the bike keep moving at riding speed for RIDING_S after `since`? (positions are samples, so check the run's span)"""
        run_start = last = None
        for p in db.execute("SELECT ts, speed_kmh FROM positions WHERE vehicle_id=? AND ts>=? ORDER BY ts", (vehicle_id, since)):
            if p["speed_kmh"] is not None and p["speed_kmh"] >= RIDING_KMH:
                run_start = run_start if run_start is not None else p["ts"]
                last = p["ts"]
                if last - run_start >= RIDING_S:
                    return True
            else:
                run_start = last = None
        return False

    def medical_note(r, reason):
        bits = [reason]
        if r["allergies"]:
            bits.append("Allergies: " + r["allergies"])
        if r["conditions"]:
            bits.append("Conditions: " + r["conditions"])
        if r["medications"]:
            bits.append("Meds: " + r["medications"])
        return "; ".join(bits)[:200]

    def escalate(db, s):
        """Countdown ran out without a 3 s hold: open a control-room incident and 'call' the ambulance line and contacts."""
        r = rider_row(db, s["rider_id"])
        if not r:
            return
        v = db.execute("SELECT * FROM vehicles WHERE id=?", (s["vehicle_id"],)).fetchone() if s["vehicle_id"] else None
        lat, lon, acc = s["lat"], s["lon"], s["accuracy_m"]
        if lat is None and r["phone_lat"] is not None:
            lat, lon, acc = r["phone_lat"], r["phone_lon"], r["phone_acc"]
        if lat is None and v and v["lat"] is not None:
            lat, lon = v["lat"], v["lon"]
        reason = f"No response for {round(s['deadline_at'] - s['created_at'])} s after '{s['trigger']}'"
        d = {"client_id": "sf-" + secrets.token_hex(8), "lat": lat, "lon": lon, "accuracy_m": acc, "speed_kmh": s["speed_kmh"], "peak_g": s["peak_g"],
             "severity": "major", "confidence": "high", "name": r["name"], "phone": r["phone"], "blood_group": r["blood_group"],
             "contact": r["c1_phone"], "note": medical_note(r, reason), "simulated": bool(s["simulated"])}
        row, _ = create_incident(db, d, "safety")
        link = f"{base_url()}/track/{row['client_id']}"
        where = f"{lat:.5f},{lon:.5f}" if lat is not None else "location unknown"
        script = (f"AUTOMATED CALL: possible road crash. Rider {r['name'] or 'unknown'}, blood group {r['blood_group'] or 'unknown'}, "
                  f"did not respond for {round(s['deadline_at'] - s['created_at'])} seconds. Location {where}. Bike registration {v['reg_no'] if v else 'unknown'}.")
        notify(db, row["id"], "108", "[AUTOMATED VOICE CALL, SIMULATED] " + script)
        if r["c2_phone"]:
            notify(db, row["id"], r["c2_phone"], f"{app.config['APP_NAME']}: possible crash involving {r['name'] or 'your contact'} at {where}. "
                                                  f"Control room alerted, no response from them. Live status: {link}")
        for who in (r["c1_phone"], r["c2_phone"]):
            if who:
                notify(db, row["id"], who, f"[AUTOMATED VOICE CALL, SIMULATED] Possible road crash involving {r['name'] or 'your contact'}. "
                                           f"They did not respond to the app. The ambulance control room has been called. Location {where}.")
        checkin = ctx.get("checkin")
        if checkin:
            for nm, who in ((r["c1_name"], r["c1_phone"]), (r["c2_name"], r["c2_phone"])):
                if who:
                    tok = checkin(db, row["id"], nm, who)
                    notify(db, row["id"], who, f"{app.config['APP_NAME']}: please tell the control room if you can reach {r['name'] or 'them'}. One tap: {base_url()}/ok/{tok}")
        db.execute("UPDATE safety_sessions SET incident_id=? WHERE id=?", (row["id"], s["id"]))
        log(db, s["id"], "escalated", f"incident #{row['id']} opened; ambulance line and {sum(1 for x in (r['c1_phone'], r['c2_phone']) if x)} contact(s) called (simulated)")

    # ------------------------------------------------------------ dead-zone watch
    def zlog(db, wid, event, detail=None):
        db.execute("INSERT INTO zone_log(watch_id,ts,event,detail) VALUES (?,?,?,?)", (wid, time.time(), event, detail))

    def zone_row(db, rider_id, live_only=True):
        q = "SELECT * FROM zone_watches WHERE rider_id=? " + ("AND status IN ('active','overdue','escalated') " if live_only else "") + "ORDER BY id DESC LIMIT 1"
        return db.execute(q, (rider_id,)).fetchone()

    def touch_zone(db, rider_id, lat=None, lon=None, speed=None, heading=None, source="phone", ts=None):
        """Any sign of life from the rider (phone online, tracker sync, fleet position) refreshes a running watch."""
        z = zone_row(db, rider_id) if rider_id else None
        if not z:
            return
        now = time.time()
        ts = min(ts or now, now)
        if ts < z["started_at"] or ts <= (z["last_seen"] or 0):
            return
        sets, args = "last_seen=?, last_source=?", [ts, source]
        if lat is not None and lon is not None:
            sets += ", last_lat=?, last_lon=?, last_speed=?, last_heading=?"
            args += [lat, lon, speed, heading]
        db.execute(f"UPDATE zone_watches SET {sets} WHERE id=?", args + [z["id"]])
        if z["status"] == "overdue":
            if db.execute("UPDATE zone_watches SET status='active', overdue_at=NULL WHERE id=? AND status='overdue'", (z["id"],)).rowcount:
                zlog(db, z["id"], "regained", f"signal back via {source} before the alert went out")
        elif z["status"] == "escalated":
            if db.execute("UPDATE zone_watches SET status='ended', end_reason='regained_after_alert', ended_at=? WHERE id=? AND status='escalated'", (now, z["id"])).rowcount:
                zlog(db, z["id"], "regained_after_alert", f"rider is back online via {source}")
                r = rider_row(db, rider_id)
                when = time.strftime("%H:%M", time.localtime(ts))
                if z["incident_id"]:
                    db.execute("UPDATE incidents SET note=substr(COALESCE(note,'') || ' | UPDATE ' || ?, 1, 400) WHERE id=?",
                               (f"{when}: rider is back online ({source}). Confirm by phone before closing.", z["incident_id"]))
                for who in (r["c1_phone"], r["c2_phone"]) if r else ():
                    if who:
                        notify(db, z["incident_id"], who, f"{app.config['APP_NAME']}: {r['name'] or 'your contact'} is back online as of {when}. Please call to check they are OK.")

    def zone_where(z):
        return f"{z['last_lat']:.5f},{z['last_lon']:.5f}" if z["last_lat"] is not None else "unknown (no position was heard after the watch started)"

    def zone_escalate(db, z):
        r = rider_row(db, z["rider_id"])
        if not r:
            return
        v = db.execute("SELECT * FROM vehicles WHERE id=?", (z["vehicle_id"],)).fetchone() if z["vehicle_id"] else None
        lat, lon = z["last_lat"], z["last_lon"]
        if lat is None:
            lat, lon = z["start_lat"], z["start_lon"]
        silent_min = round((time.time() - z["last_seen"]) / 60)
        seen = time.strftime("%H:%M", time.localtime(z["last_seen"]))
        card = hwlogic.CARDINALS[hwlogic.sector(z["last_heading"])] if z["last_heading"] is not None else None
        reason = (f"OVERDUE RIDER (welfare check, not a confirmed crash): silent {silent_min} min, ~{z['stretch_km']:g} km low-signal stretch. "
                  f"Last heard {seen}" + (f", heading {card}" if card else "") + (f", {z['last_speed']:.0f} km/h" if z["last_speed"] is not None else ""))
        d = {"client_id": "zw-" + secrets.token_hex(8), "lat": lat, "lon": lon, "speed_kmh": z["last_speed"], "severity": "major", "confidence": "medium",
             "name": r["name"], "phone": r["phone"], "blood_group": r["blood_group"], "contact": None,
             "note": medical_note(r, reason), "simulated": bool(z["simulated"])}
        row, _ = create_incident(db, d, "overdue")
        link = f"{base_url()}/track/{row['client_id']}"
        for who in (r["c1_phone"], r["c2_phone"]):
            if who:
                notify(db, row["id"], who, f"{app.config['APP_NAME']}: nothing heard from {r['name'] or 'your contact'} since {seen}. Last position {zone_where(z)}. "
                                           f"They said they would be out of signal for ~{z['stretch_km']:g} km. The ambulance control room has been told. Live status: {link}")
        db.execute("UPDATE zone_watches SET incident_id=? WHERE id=?", (row["id"], z["id"]))
        zlog(db, z["id"], "escalated", f"incident #{row['id']} opened (welfare check); contacts told; last position {zone_where(z)}")

    def zone_sweep(db, now):
        for z in db.execute("SELECT * FROM zone_watches WHERE status IN ('active','overdue')").fetchall():
            if z["status"] == "active" and now - z["last_seen"] >= z["limit_s"]:
                if db.execute("UPDATE zone_watches SET status='overdue', overdue_at=? WHERE id=? AND status='active'", (now, z["id"])).rowcount:
                    r = rider_row(db, z["rider_id"])
                    zlog(db, z["id"], "overdue", f"silent for {round((now - z['last_seen']) / 60)} min (limit {round(z['limit_s'] / 60)} min): nudging contacts, alert in {round(z['grace_s'] / 60)} min")
                    if r and r["c1_phone"]:
                        notify(db, None, r["c1_phone"], f"{app.config['APP_NAME']}: we have not heard from {r['name'] or 'your contact'} for {round((now - z['last_seen']) / 60)} min "
                                                        f"on a low-signal stretch. Last position {zone_where(z)}. If you can reach them, ask them to open the app. "
                                                        f"If nothing is heard in {round(z['grace_s'] / 60)} min the control room is alerted.")
            elif z["status"] == "overdue" and now >= z["overdue_at"] + z["grace_s"]:
                if db.execute("UPDATE zone_watches SET status='escalated', escalated_at=? WHERE id=? AND status='overdue'", (now, z["id"])).rowcount:
                    zone_escalate(db, z)

    def zone_json(z, now=None):
        now = now or time.time()
        silent = max(0, now - z["last_seen"])
        return {"id": z["id"], "status": z["status"], "started_at": z["started_at"], "stretch_km": z["stretch_km"], "speed_kmh": z["speed_kmh"],
                "buffer_min": z["buffer_min"], "limit_s": z["limit_s"], "grace_s": z["grace_s"], "silent_s": round(silent),
                "remaining_s": max(0, round(z["limit_s"] - silent)) if z["status"] == "active" else 0,
                "grace_left_s": max(0, round(z["overdue_at"] + z["grace_s"] - now)) if z["status"] == "overdue" and z["overdue_at"] else None,
                "last_source": z["last_source"], "last_lat": z["last_lat"], "last_lon": z["last_lon"], "incident_id": z["incident_id"],
                "end_reason": z["end_reason"], "simulated": bool(z["simulated"]), "server_now": now}

    def sweep(db, now=None):
        """Run the clock: auto-resolve phone drops where the bike is plainly still being ridden, escalate expired timers.
        Safe to call from many places and many processes: every state change is a conditional UPDATE."""
        now = now or time.time()
        for s in db.execute("SELECT * FROM safety_sessions WHERE status='counting'").fetchall():
            if s["trigger"] not in NO_AUTO_RESOLVE and s["vehicle_id"] and riding_since(db, s["vehicle_id"], s["created_at"]):
                if db.execute("UPDATE safety_sessions SET status='auto_resolved', cancelled_by='bike_moving', resolved_at=? WHERE id=? AND status='counting'", (now, s["id"])).rowcount:
                    log(db, s["id"], "auto_resolved", f"bike kept moving at >= {RIDING_KMH:.0f} km/h for {RIDING_S:.0f} s: the phone fell, the rider is riding")
                    restore_if_needed(db, s["id"], s["vehicle_id"])
                continue
            if s["deadline_at"] <= now:
                if db.execute("UPDATE safety_sessions SET status='escalated', resolved_at=? WHERE id=? AND status='counting'", (now, s["id"])).rowcount:
                    escalate(db, s)
        zone_sweep(db, now)
        db.commit()

    ctx["sweep"] = sweep
    ctx["init"] = init

    # ---- phone endpoints
    @app.post("/api/safety/trigger")
    @rider_required
    def api_safety_trigger():
        if rate_limited():
            return err("too many requests", 429)
        d, db = body(), get_db()
        trig = d.get("trigger")
        if trig not in TRIGGERS:
            return err("unknown trigger")
        r = rider_row(db)
        v = vehicle_row(db, r["id"])
        lat, lon = num(d.get("lat")), num(d.get("lon"))
        if lat is None or lon is None:
            lat = lon = None
        s, created = start_session(db, r, v, trig, "phone", lat, lon, num(d.get("accuracy_m")), num(d.get("peak_g")), num(d.get("speed_kmh")),
                                   bool(d.get("simulated")), num(d.get("countdown_s")))
        return jsonify(session_json(s)), 201 if created else 200

    @app.get("/api/safety/active")
    @rider_required
    def api_safety_active():
        db = get_db()
        r = rider_row(db)
        touch_zone(db, r["id"], source="phone")                              # the phone reached the server: it has signal
        sweep(db)
        s = active_session(db, r["id"]) or db.execute(
            "SELECT * FROM safety_sessions WHERE rider_id=? AND resolved_at>? ORDER BY id DESC LIMIT 1", (r["id"], time.time() - 600)).fetchone()
        return jsonify(session=session_json(s) if s else None)

    @app.post("/api/safety/<int:sid>/cancel")
    @rider_required
    def api_safety_cancel(sid):
        d, db = body(), get_db()
        s = db.execute("SELECT * FROM safety_sessions WHERE id=? AND rider_id=?", (sid, session["rider"])).fetchone()
        if not s:
            return err("unknown session", 404)
        if (num(d.get("held_ms")) or 0) < hwlogic.HOLD_MS:
            return err("Hold the button for 3 seconds to cancel.", 400)
        sweep(db)
        s = db.execute("SELECT * FROM safety_sessions WHERE id=?", (sid,)).fetchone()
        if s["status"] == "escalated" and s["incident_id"]:             # too late to stop the call, but tell the control room the rider is fine
            db.execute("UPDATE incidents SET status='false_alarm', closed_at=? WHERE id=? AND status='new'", (time.time(), s["incident_id"]))
            log(db, sid, "rider_ok_after_escalation", "rider held the button after the alert went out")
            restore_if_needed(db, sid, s["vehicle_id"])
            db.commit()
            return jsonify(session_json(db.execute("SELECT * FROM safety_sessions WHERE id=?", (sid,)).fetchone()))
        cancel_session(db, sid, "phone")
        return jsonify(session_json(db.execute("SELECT * FROM safety_sessions WHERE id=?", (sid,)).fetchone()))

    # ---- dead-zone watch endpoints
    @app.post("/api/zone/start")
    @rider_required
    def api_zone_start():
        d, db = body(), get_db()
        r = rider_row(db)
        if zone_row(db, r["id"]):
            return err("a watch is already running: end it first", 409)
        km, spd, buf = num(d.get("stretch_km")), num(d.get("speed_kmh")), num(d.get("buffer_min"))
        spd = ZONE_DEFAULT_SPEED_KMH if spd is None else spd
        buf = ZONE_DEFAULT_BUFFER_MIN if buf is None else buf
        if km is None or not (1 <= km <= 300):
            return err("stretch_km must be between 1 and 300")
        if not (10 <= spd <= 80):
            return err("speed_kmh must be between 10 and 80")
        if not (5 <= buf <= 120):
            return err("buffer_min must be between 5 and 120")
        limit = zone_limit_s(km, spd, buf)
        if limit > ZONE_MAX_LIMIT_S:
            return err("that is longer than 12 hours: start a new watch later in the trip")
        grace = float(cfg.get("ZONE_GRACE_S", ZONE_GRACE_S))
        sim = bool(d.get("simulated"))
        if sim and num(d.get("demo_limit_s")):                      # demos only: real watches can never be shortened
            limit = max(10, min(limit, float(num(d.get("demo_limit_s")))))
            grace = max(5, min(grace, float(num(d.get("demo_grace_s")) or 10)))
        v = vehicle_row(db, r["id"])
        now = time.time()
        lat, lon = r["phone_lat"], r["phone_lon"]
        if lat is None and v and v["lat"] is not None:
            lat, lon = v["lat"], v["lon"]
        cur = db.execute("INSERT INTO zone_watches(rider_id,vehicle_id,started_at,limit_s,grace_s,stretch_km,speed_kmh,buffer_min,status,last_seen,last_source,"
                         "last_lat,last_lon,start_lat,start_lon,simulated) VALUES (?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?,?)",
                         (r["id"], v["id"] if v else None, now, limit, grace, km, spd, buf, now, "start", lat, lon, lat, lon, 1 if sim else 0))
        zlog(db, cur.lastrowid, "started", f"{km:g} km stretch, assumed {spd:g} km/h + {buf:g} min buffer: alert if silent for {round(limit / 60)} min")
        db.commit()
        return jsonify(zone_json(db.execute("SELECT * FROM zone_watches WHERE id=?", (cur.lastrowid,)).fetchone())), 201

    @app.get("/api/zone")
    @rider_required
    def api_zone():
        db = get_db()
        r = rider_row(db)
        touch_zone(db, r["id"], source="phone")                      # this call itself proves the phone has signal
        sweep(db)
        z = zone_row(db, r["id"], live_only=False)
        if z and z["status"] == "ended" and (z["ended_at"] or 0) < time.time() - 600:
            z = None
        return jsonify(watch=zone_json(z) if z else None)

    @app.post("/api/zone/end")
    @rider_required
    def api_zone_end():
        db = get_db()
        r = rider_row(db)
        z = zone_row(db, r["id"])
        if not z:
            return err("no watch is running", 404)
        db.execute("UPDATE zone_watches SET status='ended', end_reason='arrived', ended_at=? WHERE id=? AND status IN ('active','overdue','escalated')", (time.time(), z["id"]))
        zlog(db, z["id"], "ended", "rider ended the watch (arrived / back in coverage)")
        if z["status"] == "escalated" and z["incident_id"]:
            db.execute("UPDATE incidents SET note=substr(COALESCE(note,'') || ' | UPDATE: rider ended the watch themselves (they are OK). Confirm by phone before closing.', 1, 400) WHERE id=?", (z["incident_id"],))
        db.commit()
        return jsonify(ok=True)

    # ---- tracker (device) endpoints
    def device_auth(db):
        d = request.get_json(silent=True) if request.is_json else None
        d = d if isinstance(d, dict) else {}
        tid, key = str(d.get("tracker_id") or ""), request.headers.get("X-Device-Key", "")
        v = db.execute("SELECT * FROM vehicles WHERE tracker_id=?", (tid,)).fetchone() if tid else None
        want = v["tracker_key_hash"] if v else hashlib.sha256(b"-").hexdigest()
        if not (key and secrets.compare_digest(hashlib.sha256(key.encode()).hexdigest(), want)) or not v:
            return None, d
        return v, d

    def phone_block(r, now):
        if not r or r["phone_lat"] is None:
            return None
        return {"lat": r["phone_lat"], "lon": r["phone_lon"], "acc": r["phone_acc"], "age_s": round(now - r["phone_at"]) if r["phone_at"] else None}

    @app.post("/api/device/sync")
    def api_device_sync():
        """The tracker calls this every few seconds with its GPS fix. The reply carries the countdown, the phone's last
        position (so the OLED can point to it, even offline afterwards), and any relay commands."""
        db = get_db()
        v, d = device_auth(db)
        if not v:
            return err("bad tracker id or key", 401)
        now = time.time()
        fix_ok = num(d.get("lat")) is not None and num(d.get("lon")) is not None and d.get("fix", True)
        if fix_ok:
            record_position(db, v, num(d.get("lat")), num(d.get("lon")), num(d.get("speed_kmh")), num(d.get("heading")), None, "device")
        else:
            touch_zone(db, v["rider_id"], source="tracker")                  # the box is alive even without a GPS fix
        db.execute("UPDATE vehicles SET last_seen=?, battery=? WHERE id=?", (now, num(d.get("battery")), v["id"]))
        # the tracker tells us the relay's real state; trust it over our bookkeeping
        if d.get("ignition") in ("ok", "cut") and v["ignition"] in ("ok", "cut", "cut_requested", "restore_requested"):
            reported = d["ignition"]
            if reported == "cut" and v["ignition"] in ("cut_requested", "cut"):
                db.execute("UPDATE vehicles SET ignition='cut' WHERE id=?", (v["id"],))
            elif reported == "ok" and v["ignition"] in ("restore_requested", "ok"):
                db.execute("UPDATE vehicles SET ignition='ok' WHERE id=?", (v["id"],))
        r = rider_row(db, v["rider_id"])
        ev = d.get("event") if isinstance(d.get("event"), dict) else None
        if ev and ev.get("type") == "impact" and r:                       # the tracker's own impact sensor: works with a dead phone
            lat, lon = (num(d.get("lat")), num(d.get("lon"))) if fix_ok else (None, None)
            start_session(db, r, v, "device_impact", "device", lat, lon, None, num(ev.get("peak_g")), num(d.get("speed_kmh")), False)
        elif ev and ev.get("type") == "fall" and r:                       # hit >= 4 g, then lying tilted >= 65 deg for 2 s while stopped (tracker's own logic)
            lat, lon = (num(d.get("lat")), num(d.get("lon"))) if fix_ok else (None, None)
            start_session(db, r, v, "device_fall", "device", lat, lon, None, num(ev.get("peak_g")), num(d.get("speed_kmh")), False)
        sweep(db, now)
        s = active_session(db, r["id"]) if r else None
        if not s and r:
            s = db.execute("SELECT * FROM safety_sessions WHERE rider_id=? AND status='escalated' AND resolved_at>? ORDER BY id DESC LIMIT 1",
                           (r["id"], now - 900)).fetchone()
        cmds = []
        for c in db.execute("SELECT * FROM device_commands WHERE vehicle_id=? AND acked_at IS NULL ORDER BY id", (v["id"],)).fetchall():
            if c["sent_at"] is None:
                db.execute("UPDATE device_commands SET sent_at=? WHERE id=?", (now, c["id"]))
            cmds.append({"id": c["id"], "cmd": c["cmd"], "session_id": c["session_id"]})
        db.commit()
        return jsonify(server_time=now, session=session_json(s, now) if s else None, phone=phone_block(r, now), commands=cmds,
                       hold_ms=hwlogic.HOLD_MS, interlock={"max_kmh": hwlogic.INTERLOCK_MAX_KMH, "stable_s": hwlogic.INTERLOCK_STABLE_S,
                                                           "min_samples": hwlogic.INTERLOCK_MIN_SAMPLES, "max_age_s": hwlogic.INTERLOCK_MAX_AGE_S})

    def apply_ack(db, v, c, ok, detail):
        if ok:
            db.execute("UPDATE device_commands SET acked_at=?, ack_ok=1, ack_detail=? WHERE id=?", (time.time(), detail, c["id"]))
            new = "cut" if c["cmd"] == "ignition_cut" else "ok"
            db.execute("UPDATE vehicles SET ignition=? WHERE id=?", (new, v["id"]))
            log(db, c["session_id"], "ignition_" + new, f"tracker confirmed ({detail or 'ok'})")
        elif c["ack_detail"] != detail:                                  # refused, e.g. bike still moving: stay pending, log changes only
            db.execute("UPDATE device_commands SET ack_detail=? WHERE id=?", (detail, c["id"]))
            log(db, c["session_id"], "restore_refused" if c["cmd"] == "ignition_restore" else "cut_refused", detail or "refused")

    @app.post("/api/device/ack")
    def api_device_ack():
        db = get_db()
        v, d = device_auth(db)
        if not v:
            return err("bad tracker id or key", 401)
        c = db.execute("SELECT * FROM device_commands WHERE id=? AND vehicle_id=?", (int(num(d.get("command_id")) or 0), v["id"])).fetchone()
        if not c:
            return err("unknown command", 404)
        apply_ack(db, v, c, bool(d.get("ok")), txt(d.get("detail"), 80))
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/device/button")
    def api_device_button():
        """Handlebar button. Held >= 3 s: cancel the emergency. Shorter press: return distance + direction to the phone."""
        db = get_db()
        v, d = device_auth(db)
        if not v:
            return err("bad tracker id or key", 401)
        now = time.time()
        r = rider_row(db, v["rider_id"])
        held = num(d.get("held_ms")) or 0
        if held >= hwlogic.HOLD_MS:
            sweep(db, now)
            s = active_session(db, r["id"]) if r else None
            if s:
                cancel_session(db, s["id"], "tracker")
                return jsonify(action="cancel", cancelled=True, session_id=s["id"])
            s = db.execute("SELECT * FROM safety_sessions WHERE rider_id=? AND status='escalated' AND resolved_at>? ORDER BY id DESC LIMIT 1",
                           (r["id"], now - 900)).fetchone() if r else None
            if s:
                if s["incident_id"]:
                    db.execute("UPDATE incidents SET status='false_alarm', closed_at=? WHERE id=? AND status='new'", (now, s["incident_id"]))
                log(db, s["id"], "rider_ok_after_escalation", "rider held the tracker button after the alert went out")
                restore_if_needed(db, s["id"], v["id"])
                db.commit()
                return jsonify(action="cancel", cancelled=False, escalated=True, note="alert had already gone out; control room told you are OK")
            if v["ignition"] != "ok":                                    # nothing counting, but the engine is still cut: a long hold frees it
                restore_if_needed(db, None, v["id"])
                db.commit()
                return jsonify(action="cancel", cancelled=False, ignition_restore=True)
            return jsonify(action="cancel", cancelled=False, note="nothing to cancel")
        lat, lon, hd = num(d.get("lat")), num(d.get("lon")), num(d.get("heading"))
        ph = phone_block(r, now)
        if not ph or lat is None or lon is None:
            return jsonify(action="find", available=False, reason="no phone position yet" if not ph else "no GPS fix on the tracker")
        info = hwlogic.find_info(lat, lon, hd, ph["lat"], ph["lon"])
        info.update(action="find", available=True, phone_age_s=ph["age_s"], stale=bool(ph["age_s"] is not None and ph["age_s"] > 120))
        return jsonify(info)

    # ------------------------------------------------------------ control room: what happened, in order
    @app.get("/api/incidents/<int:iid>/safety")
    @dispatcher_required
    def api_incident_safety(iid):
        return jsonify(safety_info(get_db(), iid))

    # ------------------------------------------------------------ background sweeper (production only)
    def _sweeper():
        while True:
            time.sleep(2)
            try:
                with app.app_context():
                    sweep(get_db())
            except Exception:                                           # never let the clock thread die
                app.logger.exception("safety sweeper")

    if cfg["SAFETY_SWEEPER"] and not app.config.get("TESTING"):
        threading.Thread(target=_sweeper, daemon=True, name="safety-sweeper").start()


def zone_info(db, incident_id):
    """What the control room needs for a dead-zone welfare-check incident (source 'overdue'). Same consent rule as safety_info."""
    z = db.execute("SELECT * FROM zone_watches WHERE incident_id=?", (incident_id,)).fetchone()
    if not z:
        return None
    r = db.execute("SELECT * FROM riders WHERE id=?", (z["rider_id"],)).fetchone()
    now = time.time()
    med = None
    if r and r["medical_state"] == "saved" and r["medical_consent_at"]:
        med = {"blood_group": r["blood_group"], "allergies": r["allergies"], "conditions": r["conditions"], "medications": r["medications"], "organ_donor": r["organ_donor"]}
    last = None
    if z["last_lat"] is not None:
        last = {"lat": z["last_lat"], "lon": z["last_lon"], "speed_kmh": z["last_speed"], "heading": z["last_heading"], "source": z["last_source"], "age_s": round(now - z["last_seen"])}
    return {"watch_id": z["id"], "status": z["status"], "stretch_km": z["stretch_km"], "assumed_speed_kmh": z["speed_kmh"], "buffer_min": z["buffer_min"],
            "limit_min": round(z["limit_s"] / 60), "silent_min": round((now - z["last_seen"]) / 60), "last_heard": last, "medical": med,
            "contacts": [{"name": r[f"c{i}_name"], "phone": r[f"c{i}_phone"], "relation": r[f"c{i}_rel"]} for i in (1, 2) if r and r[f"c{i}_phone"]] if r else [],
            "timeline": [{"ts": e["ts"], "event": e["event"], "detail": e["detail"]} for e in db.execute("SELECT * FROM zone_log WHERE watch_id=? ORDER BY id", (z["id"],))]}


def safety_info(db, incident_id):
    """Everything the control room needs about a safety-timer incident. None for incidents from any other source.
    Medical details appear ONLY here, only for incidents the rider's own safety timer opened (the rider consented to this)."""
    s = db.execute("SELECT * FROM safety_sessions WHERE incident_id=?", (incident_id,)).fetchone()
    if not s:
        return None
    r = db.execute("SELECT * FROM riders WHERE id=?", (s["rider_id"],)).fetchone()
    v = db.execute("SELECT * FROM vehicles WHERE id=?", (s["vehicle_id"],)).fetchone() if s["vehicle_id"] else None
    now = time.time()
    bike = phone = gap = None
    if v and v["lat"] is not None:
        bike = {"lat": v["lat"], "lon": v["lon"], "speed_kmh": v["speed_kmh"], "age_s": round(now - v["pos_at"]) if v["pos_at"] else None,
                "source": v["pos_source"], "reg_no": v["reg_no"]}
    if r and r["phone_lat"] is not None:
        phone = {"lat": r["phone_lat"], "lon": r["phone_lon"], "age_s": round(now - r["phone_at"]) if r["phone_at"] else None}
    if bike and phone:
        gap = round(hwlogic.distance_m(bike["lat"], bike["lon"], phone["lat"], phone["lon"]))
    med = None
    if r and r["medical_state"] == "saved" and r["medical_consent_at"]:
        med = {"blood_group": r["blood_group"], "allergies": r["allergies"], "conditions": r["conditions"], "medications": r["medications"], "organ_donor": r["organ_donor"]}
    timeline = [{"ts": e["ts"], "event": e["event"], "detail": e["detail"]}
                for e in db.execute("SELECT * FROM safety_log WHERE session_id=? ORDER BY id", (s["id"],))]
    return {"session_id": s["id"], "trigger": s["trigger"], "source": s["source"], "countdown_s": round(s["deadline_at"] - s["created_at"]),
            "ignition": v["ignition"] if v else None, "bike": bike, "phone": phone, "phone_to_bike_m": gap, "medical": med,
            "contacts": [{"name": r[f"c{i}_name"], "phone": r[f"c{i}_phone"], "relation": r[f"c{i}_rel"]} for i in (1, 2) if r and r[f"c{i}_phone"]] if r else [],
            "insurance": ({"provider": r["ins_provider"], "policy_no": r["ins_policy_no"]} if r and r["ins_status"] == "have" else None),
            "timeline": timeline}
