"""Camera integration helpers for GoldenHour (no web framework in here, so it is easy to test).

Two ways a camera takes part:
  1. ROADSIDE / CCTV / ATMS systems POST events to /api/camera/events (X-Camera-Key header). A camera event can
     CORROBORATE a rider alert (same place, close in time) or, if it is a serious event type with enough
     confidence and no rider alert exists, open a "camera-detected, needs verification" incident.
  2. The RIDER'S PHONE camera (opt-in) can attach one still frame to its own alert.

Nothing here decides that a crash happened: cameras add EVIDENCE for the dispatcher, who decides.
"""
import base64
import io
import math
import random

# event_type -> severity of the incident it may open (types not listed are only logged)
INCIDENT_TYPES = {"collision": "major", "pedestrian_down": "critical", "fire_smoke": "critical"}
LOG_ONLY_TYPES = ("stopped_vehicle", "wrong_way", "congestion")
EVENT_TYPES = tuple(INCIDENT_TYPES) + LOG_ONLY_TYPES
MIN_CONF_TO_OPEN = 0.60          # below this a camera event is only logged
FUSE_RADIUS_KM = 0.40            # "same place"
FUSE_WINDOW_S = 180.0            # "same time"
MAX_JPEG_BYTES = 150 * 1024


def decode_jpeg(b64_or_data_url):
    """Return JPEG bytes from a base64 string / data URL, or None if it is not a small valid JPEG."""
    if not isinstance(b64_or_data_url, str) or not b64_or_data_url:
        return None
    s = b64_or_data_url.split(",", 1)[1] if b64_or_data_url.startswith("data:") else b64_or_data_url
    try:
        raw = base64.b64decode(s, validate=False)
    except Exception:
        return None
    if not (3 <= len(raw) <= MAX_JPEG_BYTES) or raw[:3] != b"\xff\xd8\xff":
        return None
    return raw


def demo_frame(kind="collision", seed=None):
    """A clearly-labelled SIMULATED camera still (drawn with Pillow) for demos and tests. Not a real photo."""
    from PIL import Image, ImageDraw
    rnd = random.Random(seed)
    w, h = 480, 270
    im = Image.new("RGB", (w, h), (46, 60, 52))
    d = ImageDraw.Draw(im)
    d.polygon([(150, 0), (330, 0), (470, h), (10, h)], fill=(58, 62, 70))       # road
    d.line([(240, 0), (240, h)], fill=(220, 200, 90), width=3)                 # centre line
    x, y = 240 + rnd.randint(-20, 20), 150 + rnd.randint(-10, 10)
    if kind == "fire_smoke":
        d.ellipse([x - 40, y - 70, x + 40, y + 10], fill=(110, 110, 110))
    d.rectangle([x - 70, y, x - 5, y + 40], fill=(180, 40, 40))                # vehicle 1
    d.rectangle([x - 5, y - 6, x + 62, y + 34], fill=(60, 90, 170))            # vehicle 2 (overlapping)
    d.rectangle([0, 0, w, 24], fill=(0, 0, 0))
    d.text((8, 6), "SIMULATED CAMERA FRAME - not a real photo", fill=(255, 220, 0))
    bio = io.BytesIO()
    im.save(bio, "JPEG", quality=70)
    return bio.getvalue()


def distance_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def is_nearby(lat1, lon1, t1, lat2, lon2, t2):
    return (None not in (lat1, lon1, lat2, lon2)
            and abs(t1 - t2) <= FUSE_WINDOW_S
            and distance_km(lat1, lon1, lat2, lon2) <= FUSE_RADIUS_KM)
