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


def test_sketch_type_checks_against_stub_headers():
    """Compile-time sanity only (fake Arduino headers). Not a hardware test."""
    import shutil
    import subprocess
    if shutil.which("g++") is None:
        import pytest
        pytest.skip("g++ not installed")
    p = subprocess.run(["sh", os.path.join(ROOT, "hardware", "test", "check_sketch.sh")], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
