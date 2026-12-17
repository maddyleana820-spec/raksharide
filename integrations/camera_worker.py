"""RakshaRide camera worker: watches a video source and reports suspected crashes to the control room.

    python integrations/camera_worker.py --source rtsp://user:pass@10.0.0.5/stream1 --camera-id 1 \
        --server http://localhost:5000 --key camera-demo-key
    python integrations/camera_worker.py --demo collision_rear          # synthetic clip, no camera needed
    python integrations/camera_worker.py --source clip.mp4 --dry-run    # print events, post nothing

--source takes anything OpenCV can open: RTSP / ONVIF stream URL, an HTTP MJPEG URL, a video file, or a
webcam index (0). It was NOT tested against a real camera in this project (none was available).

WHAT THE ANALYSER DOES (deliberately simple, classical computer vision, no learned model):
  background subtraction -> moving blobs -> a small nearest-centroid tracker.
  collision_suspected = two moving blobs MERGE, the merged blob had been moving fast (>= 1.2 body-lengths/s),
                        then stays still for >= 2.5 s.   (overtaking = merge but keeps moving -> no event)
  stopped_vehicle     = a blob that was moving then stays still >= 8 s (logged only - could just be a red light)
HONEST LIMITS: tested only on SYNTHETIC rectangles (eval/camera_eval.py). Real roads add shadows, rain, night glare,
occlusion, camera shake and dense traffic that this heuristic does not handle. To use a real vehicle detector
(YOLO etc.), keep this file's transport (post_event) and replace SceneAnalyzer: the server only needs the webhook.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import deque

import cv2
import numpy as np

STILL_REL = 0.35           # body-lengths per second below which a blob counts as "still"
FAST_REL = 1.2             # body-lengths per second that counts as "was moving fast"
STILL_FOR_COLLISION_S = 2.5
STILL_FOR_STOPPED_S = 8.0
MERGE_WINDOW_S = 12.0
COOLDOWN_S = 30.0


class Track:
    _n = 0

    def __init__(self, b, t):
        Track._n += 1
        self.id = Track._n
        self.cx, self.cy, self.w, self.h = b
        self.vx = self.vy = 0.0
        self.t = t
        self.hist = deque(maxlen=12)          # (t, speed px/s)
        self.still_since = None
        self.moved_fast = False
        self.merge_t = None
        self.pre_peak_rel = 0.0
        self.body = max(self.w, self.h)
        self.reported_stop = False

    @property
    def speed(self):
        return (self.vx ** 2 + self.vy ** 2) ** 0.5

    def peak_rel(self, t, span=2.0):
        v = [s for (tt, s) in self.hist if t - tt <= span]
        return (max(v) if v else 0.0) / max(self.body, 1)

    def update(self, b, t):
        dt = max(t - self.t, 1e-3)
        cx, cy, w, h = b
        a = 0.5
        self.vx = a * ((cx - self.cx) / dt) + (1 - a) * self.vx
        self.vy = a * ((cy - self.cy) / dt) + (1 - a) * self.vy
        self.cx, self.cy, self.w, self.h, self.t = cx, cy, w, h, t
        self.hist.append((t, self.speed))
        if self.merge_t is None:
            self.body = max(self.body, max(w, h))
        rel = self.speed / max(self.body, 1)
        if rel >= FAST_REL:
            self.moved_fast = True
        if rel < STILL_REL:
            self.still_since = self.still_since if self.still_since is not None else t
        else:
            self.still_since = None


class SceneAnalyzer:
    def __init__(self, min_area=120, warmup_s=3.0):
        self.bg = cv2.createBackgroundSubtractorMOG2(history=60, varThreshold=36, detectShadows=False)
        self.min_area, self.warmup_s = min_area, warmup_s
        self.tracks, self.t_start, self.last_event_t = [], None, -1e9
        self.ref_median = None
        self.k = np.ones((3, 3), np.uint8)

    def _blobs(self, frame, t):
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        med = float(np.median(g))
        if self.ref_median is None:
            self.ref_median = med
        g = np.clip(g.astype(np.float32) * (self.ref_median / max(med, 1.0)), 0, 255).astype(np.uint8)   # gain compensation
        warm = (t - self.t_start) < self.warmup_s
        mask = self.bg.apply(g, learningRate=0.05 if warm else 0.0005)
        if warm:
            return []
        mask = cv2.dilate(cv2.morphologyEx((mask > 200).astype(np.uint8) * 255, cv2.MORPH_OPEN, self.k), self.k, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cnts:
            if cv2.contourArea(c) >= self.min_area:
                x, y, w, h = cv2.boundingRect(c)
                out.append((x + w / 2.0, y + h / 2.0, float(w), float(h)))
        return out

    def process(self, frame, t):
        """Feed one frame (BGR) with its time in seconds. Returns a list of event dicts (usually empty)."""
        if self.t_start is None:
            self.t_start = t
        blobs = self._blobs(frame, t)
        events = []
        used = set()
        for b in blobs:
            cx, cy, w, h = b
            inside = [tr for tr in self.tracks if abs(tr.cx + tr.vx * (t - tr.t) - cx) <= w / 2 * 1.1 + 4
                      and abs(tr.cy + tr.vy * (t - tr.t) - cy) <= h / 2 * 1.1 + 4]
            if len(inside) >= 2:                                    # two vehicles became one blob = MERGE
                peak = max(tr.peak_rel(t) for tr in inside)
                body = max(tr.body for tr in inside)
                keep = inside[0]
                for tr in inside[1:]:
                    self.tracks.remove(tr)
                keep.update(b, t)
                keep.merge_t, keep.body = t, body
                keep.pre_peak_rel = max(peak, keep.pre_peak_rel)
                keep.still_since = None
                used.add(keep.id)
                continue
            best, bd = None, 1e9
            for tr in self.tracks:
                if tr.id in used:
                    continue
                d = ((tr.cx - cx) ** 2 + (tr.cy - cy) ** 2) ** 0.5
                if d < bd and d < max(40.0, 1.3 * max(w, h)):
                    best, bd = tr, d
            if best is None:
                tr = Track(b, t)
                self.tracks.append(tr)
                used.add(tr.id)
            else:
                best.update(b, t)
                used.add(best.id)
        self.tracks = [tr for tr in self.tracks if t - tr.t <= 1.5]
        for tr in self.tracks:
            if tr.id not in used:
                continue
            if (tr.merge_t is not None and t - tr.merge_t <= MERGE_WINDOW_S and tr.still_since is not None
                    and t - tr.still_since >= STILL_FOR_COLLISION_S and tr.pre_peak_rel >= FAST_REL
                    and t - self.last_event_t >= COOLDOWN_S):
                conf = 0.60 + 0.25 * min(1.0, tr.pre_peak_rel / 3.0) + 0.10 * min(1.0, (t - tr.still_since) / 6.0)
                events.append({"event_type": "collision", "confidence": round(min(conf, 0.95), 2), "t": t,
                               "note": f"two vehicles merged at {tr.pre_peak_rel:.1f} body-lengths/s then stopped"})
                self.last_event_t = t
                tr.merge_t = None
            elif (tr.merge_t is None and tr.moved_fast and tr.still_since is not None and not tr.reported_stop
                  and t - tr.still_since >= STILL_FOR_STOPPED_S):
                events.append({"event_type": "stopped_vehicle", "confidence": 0.5, "t": t, "note": "vehicle stationary >= 8 s"})
                tr.reported_stop = True
        return events


def post_event(server, key, camera_id, ev, jpeg, simulated=False, tries=3):
    body = {"camera_id": camera_id, "event_type": ev["event_type"], "confidence": ev["confidence"],
            "note": ev.get("note"), "simulated": simulated}
    if jpeg:
        body["snapshot_jpeg_b64"] = base64.b64encode(jpeg).decode()
    req = urllib.request.Request(server.rstrip("/") + "/api/camera/events", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Camera-Key": key}, method="POST")
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise                                    # our mistake (key/camera id): retrying will not help
            time.sleep(2 ** i)
        except OSError:
            time.sleep(2 ** i)
    raise RuntimeError("could not reach the server")


def frames_from(source, fps_target=5.0):
    cap = cv2.VideoCapture(int(source) if str(source).isdigit() else source)
    if not cap.isOpened():
        raise SystemExit(f"cannot open video source: {source}")
    t0, last = time.time(), -1e9
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        t = time.time() - t0
        pos = cap.get(cv2.CAP_PROP_POS_MSEC)
        if pos and pos > 0:
            t = pos / 1000.0                                 # file: use the video's own clock
        if t - last >= 1.0 / fps_target:
            last = t
            fr = cv2.resize(fr, (320, int(fr.shape[0] * 320 / fr.shape[1])))
            yield t, fr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", help="RTSP/HTTP URL, video file or webcam index")
    ap.add_argument("--demo", choices=["collision_rear", "collision_tbone", "collision_lowcontrast", "overtake", "traffic_stop", "slow_queue", "free_flow", "lighting_drift"],
                    help="use a SYNTHETIC clip instead of a camera")
    ap.add_argument("--server", default="http://localhost:5000")
    ap.add_argument("--key", default=os.environ.get("GH_CAMERA_KEY", "camera-demo-key"))
    ap.add_argument("--camera-id", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true", help="print events, do not post")
    a = ap.parse_args()
    if bool(a.source) == bool(a.demo):
        ap.error("give exactly one of --source or --demo")
    if a.demo:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import synth_video
        src = synth_video.clip(a.demo, seed=int(time.time()) % 10000)
    else:
        src = frames_from(a.source)
    an, n = SceneAnalyzer(), 0
    for t, fr in src:
        n += 1
        for ev in an.process(fr, t):
            ok, buf = cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 70])
            jpeg = buf.tobytes() if ok else None
            print(f"[{t:6.1f}s] {ev['event_type']} conf={ev['confidence']} - {ev['note']}")
            if not a.dry_run:
                try:
                    print("   ->", post_event(a.server, a.key, a.camera_id, ev, jpeg, simulated=bool(a.demo)))
                except Exception as e:             # keep watching even if the server is down
                    print("   !! not delivered:", e)
    print(f"done, {n} frames")


if __name__ == "__main__":
    main()
