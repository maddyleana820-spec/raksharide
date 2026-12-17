"""Software stand-in for the RakshaRide handlebar tracker.

It runs the SAME decision logic as the firmware (hwlogic.py is the reference that hardware/firmware/.../gh_logic.h is tested
against): button debounce, short press vs 3 s hold, and the stationary interlock before the relay is allowed to cut the ignition.
It talks to the real server API, so you can demo the whole chain without a soldering iron.

    python -m integrations.device_simulator --base http://127.0.0.1:5000 --id GH-XXXX --key <tracker key> --demo

What this is NOT: it is not the firmware. Nothing here has run on an ESP32, a relay or an OLED.
"""
import argparse
import json
import sys
import time
import urllib.request

import hwlogic

ARROWS = {0: "^", 1: "7", 2: ">", 3: "\\", 4: "v", 5: "/", 6: "<", 7: "`"}     # 8 sectors, 0 = ahead
SYNC_EVERY_S = 1.0


class Tracker:
    def __init__(self, tracker_id, key, post):
        """post(path, body_dict, headers_dict) -> parsed JSON (or raises)."""
        self.id, self.key, self.post = tracker_id, key, post
        self.relay = "ok"                      # 'ok' = engine can run (relay closed), 'cut' = ignition killed
        self.fsm = hwlogic.ButtonFSM()
        self.samples = []                      # (t_s, kmh, valid) GPS speed readings
        self.session = None                    # last countdown info from the server
        self.session_rx_at = 0.0
        self.find = None                       # last answer to a short press
        self.find_until = 0.0
        self.last_sync = -1e9
        self.log = []
        self.fix = (None, None)
        self.heading = None
        self.alert_note = ""

    # ------------------------------------------------------------------ plumbing
    def _call(self, path, body):
        body = dict(body, tracker_id=self.id)
        return self.post(path, body, {"X-Device-Key": self.key})

    def _note(self, t, msg):
        self.log.append((round(t, 2), msg))

    # ------------------------------------------------------------------ one tick = one pass of the firmware's loop()
    def tick(self, t, lat, lon, kmh, fix=True, pressed=False, heading=None, impact_g=None, fall_g=None):
        self.fix, self.heading = ((lat, lon) if fix else (None, None)), heading
        self.samples = [x for x in self.samples if t - x[0] <= 6.0]
        if fix:
            self.samples.append((t, kmh, True))
        ev = self.fsm.update(int(t * 1000), pressed)
        if ev == "short" and fix:
            r = self._call("/api/device/button", {"held_ms": 150, "lat": lat, "lon": lon, "heading": heading})
            self.find, self.find_until = r, t + 8.0
            self._note(t, "short press -> find phone: " + (r.get("text", "n/a") if r.get("available") else r.get("reason", "n/a")))
        elif ev == "long":
            r = self._call("/api/device/button", {"held_ms": hwlogic.HOLD_MS, "lat": lat, "lon": lon})
            self._note(t, "3 s hold -> " + ("cancelled" if r.get("cancelled") else r.get("note") or ("ignition restore" if r.get("ignition_restore") else "nothing to cancel")))
            if r.get("cancelled") or r.get("ignition_restore"):
                self.session = None
        if impact_g is not None or fall_g is not None or t - self.last_sync >= SYNC_EVERY_S:
            self._sync(t, lat, lon, kmh, fix, impact_g, fall_g)

    def _sync(self, t, lat, lon, kmh, fix, impact_g, fall_g=None):
        self.last_sync = t
        body = {"lat": lat, "lon": lon, "speed_kmh": kmh, "fix": bool(fix), "ignition": self.relay, "battery": 90}
        if fall_g is not None:                                           # hit, then lying on its side for 2 s while stopped
            body["event"] = {"type": "fall", "peak_g": fall_g}
            self._note(t, "own fall rule: %.1f g hit, then bike lying tilted" % fall_g)
        elif impact_g is not None:
            body["event"] = {"type": "impact", "peak_g": impact_g}
            self._note(t, "own impact sensor: %.1f g" % impact_g)
        r = self._call("/api/device/sync", body)
        self.session, self.session_rx_at = r.get("session"), t
        for c in r.get("commands", []):
            self._command(t, c)

    def _command(self, t, c):
        if c["cmd"] == "ignition_cut":
            samples = [(t - ts, v, ok) for (ts, v, ok) in self.samples]
            if hwlogic.interlock_ok(samples):
                self.relay = "cut"                                                  # relay opens: spark/CDI line killed
                self._call("/api/device/ack", {"command_id": c["id"], "ok": True, "detail": "bike stopped, relay open"})
                self._note(t, "interlock OK (bike stopped) -> IGNITION CUT")
            else:
                why = "no GPS fix" if not any(ok for _, _, ok in samples) else "bike not proven stopped"
                self._call("/api/device/ack", {"command_id": c["id"], "ok": False, "detail": why})
                self._note(t, "interlock refused cut: " + why)
        elif c["cmd"] == "ignition_restore":
            self.relay = "ok"
            self._call("/api/device/ack", {"command_id": c["id"], "ok": True, "detail": "relay closed"})
            self._note(t, "IGNITION RESTORED")

    # ------------------------------------------------------------------ what the 128x64 OLED shows (21 columns x 8 rows of text)
    def oled(self, t):
        s = self.session
        if self.find and t < self.find_until:
            f = self.find
            if not f.get("available"):
                return ["FIND PHONE", "", (f.get("reason") or "unavailable")[:21]]
            arrow = ARROWS.get(f.get("arrow")) if f.get("arrow") is not None else "?"
            lines = ["FIND PHONE", "", "   %s   %s" % (arrow, f["text"]), "   toward %s" % f["cardinal"]]
            if f.get("stale"):
                lines.append("(old position)")
            return lines
        if s and s["status"] == "counting":
            left = max(0, int(s["seconds_left"] - (t - self.session_rx_at) + 0.999))
            return ["!! EMERGENCY TIMER !!", "", "  %02d:%02d" % (left // 60, left % 60), "HOLD BUTTON 3 s", "TO CANCEL"]
        if s and s["status"] == "escalated":
            return ["ALERT SENT", "Ambulance + contacts", "called. Hold 3 s if", "you are OK."]
        held = self.fsm.held_ms(int(t * 1000))
        top = "RakshaRide  ENGINE %s" % ("CUT" if self.relay == "cut" else "ok")
        gps = "GPS ok" if self.fix[0] is not None else "GPS: no fix"
        lines = [top, gps, "Press: find phone", "Hold 3 s: cancel"]
        if held:
            lines.append("holding %.1f s" % (held / 1000.0))
        return lines


def http_post(base):
    def post(path, body, headers):
        req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                     headers=dict(headers, **{"Content-Type": "application/json"}))
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode() or "{}")
    return post


def demo(tr, lat=11.0168, lon=76.9558, speed=0.0):
    """Ride, then stop; show the OLED while you hold and release the button. Interactive keys are not needed."""
    t = 0.0
    def run(sec, kmh, pressed=False, impact=None, step=0.1):
        nonlocal t
        end = t + sec
        while t < end:
            tr.tick(t, lat, lon, kmh, pressed=pressed, impact_g=impact if t == end - sec else None)
            t += step
            time.sleep(0)
    run(5, 0.0)
    print("\n".join(tr.oled(t)), "\n")
    for line in tr.log[-3:]:
        print(line)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:5000")
    ap.add_argument("--id", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--demo", action="store_true", help="run a short scripted check and print the OLED")
    a = ap.parse_args(argv)
    tr = Tracker(a.id, a.key, http_post(a.base))
    if a.demo:
        demo(tr)
        return 0
    print("Live mode: type  i=impact  f=fall (hit + lying tilted)  s=short press  h=3 s hold  q=quit (position fixed at Coimbatore, stopped)")
    t0, lat, lon = time.time(), 11.0168, 76.9558
    for line in sys.stdin:
        k = line.strip()[:1]
        now = time.time() - t0
        if k == "q":
            break
        if k == "i":
            tr.tick(now, lat, lon, 0.0, impact_g=6.5)
        elif k == "f":
            tr.tick(now, lat, lon, 0.0, fall_g=5.2)
        elif k in ("s", "h"):
            hold = 0.2 if k == "s" else 3.3
            t = now
            while t < now + hold:
                tr.tick(t, lat, lon, 0.0, pressed=True); t += 0.05
            tr.tick(t, lat, lon, 0.0, pressed=False); tr.tick(t + 0.1, lat, lon, 0.0, pressed=False)
        print("\n".join(tr.oled(time.time() - t0)))
        for item in tr.log[-3:]:
            print(item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
