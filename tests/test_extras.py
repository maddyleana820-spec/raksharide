"""Contact check-in link, incident timeline/report."""
from conftest import db_of, expire, login_dispatcher, make_rider


def escalated(app):
    c, _ = make_rider(app)
    s = c.post("/api/safety/trigger", json={"trigger": "phone_drop", "lat": 11.324, "lon": 76.884}).json
    expire(app, s["id"])
    c.get("/api/safety/active")                      # sweep runs on request
    d = login_dispatcher(app)
    inc = d.get("/api/incidents").json
    inc = inc["incidents"] if isinstance(inc, dict) else inc
    assert inc, "incident should exist after escalation"
    return c, d, inc[0]


def tokens(app):
    con = db_of(app)
    return [r["token"] for r in con.execute("SELECT token FROM contact_checkins ORDER BY id")]


def test_escalation_creates_one_checkin_link_per_contact(app):
    c, d, inc = escalated(app)
    t = tokens(app)
    assert len(t) == 2 and len(set(t)) == 2
    assert any("/ok/" + t[0] in n["body"] for n in inc["notifications"])
    assert [x["response"] for x in inc["checkins"]] == [None, None]


def test_contact_answer_reaches_control_room_and_can_change(app):
    c, d, inc = escalated(app)
    anon = app.test_client()                          # the contact is not logged in
    t = tokens(app)[0]
    assert anon.get("/ok/" + t).status_code == 200
    r = anon.post("/ok/" + t, data={"answer": "cannot_reach"})
    assert r.status_code == 200 and b"Cannot reach the rider" in r.data
    again = d.get("/api/incidents").json
    again = again["incidents"] if isinstance(again, dict) else again
    assert again[0]["checkins"][0]["response"] == "cannot_reach"
    anon.post("/ok/" + t, data={"answer": "reached"})
    after = d.get("/api/incidents").json
    after = after["incidents"] if isinstance(after, dict) else after
    assert after[0]["checkins"][0]["response"] == "reached"


def test_bad_token_and_bad_answer(app):
    c, d, inc = escalated(app)
    anon = app.test_client()
    assert anon.get("/ok/nope").status_code == 404
    assert anon.post("/ok/" + tokens(app)[0], data={"answer": "hack"}).status_code == 400


def test_timeline_and_report_are_dispatcher_only_and_ordered(app):
    c, d, inc = escalated(app)
    anon = app.test_client()
    assert anon.get(f"/api/incidents/{inc['id']}/timeline").status_code in (302, 401, 403)
    assert anon.get(f"/incident/{inc['id']}/report").status_code in (302, 401, 403)
    anon2 = app.test_client()
    anon2.post("/ok/" + tokens(app)[0], data={"answer": "on_way"})
    tl = d.get(f"/api/incidents/{inc['id']}/timeline").json
    ts = [e["ts"] for e in tl["events"]]
    assert ts == sorted(ts) and tl["events"][0]["t_plus_s"] == 0
    kinds = {e["kind"] for e in tl["events"]}
    assert {"incident", "notify", "checkin"} <= kinds
    page = d.get(f"/incident/{inc['id']}/report")
    assert page.status_code == 200 and b"Timeline" in page.data and b"On the way" in page.data
    assert d.get("/incident/9999/report").status_code == 404


def test_tamil_table_covers_every_english_string_used_by_the_safety_screen(app):
    import re
    root = __import__("os").path.dirname(__import__("os").path.dirname(__file__))
    i18n = open(root + "/static/i18n.js", encoding="utf-8").read()
    keys = set(re.findall(r"^\s*'((?:[^'\\]|\\.)+)':\s*'", i18n, re.M))
    safety = open(root + "/static/safety.js", encoding="utf-8").read()
    used = set(re.findall(r"T\('((?:[^'\\]|\\.)+)'\)", safety))
    titles = re.search(r"var TITLES = \{(.*?)\};", safety).group(1)
    used |= set(re.findall(r":\s*'([^']+)'", titles))
    assert used, "no translatable strings found"
    assert not (used - keys), "missing Tamil for: %s" % sorted(used - keys)
    c, _ = make_rider(app)
    page = c.get("/rider").get_data(as_text=True)
    assert "i18n.js" in page and 'id="langBtn"' in page
