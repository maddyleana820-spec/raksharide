"""Small geo helpers. No external routing service is used.

ASSUMPTION (documented in README): ETA = straight-line distance x ROAD_FACTOR
at AVG_SPEED_KMH. Real deployments should replace eta_minutes() with a routing
engine (OSRM / Google Directions). Hill roads are slower, so 40 km/h is
deliberately conservative.
"""
import math

ROAD_FACTOR = 1.4      # road distance is ~1.4x the straight line on hill roads
AVG_SPEED_KMH = 40.0   # ambulance average speed assumption


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def eta_minutes(distance_km):
    return distance_km * ROAD_FACTOR / AVG_SPEED_KMH * 60.0
