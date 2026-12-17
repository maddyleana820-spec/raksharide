"""Extra features added on top of the core flow.

1. Contact check-in link  - the emergency contact gets a private link and answers "I reached them" / "I can't reach them".
                            The answer lands in the control room's incident view.
2. Incident timeline      - every step of one incident in order, as JSON and as a printable report (/incident/<id>/report).
Everything here is read/write on the same SQLite file; nothing leaves the machine (SMS is still the simulated outbox).
"""
import secrets
import time

from flask import abort, jsonify, render_template, request

SCHEMA = """
CREATE TABLE IF NOT EXISTS contact_checkins(
  id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id INTEGER, token TEXT UNIQUE, contact_name TEXT, contact_phone TEXT,
  created_at REAL, response TEXT, responded_at REAL, note TEXT);
CREATE INDEX IF NOT EXISTS contact_checkins_i ON contact_checkins(incident_id);
"""
ANSWERS = {"reached": "Reached the rider - they are safe", "cannot_reach": "Cannot reach the rider", "on_way": "On the way to the rider"}


def make_checkin(db, incident_id, name, phone):
    """One unguessable token per contact per incident (calling twice returns the same token)."""
    row = db.execute("SELECT token FROM contact_checkins WHERE incident_id=? AND contact_phone=?", (incident_id, phone)).fetchone()
    if row:
        return row["token"]
    tok = secrets.token_urlsafe(12)
    db.execute("INSERT INTO contact_checkins(incident_id,token,contact_name,contact_phone,created_at) VALUES (?,?,?,?,?)",
               (incident_id, tok, name, phone, time.time()))
    return tok


def checkins_for(db, incident_id):
    return [{"contact_name": r["contact_name"], "contact_phone": r["contact_phone"], "response": r["response"],
             "label": ANSWERS.get(r["response"]), "responded_at": r["responded_at"], "created_at": r["created_at"]}
            for r in db.execute("SELECT * FROM contact_checkins WHERE incident_id=? ORDER BY id", (incident_id,))]


def timeline(db, inc):
    """Merge every timestamped thing we know about an incident into one ordered list."""
    ev = [{"ts": inc["created_at"], "kind": "incident", "text": f"Incident opened (source: {inc['source']}, severity: {inc['severity']})"}]
    for k, label in (("dispatched_at", "Ambulance dispatched"), ("on_scene_at", "Ambulance on scene"),
                     ("transporting_at", "Transporting to hospital"), ("closed_at", "Case closed")):
        if inc[k]:
            ev.append({"ts": inc[k], "kind": "status", "text": label})
    for r in db.execute("SELECT to_number, body, created_at FROM outbox WHERE incident_id=?", (inc["id"],)):
        ev.append({"ts": r["created_at"], "kind": "notify", "text": f"Message to {r['to_number']} (simulated): {r['body']}"})
    sess = db.execute("SELECT id FROM safety_sessions WHERE incident_id=?", (inc["id"],)).fetchone()
    if sess:
        for r in db.execute("SELECT ts,event,detail FROM safety_log WHERE session_id=?", (sess["id"],)):
            ev.append({"ts": r["ts"], "kind": "safety", "text": f"Safety timer: {r['event']}" + (f" - {r['detail']}" if r["detail"] else "")})
    for c in db.execute("SELECT * FROM contact_checkins WHERE incident_id=? AND response IS NOT NULL", (inc["id"],)):
        ev.append({"ts": c["responded_at"], "kind": "checkin", "text": f"{c['contact_name'] or c['contact_phone']}: {ANSWERS.get(c['response'], c['response'])}"})
    ev.sort(key=lambda e: e["ts"])
    t0 = inc["created_at"]
    for e in ev:
        e["t_plus_s"] = round(e["ts"] - t0)
    return ev


def register(app, ctx):
    get_db, dispatcher_required = ctx["get_db"], ctx["dispatcher_required"]

    @app.route("/ok/<token>", methods=["GET", "POST"])
    def contact_checkin(token):
        db = get_db()
        row = db.execute("SELECT * FROM contact_checkins WHERE token=?", (token,)).fetchone()
        if not row:
            abort(404)
        if request.method == "POST":
            ans = request.form.get("answer", "")
            if ans not in ANSWERS:
                abort(400)
            db.execute("UPDATE contact_checkins SET response=?, responded_at=?, note=? WHERE id=?",
                       (ans, time.time(), (request.form.get("note") or "")[:200], row["id"]))
            db.commit()
            row = db.execute("SELECT * FROM contact_checkins WHERE id=?", (row["id"],)).fetchone()
        inc = db.execute("SELECT status, client_id, name FROM incidents WHERE id=?", (row["incident_id"],)).fetchone()
        return render_template("checkin.html", row=row, inc=inc, answers=ANSWERS)

    @app.get("/api/incidents/<int:iid>/timeline")
    @dispatcher_required
    def incident_timeline(iid):
        inc = get_db().execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        if not inc:
            abort(404)
        return jsonify(incident_id=iid, events=timeline(get_db(), inc), checkins=checkins_for(get_db(), iid))

    @app.get("/incident/<int:iid>/report")
    @dispatcher_required
    def incident_report(iid):
        db = get_db()
        inc = db.execute("SELECT * FROM incidents WHERE id=?", (iid,)).fetchone()
        if not inc:
            abort(404)
        amb = db.execute("SELECT callsign FROM ambulances WHERE id=?", (inc["ambulance_id"],)).fetchone() if inc["ambulance_id"] else None
        hosp = db.execute("SELECT name FROM hospitals WHERE id=?", (inc["hospital_id"],)).fetchone() if inc["hospital_id"] else None
        return render_template("incident_report.html", inc=inc, events=timeline(db, inc), checkins=checkins_for(db, iid),
                               amb=amb["callsign"] if amb else None, hosp=hosp["name"] if hosp else None,
                               to_dispatch=round(inc["dispatched_at"] - inc["created_at"]) if inc["dispatched_at"] else None,
                               generated=time.time())
