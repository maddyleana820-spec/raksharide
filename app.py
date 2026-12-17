"""RakshaRide (internal folder name: goldenhour) - crash alert + ambulance dispatch for rural roads.

Run:   python app.py            (dev, http://127.0.0.1:5000)
Prod:  gunicorn -w 1 --threads 4 app:app

Environment variables:
  GH_PIN         dispatcher PIN            (default 1234 - CHANGE IT when deploying)
  GH_SECRET      Flask session secret      (set it; otherwise random per start)
  GH_APP_NAME    product name in UI + SMS  (default RakshaRide)
  GH_DB          SQLite file path          (default ./goldenhour.db)
  GH_SMS_NUMBER  control-room SMS number shown on the rider page
  GH_CAMERA_KEY  shared secret for camera systems posting to /api/camera/events
                 (default "camera-demo-key" - CHANGE IT when deploying; set to "" to switch the camera API off)
"""
import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import statistics
import time
from collections import defaultdict, deque
from functools import wraps

from flask import (Flask, abort, g, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for, has_request_context)

import cameras as cam
import ranking
import extras
import riderkit

BASE = os.path.dirname(os.path.abspath(__file__))
OPEN_STATUSES = ("new", "dispatched", "on_scene", "transporting")
SEVERITIES = ("moderate", "major", "critical")
ML_DETECTORS = ("ml-v1", "ml-v2", "ml-v3")      # which learned model raised an alert; anything else is stored as rules/sms/camera
NEXT_STATUSES = ("on_scene", "transporting", "closed", "false_alarm")
MAX_TEXT = 120

SCHEMA = """
CREATE TABLE IF NOT EXISTS hospitals(
  id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL, level TEXT,
  icu INTEGER, open24 INTEGER, phone TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS ambulances(
  id INTEGER PRIMARY KEY, callsign TEXT, base TEXT, lat REAL, lon REAL,
  status TEXT DEFAULT 'available');
CREATE TABLE IF NOT EXISTS incidents(
  id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT UNIQUE, created_at REAL,
  lat REAL, lon REAL, accuracy_m REAL, speed_kmh REAL, peak_g REAL,
  severity TEXT, confidence TEXT, detector TEXT, ml_prob REAL, source TEXT, simulated INTEGER DEFAULT 0,
  name TEXT, phone TEXT, blood_group TEXT, contact TEXT, note TEXT,
  status TEXT DEFAULT 'new', ambulance_id INTEGER, hospital_id INTEGER, eta_min REAL,
  dispatched_at REAL, on_scene_at REAL, transporting_at REAL, closed_at REAL);
CREATE TABLE IF NOT EXISTS cameras(
  id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL, heading REAL, kind TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS camera_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, camera_id INTEGER, created_at REAL, event_type TEXT,
  confidence REAL, lat REAL, lon REAL, incident_id INTEGER, simulated INTEGER DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id INTEGER, camera_event_id INTEGER, created_at REAL, jpeg BLOB);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id INTEGER, to_number TEXT,
  body TEXT, created_at REAL, simulated INTEGER DEFAULT 1);
"""


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("GH_DB", os.path.join(BASE, "goldenhour.db")),
        SECRET_KEY=os.environ.get("GH_SECRET") or secrets.token_hex(16),
        DISPATCH_PIN=os.environ.get("GH_PIN", "1234"),
        CONTROL_ROOM_SMS=os.environ.get("GH_SMS_NUMBER", "+910000000000"),
        RATE_LIMIT_PER_MIN=30,
        MAX_CONTENT_LENGTH=320 * 1024,          # room for one small JPEG snapshot (<=150 KB, base64)
        CAMERA_KEY=os.environ.get("GH_CAMERA_KEY", "camera-demo-key"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SAFETY_COUNTDOWN_S=int(os.environ.get("GH_SAFETY_S", riderkit.COUNTDOWN_S)),   # seconds the rider has to hold-cancel
        FLEET_KEY=os.environ.get("GH_FLEET_KEY", "fleet-demo-key"),                     # "" switches the fleet/locator feed off
        APP_NAME=os.environ.get("GH_APP_NAME", "RakshaRide"),                          # product name shown in the UI and in SMS texts (change here, nowhere else)
        BASE_URL=os.environ.get("GH_BASE_URL", ""),                                    # public URL used in SMS links when no request is active
    )
    if test_config:
        app.config.update(test_config)

    @app.context_processor
    def _brand():
        return {"app_name": app.config["APP_NAME"]}

    # ------------------------------------------------------------ database
    def get_db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"])
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def init_db():
        db = sqlite3.connect(app.config["DATABASE"])
        db.executescript(SCHEMA)
        db.executescript(riderkit.SCHEMA)
        db.executescript(extras.SCHEMA)
        riderkit.migrate(db)
        cols = [r[1] for r in db.execute("PRAGMA table_info(incidents)")]
        for col, typ in (("detector", "TEXT"), ("ml_prob", "REAL")):   # migrate databases made before the ML option
            if col not in cols:
                db.execute(f"ALTER TABLE incidents ADD COLUMN {col} {typ}")
        if db.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0] == 0:
            with open(os.path.join(BASE, "data", "hospitals.csv"), newline="") as f:
                for r in csv.DictReader(f):
                    db.execute("INSERT INTO hospitals VALUES (?,?,?,?,?,?,?,?,?)",
                               (int(r["id"]), r["name"], float(r["lat"]), float(r["lon"]),
                                r["level"], int(r["icu"]), int(r["open24"]), r["phone"], r["source"]))
        if db.execute("SELECT COUNT(*) FROM ambulances").fetchone()[0] == 0:
            with open(os.path.join(BASE, "data", "ambulances.csv"), newline="") as f:
                for r in csv.DictReader(f):
                    db.execute("INSERT INTO ambulances VALUES (?,?,?,?,?,?)",
                               (int(r["id"]), r["callsign"], r["base"], float(r["lat"]),
                                float(r["lon"]), r["status"]))
        if db.execute("SELECT COUNT(*) FROM cameras").fetchone()[0] == 0:
            with open(os.path.join(BASE, "data", "cameras.csv"), newline="") as f:
                for r in csv.DictReader(f):
                    db.execute("INSERT INTO cameras VALUES (?,?,?,?,?,?,?)",
                               (int(r["id"]), r["name"], float(r["lat"]), float(r["lon"]),
                                float(r["heading"]), r["kind"], r["source"]))
        db.commit()
        db.close()

    init_db()

    # ------------------------------------------------------------ helpers
    hits = defaultdict(deque)

    def rate_limited():
        limit = app.config["RATE_LIMIT_PER_MIN"]
        if not limit:
            return False
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
        now = time.time()
        q = hits[ip]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False

    def num(x):
        try:
            v = float(x)
            return v if v == v and abs(v) != float("inf") else None
        except (TypeError, ValueError):
            return None

    def text(x, n=MAX_TEXT):
        return str(x).strip()[:n] if x not in (None, "") else None

    def dispatcher_required(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not session.get("dispatcher"):
                if request.path.startswith("/api/"):
                    return jsonify(error="dispatcher login required"), 401
                return redirect(url_for("login"))
            return fn(*a, **kw)
        return wrapper

    rk = {}                                               # filled by riderkit.register() at the end of create_app

    def base_url():
        if app.config["BASE_URL"]:
            return app.config["BASE_URL"].rstrip("/")
        return request.host_url.rstrip("/") if has_request_context() else ""

    def hospitals_list(db):
        return [dict(r) for r in db.execute("SELECT * FROM hospitals")]

    def ambulances_list(db):
        return [dict(r) for r in db.execute("SELECT * FROM ambulances")]

    def camera_context(db, d):
        """Camera events near this incident in space+time (read-time, so linking works in both directions),
        and other OPEN incidents that look like the same crash (possible duplicates)."""
        if d["lat"] is None:
            return [], []
        evs = []
        for e in db.execute("SELECT e.*, c.name AS camera_name FROM camera_events e LEFT JOIN cameras c ON c.id=e.camera_id "
                            "WHERE e.created_at BETWEEN ? AND ? ORDER BY e.created_at DESC",
                            (d["created_at"] - cam.FUSE_WINDOW_S, d["created_at"] + cam.FUSE_WINDOW_S)):
            if e["incident_id"] == d["id"] or cam.is_nearby(d["lat"], d["lon"], d["created_at"], e["lat"], e["lon"], e["created_at"]):
                evs.append({"id": e["id"], "camera": e["camera_name"] or "camera", "event_type": e["event_type"],
                            "confidence": e["confidence"], "offset_s": round(e["created_at"] - d["created_at"]),
                            "distance_m": round(cam.distance_km(d["lat"], d["lon"], e["lat"], e["lon"]) * 1000),
                            "simulated": bool(e["simulated"]),
                            "snapshot_ids": [x["id"] for x in db.execute(
                                "SELECT id FROM snapshots WHERE camera_event_id=?", (e["id"],))]})
        rel = []
        for r in db.execute("SELECT id, source, created_at, lat, lon FROM incidents WHERE id<>? AND status IN (%s)"
                            % ",".join("?" * len(OPEN_STATUSES)), (d["id"], *OPEN_STATUSES)):
            if cam.is_nearby(d["lat"], d["lon"], d["created_at"], r["lat"], r["lon"], r["created_at"]):
                rel.append({"id": r["id"], "source": r["source"]})
        return evs[:6], rel[:4]

    def incident_dict(db, row, with_suggestions=False):
        d = dict(row)
        d["time_to_dispatch_s"] = (round(d["dispatched_at"] - d["created_at"])
                                   if d["dispatched_at"] else None)
        d["ambulance"] = None
        d["hospital"] = None
        if d["ambulance_id"]:
            a = db.execute("SELECT * FROM ambulances WHERE id=?", (d["ambulance_id"],)).fetchone()
            d["ambulance"] = dict(a) if a else None
        if d["hospital_id"]:
            h = db.execute("SELECT * FROM hospitals WHERE id=?", (d["hospital_id"],)).fetchone()
            d["hospital"] = dict(h) if h else None
        d["camera_evidence"], d["related_incidents"] = camera_context(db, d)
        d["safety"] = riderkit.safety_info(db, d["id"]) if d["source"] == "safety" else None
        d["zone"] = riderkit.zone_info(db, d["id"]) if d["source"] == "overdue" else None
        d["snapshot_ids"] = [r["id"] for r in db.execute(
            "SELECT id FROM snapshots WHERE incident_id=? ORDER BY id", (d["id"],))]
        d["checkins"] = extras.checkins_for(db, d["id"])
        d["notifications"] = [dict(r) for r in db.execute(
            "SELECT to_number, body, created_at, simulated FROM outbox WHERE incident_id=?", (d["id"],))]
        if with_suggestions and d["lat"] is not None and d["status"] in OPEN_STATUSES:
            d["suggest_hospitals"] = ranking.rank_hospitals(
                d["lat"], d["lon"], d["severity"], hospitals_list(db))
            d["suggest_ambulances"] = ranking.rank_ambulances(
                d["lat"], d["lon"], ambulances_list(db))
        return d

    def public_status(db, row):
        d = incident_dict(db, row)
        return {
            "client_id": d["client_id"], "status": d["status"], "created_at": d["created_at"],
            "ambulance": d["ambulance"]["callsign"] if d["ambulance"] else None,
            "eta_min": d["eta_min"],
            "hospital": d["hospital"]["name"] if d["hospital"] else None,
        }

    def metrics(db):
        rows = db.execute("SELECT * FROM incidents").fetchall()
        real = [r for r in rows if r["status"] != "false_alarm"]
        td = [r["dispatched_at"] - r["created_at"] for r in real if r["dispatched_at"]]
        eta = [r["eta_min"] for r in real if r["eta_min"] is not None]
        return {
            "total": len(rows),
            "open": sum(1 for r in rows if r["status"] in OPEN_STATUSES),
            "awaiting_dispatch": sum(1 for r in rows if r["status"] == "new"),
            "false_alarms": sum(1 for r in rows if r["status"] == "false_alarm"),
            "median_time_to_dispatch_s": round(statistics.median(td)) if td else None,
            "median_ambulance_eta_min": round(statistics.median(eta)) if eta else None,
        }

    def notify(db, incident_id, to_number, body):
        """Notification outbox. SIMULATED: nothing is sent until an SMS provider
        is wired in here (see README 'Going live')."""
        if to_number:
            db.execute("INSERT INTO outbox(incident_id,to_number,body,created_at,simulated) "
                       "VALUES (?,?,?,?,1)", (incident_id, to_number, body, time.time()))

    def create_incident(db, d, source):
        """Shared by the app endpoint and the SMS webhook. Idempotent on client_id."""
        client_id = text(d.get("client_id"), 64) or secrets.token_hex(8)
        existing = db.execute("SELECT * FROM incidents WHERE client_id=?", (client_id,)).fetchone()
        if existing:
            return existing, False
        lat, lon = num(d.get("lat")), num(d.get("lon"))
        if (lat is None) != (lon is None):
            raise ValueError("lat and lon must be given together")
        if lat is not None and not (6.0 <= lat <= 38.0 and 68.0 <= lon <= 98.0):
            raise ValueError("location is outside India")
        sev = d.get("severity") if d.get("severity") in SEVERITIES else "major"
        peak = num(d.get("peak_g"))
        speed = num(d.get("speed_kmh"))
        detector = d.get("detector") if d.get("detector") in ML_DETECTORS else None
        cur = db.execute(
            "INSERT INTO incidents(client_id,created_at,lat,lon,accuracy_m,speed_kmh,peak_g,severity,"
            "confidence,source,simulated,name,phone,blood_group,contact,note,detector,ml_prob) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (client_id, time.time(), lat, lon, num(d.get("accuracy_m")), speed, peak, sev,
             ("reported" if source == "bystander" else text(d.get("confidence"), 10) or "high"), source, 1 if d.get("simulated") else 0,
             text(d.get("name")), text(d.get("phone"), 20), text(d.get("blood_group"), 5),
             text(d.get("contact"), 20), text(d.get("note"), 200),
             detector or {"sms": "sms", "camera": "camera", "bystander": "bystander", "safety": "safety-timer", "overdue": "overdue-watch"}.get(source, "rules"),
             num(d.get("ml_prob")) if detector else None))
        row = db.execute("SELECT * FROM incidents WHERE id=?", (cur.lastrowid,)).fetchone()
        if row["contact"]:
            where = f"{lat:.5f},{lon:.5f}" if lat is not None else "unknown location"
            notify(db, row["id"], row["contact"],
                   f"{app.config['APP_NAME']}: possible crash involving {row['name'] or 'your contact'} at {where}. "
                   f"Control room has been alerted. Live status: {base_url()}/track/{row['client_id']}")
        jpeg = cam.decode_jpeg(d.get("snapshot"))
        if jpeg:                                           # opt-in dashcam frame from the rider's phone
            db.execute("INSERT INTO snapshots(incident_id, created_at, jpeg) VALUES (?,?,?)",
                       (row["id"], time.time(), jpeg))
        db.commit()
        return row, True

    # ------------------------------------------------------------ pages
    @app.get("/")
    def home():
        return render_template("home.html")

    @app.get("/legal")
    def legal():
        return render_template("legal.html")

    @app.get("/rider")
    def rider():
        """Logged-in riders (profile complete) get the full app; everyone else is sent to log in. ?guest=1 is the no-account demo."""
        db, acct = get_db(), None
        if request.args.get("guest") != "1":
            r = db.execute("SELECT * FROM riders WHERE id=?", (session.get("rider"),)).fetchone() if session.get("rider") else None
            if not r:
                return redirect(url_for("account_login", next="/rider"))
            v = db.execute("SELECT * FROM vehicles WHERE rider_id=? ORDER BY id LIMIT 1", (r["id"],)).fetchone()
            if not riderkit.onboarding_complete(r, v):
                return redirect(url_for("onboarding"))
            acct = {"name": r["name"], "reg_no": v["reg_no"], "tracker": bool(v["tracker_id"]), "cut_enabled": bool(v["cut_enabled"]),
                    "phone": r["phone"], "blood": r["blood_group"], "contact": r["c1_phone"]}
        return render_template("rider.html", sms_number=app.config["CONTROL_ROOM_SMS"], acct=acct,
                               countdown_s=app.config["SAFETY_COUNTDOWN_S"])

    @app.get("/report")
    def report():
        """No-app page for a bystander: one tap sends the location (and an optional photo) to the control room."""
        return render_template("report.html")

    @app.get("/track/<client_id>")
    def track(client_id):
        """Read-only live status for the rider's family. The unguessable client_id is the access token."""
        if client_id.startswith("cam-"):                      # sequential camera ids are guessable: never expose those
            abort(404)
        return render_template("track.html", client_id=client_id)

    @app.get("/dispatch")
    @dispatcher_required
    def dispatch():
        return render_template("dispatch.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            if secrets.compare_digest(request.form.get("pin", ""), app.config["DISPATCH_PIN"]):
                session["dispatcher"] = True
                return redirect(url_for("dispatch"))
            error = "Wrong PIN"
        return render_template("login.html", error=error)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("home"))

    @app.get("/sw.js")
    def service_worker():
        resp = send_from_directory(os.path.join(BASE, "static"), "sw.js",
                                   mimetype="application/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/healthz")
    def healthz():
        return jsonify(ok=True)

    # ------------------------------------------------------------ rider API (public)
    @app.post("/api/alerts")
    def api_alert():
        if rate_limited():
            return jsonify(error="too many requests"), 429
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            return jsonify(error="JSON body required"), 400
        db = get_db()
        try:
            src = "bystander" if d.get("reporter") == "bystander" else ("demo" if d.get("simulated") else "app")
            row, created = create_incident(db, d, src)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(public_status(db, row)), 201 if created else 200

    @app.get("/api/alerts/<client_id>/status")
    def api_alert_status(client_id):
        db = get_db()
        row = db.execute("SELECT * FROM incidents WHERE client_id=?", (client_id,)).fetchone()
        if not row:
            return jsonify(error="unknown alert"), 404
        return jsonify(public_status(db, row))

    @app.post("/api/alerts/<client_id>/cancel")
    def api_alert_cancel(client_id):
        """Rider says 'I'm OK' after the alert already went out."""
        db = get_db()
        row = db.execute("SELECT * FROM incidents WHERE client_id=?", (client_id,)).fetchone()
        if not row:
            return jsonify(error="unknown alert"), 404
        if row["status"] == "new":
            db.execute("UPDATE incidents SET status='false_alarm', closed_at=? WHERE id=?",
                       (time.time(), row["id"]))
            db.commit()
            row = db.execute("SELECT * FROM incidents WHERE id=?", (row["id"],)).fetchone()
        return jsonify(public_status(db, row))

    SMS_RE = re.compile(r"^\s*GH1\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+"
                        r"(\d+(?:\.\d+)?)\s*(.*)$", re.I)

    @app.post("/api/sms/inbound")
    def sms_inbound():
        """Webhook for an SMS gateway (Twilio-style form fields From / Body).
        Body format:  GH1 <lat> <lon> <peak_g> <speed_kmh> <name>"""
        if rate_limited():
            return jsonify(error="too many requests"), 429
        body = request.values.get("Body", "")
        sender = request.values.get("From", "")
        m = SMS_RE.match(body)
        if not m:
            return jsonify(error="unrecognised format"), 400
        lat, lon, peak, speed, name = m.groups()
        peak = float(peak)
        sev = "critical" if peak >= 12 or float(speed) >= 50 and peak >= 8 else (
            "major" if peak >= 7 or float(speed) >= 35 else "moderate")
        digest = hashlib.sha1(f"{sender}|{body}".encode()).hexdigest()[:16]
        db = get_db()
        try:
            row, created = create_incident(db, {
                "client_id": "sms-" + digest, "lat": lat, "lon": lon, "peak_g": peak,
                "speed_kmh": speed, "severity": sev, "name": name or None,
                "phone": sender, "confidence": "high"}, "sms")
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(public_status(db, row)), 201 if created else 200

    # ------------------------------------------------------------ dispatcher API
    @app.get("/api/incidents")
    @dispatcher_required
    def api_incidents():
        db = get_db()
        rk["sweep"](db)                                   # run the safety clocks so a timer that just expired shows up now
        show_all = request.args.get("all") == "1"
        rows = db.execute("SELECT * FROM incidents ORDER BY created_at DESC LIMIT 200").fetchall()
        out = [incident_dict(db, r, with_suggestions=True) for r in rows
               if show_all or r["status"] in OPEN_STATUSES]
        return jsonify(incidents=out, metrics=metrics(db), server_time=time.time())

    @app.get("/api/resources")
    @dispatcher_required
    def api_resources():
        db = get_db()
        return jsonify(hospitals=hospitals_list(db), ambulances=ambulances_list(db))

    @app.post("/api/incidents/<int:iid>/dispatch")
    @dispatcher_required
    def api_dispatch(iid):
        db = get_db()
        d = request.get_json(silent=True) or {}
        inc = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        if not inc:
            return jsonify(error="no such incident"), 404
        if inc["status"] != "new":
            return jsonify(error=f"incident is already '{inc['status']}'"), 409
        amb = db.execute("SELECT * FROM ambulances WHERE id=?", (d.get("ambulance_id"),)).fetchone()
        hosp = db.execute("SELECT * FROM hospitals WHERE id=?", (d.get("hospital_id"),)).fetchone()
        if not amb or amb["status"] != "available":
            return jsonify(error="ambulance not available"), 409
        if not hosp:
            return jsonify(error="unknown hospital"), 400
        eta = None
        if inc["lat"] is not None:
            from geo import eta_minutes, haversine_km
            eta = round(eta_minutes(haversine_km(inc["lat"], inc["lon"], amb["lat"], amb["lon"])))
        db.execute("UPDATE ambulances SET status='busy' WHERE id=?", (amb["id"],))
        db.execute("UPDATE incidents SET status='dispatched', ambulance_id=?, hospital_id=?, eta_min=?, "
                   "dispatched_at=? WHERE id=?", (amb["id"], hosp["id"], eta, time.time(), iid))
        if hosp["phone"]:                                      # pre-alert so the trauma team is ready (SMS provider is simulated)
            notify(db, iid, hosp["phone"],
                   f"{app.config['APP_NAME']} pre-alert: {inc['severity']} road-crash patient en route"
                   + (f", ambulance ETA to scene ~{eta} min" if eta is not None else "")
                   + (f", blood group {inc['blood_group']}" if inc["blood_group"] else "") + ". Please prepare the trauma team.")
        db.commit()
        row = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        return jsonify(incident_dict(db, row))

    @app.post("/api/incidents/<int:iid>/status")
    @dispatcher_required
    def api_status(iid):
        db = get_db()
        d = request.get_json(silent=True) or {}
        new = d.get("status")
        if new not in NEXT_STATUSES:
            return jsonify(error="bad status"), 400
        inc = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        if not inc:
            return jsonify(error="no such incident"), 404
        if inc["status"] not in OPEN_STATUSES:
            return jsonify(error=f"incident is already '{inc['status']}'"), 409
        if new in ("on_scene", "transporting") and inc["status"] == "new":
            return jsonify(error="dispatch an ambulance first"), 409
        now = time.time()
        col = {"on_scene": "on_scene_at", "transporting": "transporting_at",
               "closed": "closed_at", "false_alarm": "closed_at"}[new]
        db.execute(f"UPDATE incidents SET status=?, {col}=? WHERE id=?", (new, now, iid))
        if new in ("closed", "false_alarm") and inc["ambulance_id"]:
            # ambulance is free again, at the hospital (or where it stood if none)
            h = db.execute("SELECT lat, lon FROM hospitals WHERE id=?", (inc["hospital_id"],)).fetchone()
            if h and new == "closed":
                db.execute("UPDATE ambulances SET status='available', lat=?, lon=? WHERE id=?",
                           (h["lat"], h["lon"], inc["ambulance_id"]))
            else:
                db.execute("UPDATE ambulances SET status='available' WHERE id=?", (inc["ambulance_id"],))
        db.commit()
        row = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        return jsonify(incident_dict(db, row))

    # ------------------------------------------------------------ cameras
    def ingest_camera_event(db, camera, event_type, confidence, jpeg, simulated, note=None):
        """Store a camera event, then fuse it with incidents. Returns a dict describing what happened.
        Order: (1) join an open incident from the SAME camera, (2) corroborate an open rider/SMS incident
        nearby, (3) open a new 'camera' incident if the type is serious and confidence >= MIN_CONF_TO_OPEN,
        (4) otherwise only log it."""
        now = time.time()
        cur = db.execute("INSERT INTO camera_events(camera_id,created_at,event_type,confidence,lat,lon,simulated,note) "
                         "VALUES (?,?,?,?,?,?,?,?)",
                         (camera["id"], now, event_type, confidence, camera["lat"], camera["lon"], 1 if simulated else 0, note))
        eid = cur.lastrowid
        if jpeg:
            db.execute("INSERT INTO snapshots(camera_event_id, created_at, jpeg) VALUES (?,?,?)", (eid, now, jpeg))
        result = {"event_id": eid, "incident_id": None, "action": "logged"}
        if event_type in cam.INCIDENT_TYPES and confidence >= cam.MIN_CONF_TO_OPEN:
            opens = db.execute("SELECT * FROM incidents WHERE status IN (%s)" % ",".join("?" * len(OPEN_STATUSES)),
                               OPEN_STATUSES).fetchall()
            near = [r for r in opens if cam.is_nearby(camera["lat"], camera["lon"], now, r["lat"], r["lon"], r["created_at"])]
            same_cam = [r for r in near if r["source"] == "camera"]
            other = [r for r in near if r["source"] != "camera"]
            if same_cam:
                result.update(incident_id=same_cam[0]["id"], action="merged_into_camera_incident")
            elif other:
                result.update(incident_id=other[0]["id"], action="corroborates_incident")
            else:
                row, _ = create_incident(db, {
                    "client_id": f"cam-{eid}", "lat": camera["lat"], "lon": camera["lon"], "severity": cam.INCIDENT_TYPES[event_type],
                    "confidence": "unverified", "name": "Camera: " + (camera["name"] or "camera"),
                    "note": f"{event_type} at {confidence:.0%} confidence - NO rider alert, verify before dispatch",
                    "simulated": simulated}, "camera")
                result.update(incident_id=row["id"], action="incident_created")
            db.execute("UPDATE camera_events SET incident_id=? WHERE id=?", (result["incident_id"], eid))
        db.commit()
        return result

    @app.post("/api/camera/events")
    def api_camera_event():
        """Webhook for CCTV / ATMS / video-analytics systems. Header X-Camera-Key: <GH_CAMERA_KEY>.
        JSON: {camera_id | lat+lon, event_type, confidence 0-1, snapshot_jpeg_b64?, simulated?}"""
        key = app.config.get("CAMERA_KEY")
        if not key:
            return jsonify(error="camera API is switched off"), 503
        if not secrets.compare_digest(request.headers.get("X-Camera-Key", ""), key):
            return jsonify(error="bad or missing X-Camera-Key"), 401
        if rate_limited():
            return jsonify(error="too many requests"), 429
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            return jsonify(error="JSON body required"), 400
        etype = d.get("event_type")
        if etype not in cam.EVENT_TYPES:
            return jsonify(error="event_type must be one of " + ", ".join(cam.EVENT_TYPES)), 400
        conf = num(d.get("confidence"))
        if conf is None or not (0.0 <= conf <= 1.0):
            return jsonify(error="confidence must be a number between 0 and 1"), 400
        db = get_db()
        if d.get("camera_id") is not None:
            cid = num(d.get("camera_id"))
            camera = db.execute("SELECT * FROM cameras WHERE id=?", (int(cid) if cid is not None else -1,)).fetchone()
            if not camera:
                return jsonify(error="unknown camera_id (register it first)"), 404
        else:
            lat, lon = num(d.get("lat")), num(d.get("lon"))
            if lat is None or lon is None or not (6.0 <= lat <= 38.0 and 68.0 <= lon <= 98.0):
                return jsonify(error="give camera_id, or lat and lon inside India"), 400
            camera = {"id": 0, "name": text(d.get("camera_name")) or "mobile camera", "lat": lat, "lon": lon}
        jpeg = None
        if d.get("snapshot_jpeg_b64"):
            jpeg = cam.decode_jpeg(d["snapshot_jpeg_b64"])
            if jpeg is None:
                return jsonify(error="snapshot must be a JPEG of at most 150 KB"), 400
        res = ingest_camera_event(db, camera, etype, conf, jpeg, bool(d.get("simulated")), text(d.get("note"), 200))
        return jsonify(res), 201

    @app.get("/api/cameras")
    @dispatcher_required
    def api_cameras():
        db = get_db()
        rows = [dict(r) for r in db.execute("SELECT * FROM cameras ORDER BY id")]
        for r in rows:
            e = db.execute("SELECT event_type, confidence, created_at FROM camera_events WHERE camera_id=? "
                           "ORDER BY created_at DESC LIMIT 1", (r["id"],)).fetchone()
            r["last_event"] = dict(e) if e else None
        recent = [dict(r) for r in db.execute(
            "SELECT e.id, e.created_at, e.event_type, e.confidence, e.incident_id, e.simulated, c.name AS camera, "
            "(SELECT id FROM snapshots WHERE camera_event_id=e.id LIMIT 1) AS snapshot_id "
            "FROM camera_events e LEFT JOIN cameras c ON c.id=e.camera_id ORDER BY e.created_at DESC LIMIT 15")]
        return jsonify(cameras=rows, recent_events=recent, server_time=time.time())

    @app.post("/api/cameras")
    @dispatcher_required
    def api_camera_add():
        d = request.get_json(silent=True) or {}
        lat, lon = num(d.get("lat")), num(d.get("lon"))
        if lat is None or lon is None or not (6.0 <= lat <= 38.0 and 68.0 <= lon <= 98.0) or not text(d.get("name")):
            return jsonify(error="name, lat and lon (inside India) are required"), 400
        db = get_db()
        new_id = db.execute("SELECT COALESCE(MAX(id),0)+1 FROM cameras").fetchone()[0]
        db.execute("INSERT INTO cameras(id,name,lat,lon,heading,kind,source) VALUES (?,?,?,?,?,?,?)",
                   (new_id, text(d.get("name")), lat, lon, num(d.get("heading")) or 0.0,
                    text(d.get("kind"), 12) or "cctv", "added by dispatcher"))
        db.commit()
        return jsonify(dict(db.execute("SELECT * FROM cameras WHERE id=?", (new_id,)).fetchone())), 201

    @app.get("/api/snapshots/<int:sid>")
    @dispatcher_required
    def api_snapshot(sid):
        row = get_db().execute("SELECT jpeg FROM snapshots WHERE id=?", (sid,)).fetchone()
        if not row:
            abort(404)
        resp = app.response_class(row["jpeg"], mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "private, max-age=300"
        return resp

    @app.post("/api/demo/camera-event")
    @dispatcher_required
    def api_demo_camera_event():
        """Demo button: a SIMULATED camera event (labelled frame drawn by the server). Optionally next to an incident."""
        d = request.get_json(silent=True) or {}
        db = get_db()
        etype = d.get("event_type") if d.get("event_type") in cam.EVENT_TYPES else "collision"
        camera = None
        if d.get("near_incident_id"):
            inc = db.execute("SELECT lat, lon FROM incidents WHERE id=?", (d.get("near_incident_id"),)).fetchone()
            if inc and inc["lat"] is not None:
                camera = db.execute("SELECT *, ((lat-?)*(lat-?)+(lon-?)*(lon-?)) AS dd FROM cameras ORDER BY dd LIMIT 1",
                                    (inc["lat"], inc["lat"], inc["lon"], inc["lon"])).fetchone()
        if camera is None:
            cid = num(d.get("camera_id"))
            camera = (db.execute("SELECT * FROM cameras WHERE id=?", (int(cid),)).fetchone() if cid is not None else None) \
                or db.execute("SELECT * FROM cameras ORDER BY id LIMIT 1").fetchone()
        if camera is None:
            return jsonify(error="no cameras registered"), 404
        conf = 0.72 + secrets.randbelow(24) / 100.0
        try:
            frame = cam.demo_frame(etype, seed=int(time.time()))
        except ImportError:                                  # Pillow not installed: the demo event just has no picture
            frame = None
        return jsonify(ingest_camera_event(db, camera, etype, round(conf, 2), frame, True, "simulated demo event")), 201

    @app.get("/api/export/incidents.csv")
    @dispatcher_required
    def api_export_csv():
        """Operational data for review. Deliberately WITHOUT name, phone, blood group or contact."""
        db = get_db()
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["id", "created_utc", "source", "detector", "severity", "status", "simulated", "lat", "lon",
                    "peak_g", "speed_kmh", "seconds_to_dispatch", "eta_min", "seconds_to_close"])
        for r in db.execute("SELECT * FROM incidents ORDER BY id"):
            w.writerow([r["id"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["created_at"])), r["source"], r["detector"],
                        r["severity"], r["status"], r["simulated"],
                        None if r["lat"] is None else round(r["lat"], 4), None if r["lon"] is None else round(r["lon"], 4),
                        r["peak_g"], r["speed_kmh"],
                        round(r["dispatched_at"] - r["created_at"]) if r["dispatched_at"] else None, r["eta_min"],
                        round(r["closed_at"] - r["created_at"]) if r["closed_at"] else None])
        resp = app.response_class(out.getvalue(), mimetype="text/csv")
        resp.headers["Content-Disposition"] = "attachment; filename=raksharide_incidents.csv"
        return resp

    @app.get("/api/blackspots")
    @dispatcher_required
    def api_blackspots():
        """Crash clusters: real (non-simulated, non-false-alarm) incidents counted in ~550 m cells. Only cells with
        >= 2 incidents are returned, and only the count + cell centre, never individual records."""
        cells = defaultdict(int)
        for r in get_db().execute("SELECT lat, lon FROM incidents WHERE lat IS NOT NULL AND simulated=0 AND status<>'false_alarm'"):
            cells[(round(r["lat"] / 0.005), round(r["lon"] / 0.005))] += 1
        return jsonify(blackspots=[{"lat": k[0] * 0.005, "lon": k[1] * 0.005, "count": n}
                                   for k, n in sorted(cells.items(), key=lambda kv: -kv[1]) if n >= 2][:50])

    @app.post("/api/demo/reset")
    @dispatcher_required
    def api_reset():
        """Clear incidents and free ambulances so the demo can be re-run."""
        db = get_db()
        db.execute("DELETE FROM incidents")
        db.execute("DELETE FROM outbox")
        db.execute("DELETE FROM camera_events")
        db.execute("DELETE FROM snapshots")
        for t in ("safety_sessions", "safety_log", "device_commands"):
            db.execute(f"DELETE FROM {t}")
        db.execute("UPDATE vehicles SET ignition='ok'")
        db.execute("DELETE FROM ambulances")
        db.commit()
        with open(os.path.join(BASE, "data", "ambulances.csv"), newline="") as f:
            for r in csv.DictReader(f):
                db.execute("INSERT INTO ambulances VALUES (?,?,?,?,?,?)",
                           (int(r["id"]), r["callsign"], r["base"], float(r["lat"]),
                            float(r["lon"]), r["status"]))
        db.commit()
        return jsonify(ok=True)

    kit = {"get_db": get_db, "num": num, "rate_limited": rate_limited, "create_incident": create_incident,
           "notify": notify, "dispatcher_required": dispatcher_required, "base_url": base_url,
           "checkin": extras.make_checkin}
    riderkit.register(app, kit)
    extras.register(app, kit)
    rk["sweep"] = kit["sweep"]
    return app


app = create_app()

if __name__ == "__main__":
    # host 0.0.0.0 so a phone on the same Wi-Fi can reach it (sensors need HTTPS - see README)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=bool(os.environ.get("GH_DEBUG")))
