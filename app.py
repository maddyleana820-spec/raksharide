"""GoldenHour - crash alert + ambulance dispatch for rural roads.

Run:   python app.py            (dev, http://127.0.0.1:5000)
Prod:  gunicorn -w 1 --threads 4 app:app

Environment variables:
  GH_PIN         dispatcher PIN            (default 1234 - CHANGE IT when deploying)
  GH_SECRET      Flask session secret      (set it; otherwise random per start)
  GH_DB          SQLite file path          (default ./goldenhour.db)
  GH_SMS_NUMBER  control-room SMS number shown on the rider page
"""
import csv
import hashlib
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
                   send_from_directory, session, url_for)

import ranking

BASE = os.path.dirname(os.path.abspath(__file__))
OPEN_STATUSES = ("new", "dispatched", "on_scene", "transporting")
SEVERITIES = ("moderate", "major", "critical")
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
  severity TEXT, confidence TEXT, source TEXT, simulated INTEGER DEFAULT 0,
  name TEXT, phone TEXT, blood_group TEXT, contact TEXT, note TEXT,
  status TEXT DEFAULT 'new', ambulance_id INTEGER, hospital_id INTEGER, eta_min REAL,
  dispatched_at REAL, on_scene_at REAL, transporting_at REAL, closed_at REAL);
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
        MAX_CONTENT_LENGTH=64 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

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

    def hospitals_list(db):
        return [dict(r) for r in db.execute("SELECT * FROM hospitals")]

    def ambulances_list(db):
        return [dict(r) for r in db.execute("SELECT * FROM ambulances")]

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
        cur = db.execute(
            "INSERT INTO incidents(client_id,created_at,lat,lon,accuracy_m,speed_kmh,peak_g,severity,"
            "confidence,source,simulated,name,phone,blood_group,contact,note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (client_id, time.time(), lat, lon, num(d.get("accuracy_m")), speed, peak, sev,
             text(d.get("confidence"), 10) or "high", source, 1 if d.get("simulated") else 0,
             text(d.get("name")), text(d.get("phone"), 20), text(d.get("blood_group"), 5),
             text(d.get("contact"), 20), text(d.get("note"), 200)))
        row = db.execute("SELECT * FROM incidents WHERE id=?", (cur.lastrowid,)).fetchone()
        if row["contact"]:
            where = f"{lat:.5f},{lon:.5f}" if lat is not None else "unknown location"
            notify(db, row["id"], row["contact"],
                   f"GoldenHour: possible crash involving {row['name'] or 'your contact'} at {where}. "
                   f"Control room has been alerted.")
        db.commit()
        return row, True

    # ------------------------------------------------------------ pages
    @app.get("/")
    def home():
        return render_template("home.html")

    @app.get("/rider")
    def rider():
        return render_template("rider.html", sms_number=app.config["CONTROL_ROOM_SMS"])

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
            row, created = create_incident(db, d, "demo" if d.get("simulated") else "app")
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

    @app.post("/api/demo/reset")
    @dispatcher_required
    def api_reset():
        """Clear incidents and free ambulances so the demo can be re-run."""
        db = get_db()
        db.execute("DELETE FROM incidents")
        db.execute("DELETE FROM outbox")
        db.execute("DELETE FROM ambulances")
        db.commit()
        with open(os.path.join(BASE, "data", "ambulances.csv"), newline="") as f:
            for r in csv.DictReader(f):
                db.execute("INSERT INTO ambulances VALUES (?,?,?,?,?,?)",
                           (int(r["id"]), r["callsign"], r["base"], float(r["lat"]),
                            float(r["lon"]), r["status"]))
        db.commit()
        return jsonify(ok=True)

    return app


app = create_app()

if __name__ == "__main__":
    # host 0.0.0.0 so a phone on the same Wi-Fi can reach it (sensors need HTTPS - see README)
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=bool(os.environ.get("GH_DEBUG")))
