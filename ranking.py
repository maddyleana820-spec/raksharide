"""Hospital and ambulance suggestions for a crash.

The dispatcher always makes the final call - this only ranks options.

Hospital score (lower is better) = ETA_minutes + capability penalty.
The penalty is scaled by severity: for a critical crash a trauma centre that
is 12 min further away still beats a PHC; for a moderate crash distance
matters more.
"""
from geo import eta_minutes, haversine_km

LEVEL_PENALTY = {"trauma": 0.0, "multi": 6.0, "district": 12.0, "phc": 25.0}
LEVEL_LABEL = {
    "trauma": "Trauma centre",
    "multi": "Multi-specialty",
    "district": "District / taluk hospital",
    "phc": "Primary health centre",
}
SEVERITY_WEIGHT = {"critical": 1.0, "major": 0.7, "moderate": 0.3}


def rank_hospitals(lat, lon, severity, hospitals, limit=3):
    w = SEVERITY_WEIGHT.get(severity, 0.7)
    out = []
    for h in hospitals:
        d = haversine_km(lat, lon, h["lat"], h["lon"])
        eta = eta_minutes(d)
        pen = LEVEL_PENALTY.get(h["level"], 25.0) * w
        reasons = [LEVEL_LABEL.get(h["level"], h["level"])]
        if severity in ("critical", "major") and not h["icu"]:
            pen += 8.0 * w
            reasons.append("no ICU")
        elif h["icu"]:
            reasons.append("ICU")
        if not h["open24"]:
            pen += 20.0
            reasons.append("not 24x7")
        out.append({
            "id": h["id"], "name": h["name"], "level": h["level"],
            "lat": h["lat"], "lon": h["lon"], "phone": h["phone"],
            "distance_km": round(d, 1), "eta_min": round(eta),
            "score": round(eta + pen, 1), "why": ", ".join(reasons),
        })
    out.sort(key=lambda x: x["score"])
    return out[:limit]


def rank_ambulances(lat, lon, ambulances, limit=3):
    out = []
    for a in ambulances:
        if a["status"] != "available":
            continue
        d = haversine_km(lat, lon, a["lat"], a["lon"])
        out.append({
            "id": a["id"], "callsign": a["callsign"], "base": a["base"],
            "lat": a["lat"], "lon": a["lon"],
            "distance_km": round(d, 1), "eta_min": round(eta_minutes(d)),
        })
    out.sort(key=lambda x: x["distance_km"])
    return out[:limit]
