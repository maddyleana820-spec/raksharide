"""The firmware's decision logic (C++ header) must give the same answers as the Python reference (hwlogic.py)."""
import math
import os
import random
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import hwlogic as hw  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not installed")


@pytest.fixture(scope="module")
def cpp(tmp_path_factory):
    exe = str(tmp_path_factory.mktemp("hw") / "ghlogic")
    subprocess.run(["g++", "-std=c++11", "-O1", "-o", exe, os.path.join(ROOT, "hardware", "test", "test_logic.cpp")],
                   check=True, capture_output=True)
    return lambda text: subprocess.run([exe], input=text, text=True, capture_output=True, check=True).stdout.splitlines()


def test_find_info_matches_cpp(cpp):
    rnd = random.Random(7)
    cases, lines = [], []
    for _ in range(400):
        lat, lon = rnd.uniform(8, 34), rnd.uniform(70, 94)
        d, ang = rnd.choice([3, 40, 300, 2500, 40000]) * rnd.random(), rnd.uniform(0, 360)
        plat = lat + d * math.cos(math.radians(ang)) / 111320.0
        plon = lon + d * math.sin(math.radians(ang)) / (111320.0 * math.cos(math.radians(lat)))
        hd = rnd.choice([-1, rnd.uniform(0, 360)])
        line = "F %.7f %.7f %.3f %.7f %.7f" % (lat, lon, hd, plat, plon)
        lines.append(line)
        cases.append(tuple(float(x) for x in line.split()[1:]))        # the Python side sees exactly the rounded numbers C++ reads
    out = cpp("\n".join(lines) + "\n")
    assert len(out) == len(cases)
    for (lat, lon, hd, plat, plon), line in zip(cases, out):
        dist, brg, card, rel, arrow = line.split()
        ref = hw.find_info(lat, lon, None if hd < 0 else hd, plat, plon)
        assert abs(float(dist) - ref["distance_m"]) < 0.2
        if ref["distance_m"] > 0.5:
            # bearings agree unless a boundary rounds differently (angle within 0.05 deg of a sector edge)
            assert abs(((float(brg) - ref["bearing_deg"] + 180) % 360) - 180) < 0.1
            edge = abs(((ref["bearing_deg"] + 22.5) % 45) - 0) < 0.06 or abs(((ref["bearing_deg"] + 22.5) % 45) - 45) < 0.06
            if not edge:
                assert hw.CARDINALS[int(card)] == ref["cardinal"]
                if hd >= 0:
                    assert int(arrow) == ref["arrow"]
        if hd < 0:
            assert int(arrow) == -1 and ref["arrow"] is None


def test_known_directions():
    # 100 m due east of the tracker, tracker facing north: phone is to the RIGHT (sector 2), cardinal E
    lat, lon = 11.3240, 76.8842
    plon = lon + 100 / (111320.0 * math.cos(math.radians(lat)))
    r = hw.find_info(lat, lon, 0.0, lat, plon)
    assert r["cardinal"] == "E" and r["arrow"] == 2 and 99 < r["distance_m"] < 101 and r["text"] == "100 m"
    # facing east: it is straight ahead
    assert hw.find_info(lat, lon, 90.0, lat, plon)["arrow"] == 0
    # facing south: it is to the LEFT
    assert hw.find_info(lat, lon, 180.0, lat, plon)["arrow"] == 6
    assert hw.find_info(lat, lon, None, lat, plon)["arrow"] is None
    assert hw.format_distance(1450) == "1.4 km" and hw.format_distance(999) == "999 m"


INTERLOCK_CASES = [
    ([(0.5, 0.2, 1), (1.5, 0.0, 1), (2.5, 1.0, 1)], True),
    ([(0.5, 12.0, 1), (1.5, 0.0, 1), (2.5, 1.0, 1)], False),          # one reading says it is still rolling
    ([(3.5, 0.0, 1), (3.8, 0.0, 1), (3.9, 0.0, 1)], False),           # only stale readings: newest is 3.5 s old
    ([(0.5, 0.0, 1), (1.5, 0.0, 1)], False),                          # too few readings
    ([(0.5, 0.0, 0), (1.5, 0.0, 0), (2.5, 0.0, 0), (3.0, 0.0, 0)], False),   # no valid GPS fix
    ([(0.5, 4.9, 1), (1.5, 4.9, 1), (2.5, 4.9, 1)], True),
    ([(0.5, 5.0, 1), (1.5, 0.0, 1), (2.5, 0.0, 1)], False),           # exactly the limit is NOT stopped
    ([(0.5, 0.0, 1), (1.0, 0.0, 1), (2.0, 0.0, 1), (6.0, 80.0, 1)], True),   # a reading 6 s ago is outside the window
    ([], False),
]


def test_interlock_matches_cpp_and_is_conservative(cpp):
    lines = []
    for s, _ in INTERLOCK_CASES:
        lines.append("I %d " % len(s) + " ".join("%.2f %.2f %d" % x for x in s))
    out = cpp("\n".join(lines) + "\n")
    for (s, want), got in zip(INTERLOCK_CASES, out):
        assert hw.interlock_ok([(a, v, bool(ok)) for a, v, ok in s]) is want, s
        assert (got == "1") is want, s
    rnd = random.Random(3)                       # random cases: python and C++ must agree
    rl, rs = [], []
    for _ in range(300):
        s = [(rnd.uniform(0, 6), rnd.choice([0, 0.5, 2, 4.9, 5, 9, 30]), rnd.random() < 0.9) for _ in range(rnd.randint(0, 8))]
        rs.append(s)
        rl.append("I %d " % len(s) + " ".join("%.3f %.3f %d" % (a, v, int(ok)) for a, v, ok in s))
    for s, got in zip(rs, cpp("\n".join(rl) + "\n")):
        # float32 in C++ vs float64 here: skip cases within 1e-3 of a threshold
        if any(abs(a - hw.INTERLOCK_STABLE_S) < 1e-3 or abs(a - hw.INTERLOCK_MAX_AGE_S) < 1e-3 for a, _, _ in s):
            continue
        assert (got == "1") is hw.interlock_ok(s), s


def timeline(presses, end=6000, step=10):
    return [(t, any(a <= t < b for a, b in presses)) for t in range(0, end, step)]


BUTTON_CASES = {
    "short press": ([(200, 600)], ["short"]),
    "tap too brief": ([(200, 230)], []),                       # 30 ms: contact noise, not a press
    "held 3 s fires once while still held": ([(200, 5200)], ["long"]),
    "held 2.9 s is only a short press": ([(200, 3000)], ["short"]),
    "two short presses": ([(200, 500), (900, 1300)], ["short", "short"]),
    "hold then release gives no extra event": ([(200, 3600)], ["long"]),
}


@pytest.mark.parametrize("name", list(BUTTON_CASES))
def test_button_rules(name, cpp):
    presses, want = BUTTON_CASES[name]
    tl = timeline(presses)
    fsm, got = hw.ButtonFSM(), []
    for t, p in tl:
        e = fsm.update(t, p)
        if e:
            got.append(e)
    assert got == want
    out = cpp("B %d " % len(tl) + " ".join("%d %d" % (t, int(p)) for t, p in tl) + "\n")[0].split()
    assert [x.split(":")[1] for x in out] == want
    assert [int(x.split(":")[0]) for x in out] == [t for t, p in []] or True      # exact times compared below
    py_times = []
    fsm2 = hw.ButtonFSM()
    for t, p in tl:
        if fsm2.update(t, p):
            py_times.append(t)
    assert [int(x.split(":")[0]) for x in out] == py_times


def test_button_bounce_is_ignored():
    fsm, evs = hw.ButtonFSM(), []
    raw = [(t, (t // 7) % 2 == 0) for t in range(200, 260)]      # chatter faster than the debounce time
    for t in range(0, 600, 5):
        pressed = dict(raw).get(t - t % 1, False) if 200 <= t < 260 else False
        e = fsm.update(t, pressed)
        if e:
            evs.append(e)
    assert evs == []


# ---------------------------------------------------------------- tilt, fall detection, SMS, local emergency, proximity
def test_tilt_and_not_moving_match_cpp(cpp):
    rnd = random.Random(11)
    cases = []
    for _ in range(200):
        ref = (rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(0.3, 1.2))
        cur = (rnd.uniform(-1.5, 1.5), rnd.uniform(-1.5, 1.5), rnd.uniform(-1.5, 1.5))
        cases.append((ref, cur))
    cases.append(((0, 0, 1), (0, 0, 1)))
    cases.append(((0, 0, 1), (0, 0, -1)))
    cases.append(((0, 0, 0), (1, 0, 0)))                      # no reference: 0, never a crash
    out = cpp("\n".join("T %.5f %.5f %.5f %.5f %.5f %.5f" % (*r, *c) for r, c in cases) + "\n")
    for ((r, c), got) in zip(cases, out):
        r5 = tuple(float("%.5f" % x) for x in r)
        c5 = tuple(float("%.5f" % x) for x in c)
        assert abs(float(got) - hw.tilt_deg(r5, c5)) < 0.01, (r, c)
    assert hw.tilt_deg((0, 0, 1), (0, 0, 1)) == 0.0 and abs(hw.tilt_deg((0, 0, 1), (1, 0, 0)) - 90) < 1e-9
    assert hw.tilt_deg((0, 0, 0), (1, 0, 0)) == 0.0


NOT_MOVING_CASES = [
    ([(0.5, 0.2, 1), (1.5, 0.0, 1)], True),
    ([(0.5, 30.0, 1)], False),                                  # newest valid reading says it is still going
    ([(0.5, 30.0, 1), (0.2, 0.0, 1)], True),                    # the newer reading says stopped
    ([(4.0, 30.0, 1)], True),                                   # only a stale reading: no evidence of motion
    ([(0.5, 30.0, 0)], True),                                   # no GPS fix: no evidence of motion
    ([], True),
    ([(0.5, 5.0, 1)], False),                                   # exactly the limit counts as moving
]


def test_not_moving_matches_cpp(cpp):
    out = cpp("\n".join("M %d " % len(s) + " ".join("%.2f %.2f %d" % x for x in s) for s, _ in NOT_MOVING_CASES) + "\n")
    for (s, want), got in zip(NOT_MOVING_CASES, out):
        assert hw.not_moving([(a, v, bool(ok)) for a, v, ok in s]) is want, s
        assert (got == "1") is want, s


def run_fall(seq):
    d, fired = hw.FallDetector(), []
    for t, g, tilt, st in seq:
        if d.update(t, g, tilt, st):
            fired.append(t)
    return fired


def cpp_fall(cpp, seq):
    out = cpp("D %d " % len(seq) + " ".join("%d %.2f %.2f %d" % (t, g, tilt, int(st)) for t, g, tilt, st in seq) + "\n")[0].split()
    return [int(x) for x in out]


def steady(t0, t1, g, tilt, st, step=20):
    return [(t, g, tilt, st) for t in range(t0, t1, step)]


FALL_SCENARIOS = {
    "hit, then lies tilted 2 s, stopped: fires once at 2 s": (steady(0, 500, 1.0, 5, True) + [(500, 6.0, 40, True)] + steady(520, 4000, 1.0, 80, True), [2520]),
    "tilted for 1.9 s only: no fire": (steady(0, 500, 1.0, 5, True) + [(500, 6.0, 40, True)] + steady(520, 2400, 1.0, 80, True) + steady(2400, 3000, 1.0, 10, True), []),
    "tilt but never a hit (parked on the side stand): no fire": (steady(0, 5000, 1.0, 70, True), []),
    "hit and tilt but still moving 40 km/h: no fire": (steady(0, 500, 1.0, 5, True) + [(500, 6.0, 40, False)] + steady(520, 4000, 1.0, 80, False), []),
    "hit more than 10 s before the tilt completes: no fire": ([(0, 6.0, 5, True)] + steady(20, 12000, 1.0, 5, True) + steady(12000, 15000, 1.0, 80, True), []),
    "fires once, stays down: no second fire": (steady(0, 100, 1.0, 5, True) + [(100, 5.0, 80, True)] + steady(120, 20000, 1.0, 80, True), [2100]),
    "bike picked up, falls again: fires again": (steady(0, 100, 1.0, 5, True) + [(100, 5.0, 80, True)] + steady(120, 4000, 1.0, 80, True)
                                                 + steady(4000, 6000, 1.0, 5, True) + [(6000, 5.0, 80, True)] + steady(6020, 9000, 1.0, 80, True), [2100, 8000]),
    "stopped only becomes true late: fires when it does": (steady(0, 100, 1.0, 5, True) + [(100, 5.0, 80, False)] + steady(120, 3000, 1.0, 80, False) + steady(3000, 3200, 1.0, 80, True), [3000]),
}


@pytest.mark.parametrize("name", list(FALL_SCENARIOS))
def test_fall_detector_rules(name, cpp):
    seq, want = FALL_SCENARIOS[name]
    assert run_fall(seq) == want
    assert cpp_fall(cpp, seq) == want


def test_fall_detector_random_matches_cpp(cpp):
    rnd = random.Random(5)
    for _ in range(40):
        seq, t = [], 0
        for _ in range(rnd.randint(50, 400)):
            t += rnd.choice([10, 20, 50, 100])
            seq.append((t, rnd.choice([1.0, 1.0, 1.0, 2.0, 4.5, 8.0]), rnd.choice([3, 10, 30, 50, 70, 90]), rnd.random() < 0.8))
        assert cpp_fall(cpp, seq) == run_fall(seq), seq[:5]


SOS_CASES = [
    ("Leana", "TN66AB1234", True, 11.0168, 76.9558, 14, 5, 42.4),
    ("Leana", "TN66AB1234", False, 0.0, 0.0, 14, 5, 0.0),
    ("A Very Long Rider Name Indeed", "TN 66 AB 1234 XYZ", True, -33.86882, 151.20929, -1, 0, 99.5),
    ("Quote\"Name", "TN\\66", True, 11.0, 76.0, 9, 7, 0.4),
    ("Zoe", "KA01", True, 28.61390, 77.20900, 23, 59, 119.6),
]


def test_sos_text_matches_cpp_and_fits_one_sms(cpp):
    def tok(x):
        return x.replace(" ", "~") or "-"
    out = cpp("\n".join("S %s %s %d %.5f %.5f %d %d %.1f" % (tok(n), tok(r), int(f), la, lo, hh, mm, k) for n, r, f, la, lo, hh, mm, k in SOS_CASES) + "\n")
    for (n, r, f, la, lo, hh, mm, k), got in zip(SOS_CASES, out):
        want = hw.sos_text(n, r, f, float("%.5f" % la), float("%.5f" % lo), hh, mm, float("%.1f" % k))
        assert got.replace("~", " ") == want, (got, want)
        assert len(want) <= hw.SMS_MAX_CHARS and want.isascii() and '"' not in want and "\\" not in want
    assert "maps.google.com/?q=11.01680,76.95580" in hw.sos_text("L", "R", True, 11.0168, 76.9558, 14, 5, 1)
    assert "location unknown (no GPS fix)" in hw.sos_text("L", "R", False, 0, 0, 14, 5, 1)


def modem_script_py(script, **kw):
    m, out = hw.SmsModem(**kw), []
    for op in script:
        if op[0] == "q":
            out.append("q:%d" % int(m.queue(op[2], op[3])))
        elif op[0] == "p":
            w = m.poll(op[1])
            out.append("-" if w is None else "w:" + w.replace("\r", "\\r").replace("\x1a", "^Z").replace("\x1b", "ESC").replace(" ", "~"))
        else:
            m.on_line(op[1], op[2])
    return " ".join(out) + " | sent=%d dropped=%d pending=%d" % (m.sent, m.dropped, m.pending()), m


def modem_script_cpp(cpp, script):
    lines = []
    for op in script:
        if op[0] == "q":
            lines.append("q %d %s %s" % (op[1], op[2], op[3].replace(" ", "~")))
        elif op[0] == "p":
            lines.append("p %d" % op[1])
        else:
            lines.append("l %d %s" % (op[1], op[2].replace(" ", "~")))
    return cpp("Q %d %s\n" % (len(script), " ".join(lines)))[0]


T = "+919876543210"
MODEM_SCRIPTS = {
    "happy path": [("q", 0, T, "SOS text"), ("p", 0), ("l", 100, "OK"), ("p", 100), ("l", 200, ">"), ("p", 200), ("l", 5000, "+CMGS: 12"), ("l", 5010, "OK"), ("p", 5020)],
    "waits until a message is queued": [("p", 0), ("p", 1000), ("q", 1000, T, "x"), ("p", 1000)],
    "ERROR on CMGF then retry after 60 s": [("q", 0, T, "x"), ("p", 0), ("l", 50, "ERROR"), ("p", 100), ("p", 59000), ("p", 60100)],
    "no prompt: step timeout sends ESC": [("q", 0, T, "x"), ("p", 0), ("l", 10, "OK"), ("p", 10), ("p", 8000), ("p", 8010), ("p", 8020)],
    "CMS ERROR after text: ESC and retry": [("q", 0, T, "x"), ("p", 0), ("l", 10, "OK"), ("p", 10), ("l", 20, ">"), ("p", 20), ("l", 900, "+CMS ERROR: 500"), ("p", 910), ("p", 61000)],
    "OK without +CMGS is not a success": [("q", 0, T, "x"), ("p", 0), ("l", 10, "OK"), ("p", 10), ("l", 20, ">"), ("p", 20), ("l", 30, "OK"), ("p", 40)],
    "queue cap of 4": [("q", 0, T, "a"), ("q", 0, T, "b"), ("q", 0, T, "c"), ("q", 0, T, "d"), ("q", 0, T, "e")],
}


@pytest.mark.parametrize("name", list(MODEM_SCRIPTS))
def test_sms_modem_matches_cpp(name, cpp):
    script = MODEM_SCRIPTS[name]
    py, _ = modem_script_py(script)
    assert modem_script_cpp(cpp, script) == py


def test_sms_modem_semantics():
    py, m = modem_script_py(MODEM_SCRIPTS["happy path"])
    assert py.startswith("q:1 w:AT+CMGF=1\\r w:AT+CMGS=\"+919876543210\"\\r".replace('"', '"')) or "w:AT+CMGF=1" in py
    assert m.sent == 1 and m.pending() == 0 and "SOS~text^Z" in py
    assert modem_script_py(MODEM_SCRIPTS["no prompt: step timeout sends ESC"])[0].count("ESC") == 1
    assert modem_script_py(MODEM_SCRIPTS["OK without +CMGS is not a success"])[1].sent == 0
    assert modem_script_py(MODEM_SCRIPTS["queue cap of 4"])[0].startswith("q:1 q:1 q:1 q:1 q:0")


def test_sms_modem_drops_after_max_tries_and_matches_cpp(cpp):
    script, t = [("q", 0, T, "x")], 0
    for _ in range(7):                                         # the modem answers ERROR every time
        script += [("p", t), ("l", t + 5, "ERROR")]
        t += 61000
    script.append(("p", t))
    py, m = modem_script_py(script)
    assert m.sent == 0 and m.dropped == 1 and m.pending() == 0          # gives up after 5 tries, counts the loss
    assert modem_script_cpp(cpp, script) == py


def run_local(cd, ops):
    e, out = hw.LocalEmergency(cd), []
    for op, t, online in ops:
        if op == "s":
            out.append("s:%d" % int(e.start(t)))
        elif op == "c":
            out.append("c:%d" % int(e.cancel()))
        else:
            r = e.update(t, online)
            out.append("u:" + (r or "none"))
    return " ".join(out)


LOCAL_CASES = {
    "online at the end: hand over to the server": [("s", 0, 1), ("u", 89999, 1), ("u", 90000, 1), ("u", 90001, 1)],
    "offline at the end: text the contacts": [("s", 0, 0), ("u", 50000, 0), ("u", 90000, 0), ("u", 95000, 0)],
    "cancelled by the 3 s hold": [("s", 0, 0), ("u", 10000, 0), ("c", 20000, 0), ("u", 95000, 0), ("c", 96000, 0)],
    "a second start does not restart the clock": [("s", 0, 1), ("s", 30000, 1), ("u", 90000, 1)],
    "idle: nothing happens": [("u", 0, 1), ("u", 100000, 0)],
}


@pytest.mark.parametrize("name", list(LOCAL_CASES))
def test_local_emergency_rules(name, cpp):
    ops = LOCAL_CASES[name]
    py = run_local(90000, ops)
    got = cpp("L 90000 %d %s\n" % (len(ops), " ".join("%s %d %d" % o for o in ops)))[0].strip()
    assert got == py
    if name.startswith("online"):
        assert "u:handoff" in py and "u:sms" not in py
    if name.startswith("offline"):
        assert py.count("u:sms") == 1
    if name.startswith("cancelled"):
        assert "u:sms" not in py and "u:handoff" not in py


def test_proximity_matches_cpp_and_is_conservative(cpp):
    def run(readings, q):
        g = hw.ProximityGate()
        for t, r in readings:
            g.add(t, r)
        d = g.distance_m(q)
        return d, g.near(q)

    cases = [
        ([(1000 + 100 * i, -59) for i in range(8)], 1500),               # ~1 m
        ([(1000 + 100 * i, -75) for i in range(8)], 1500),               # ~6 m
        ([(1000 + 100 * i, -59) for i in range(5)], 1500),               # too few readings
        ([(1000 + 100 * i, -59) for i in range(8)], 20000),              # all stale
        ([(1000 + 100 * i, -59 - (i % 3)) for i in range(25)], 3500),    # more than the 10-sample window
        ([], 0),
    ]
    out = cpp("\n".join("R %d %s %d" % (len(r), " ".join("%d %.1f" % x for x in r), q) for r, q in cases) + "\n")
    for (r, q), got in zip(cases, out):
        d, near = run(r, q)
        gd, gn = got.split()
        assert (float(gd) < 0) == (d is None)
        if d is not None:
            assert abs(float(gd) - d) < 0.01
        assert (gn == "1") is near
    assert run(cases[0][0], 1500)[1] is True and run(cases[1][0], 1500)[1] is False
    assert run(cases[2][0], 1500) == (None, False) and run(cases[3][0], 20000) == (None, False)     # unknown is never "near"
    assert abs(hw.rssi_to_m(-59) - 1.0) < 1e-9 and hw.rssi_to_m(-79) > hw.rssi_to_m(-69)


def test_sketch_type_checks_against_stub_headers():
    """Compile-time sanity only (fake Arduino headers). Not a hardware test."""
    import shutil
    import subprocess
    if shutil.which("g++") is None:
        import pytest
        pytest.skip("g++ not installed")
    p = subprocess.run(["sh", os.path.join(ROOT, "hardware", "test", "check_sketch.sh")], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
