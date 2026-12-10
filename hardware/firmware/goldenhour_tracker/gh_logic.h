// gh_logic.h - the decision logic of the GoldenHour handlebar tracker, with NO Arduino dependencies,
// so it can be unit-tested on a PC. It mirrors hwlogic.py line for line; tests/test_hw_logic.py checks that both
// give the same answers on generated test vectors.
#pragma once
#include <math.h>

namespace gh {

const unsigned long HOLD_MS = 3000;          // hold the button this long to cancel the emergency
const unsigned long DEBOUNCE_MS = 40;
const unsigned long MIN_SHORT_MS = 60;
const float INTERLOCK_MAX_KMH = 5.0f;        // bike must be slower than this ...
const float INTERLOCK_STABLE_S = 4.0f;       // ... for this long ...
const int   INTERLOCK_MIN_SAMPLES = 3;       // ... with at least this many valid GPS readings ...
const float INTERLOCK_MAX_AGE_S = 2.5f;      // ... the newest no older than this
const double EARTH_R_M = 6371008.8;
static const char* const CARDINALS[8] = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};

static inline double rad(double d) { return d * 3.14159265358979323846 / 180.0; }
static inline double deg(double r) { return r * 180.0 / 3.14159265358979323846; }

static inline double distance_m(double lat1, double lon1, double lat2, double lon2) {
  double p1 = rad(lat1), p2 = rad(lat2), dp = p2 - p1, dl = rad(lon2 - lon1);
  double a = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2);
  if (a > 1.0) a = 1.0;
  return 2 * EARTH_R_M * asin(sqrt(a));
}

static inline double bearing_deg(double lat1, double lon1, double lat2, double lon2) {
  double p1 = rad(lat1), p2 = rad(lat2), dl = rad(lon2 - lon1);
  double y = sin(dl) * cos(p2), x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl);
  return fmod(deg(atan2(y, x)) + 360.0, 360.0);
}

// 8 sectors of 45 degrees; 0 = straight ahead (or north), clockwise.
static inline int sector(double angle) {
  double a = fmod(fmod(angle, 360.0) + 360.0, 360.0);
  return ((int)floor((a + 22.5) / 45.0)) % 8;
}

struct FindInfo { double distance_m, bearing_deg, relative_deg; int cardinal, arrow; };  // arrow = -1 when heading unknown

// heading < 0 means "unknown" (no compass, and a GPS course is meaningless when standing still)
static inline FindInfo find_info(double lat, double lon, double heading, double plat, double plon) {
  FindInfo f;
  f.distance_m = distance_m(lat, lon, plat, plon);
  f.bearing_deg = f.distance_m > 0.5 ? bearing_deg(lat, lon, plat, plon) : 0.0;
  f.cardinal = sector(f.bearing_deg);
  f.relative_deg = 0.0;
  f.arrow = -1;
  if (heading >= 0 && f.distance_m > 0.5) {
    f.relative_deg = fmod(f.bearing_deg - heading + 540.0, 360.0) - 180.0;   // -180..180, + = to the right
    f.arrow = sector(f.relative_deg);                                       // 0 ahead, 2 right, 4 behind, 6 left
  }
  return f;
}

struct SpeedSample { float age_s, kmh; bool valid; };

// True only if the bike is PROVEN stopped. No fix / stale / too few readings / any reading too fast => false (never cut).
static inline bool interlock_ok(const SpeedSample* s, int n) {
  int count = 0;
  float newest = 1e9f;
  for (int i = 0; i < n; i++) {
    if (!s[i].valid || s[i].age_s < 0.0f || s[i].age_s > INTERLOCK_STABLE_S) continue;
    count++;
    if (s[i].age_s < newest) newest = s[i].age_s;
    if (!(s[i].kmh < INTERLOCK_MAX_KMH)) return false;
  }
  return count >= INTERLOCK_MIN_SAMPLES && newest <= INTERLOCK_MAX_AGE_S;
}

enum ButtonEvent { BTN_NONE = 0, BTN_SHORT = 1, BTN_LONG = 2 };

// Short press (released before HOLD_MS) = "find my phone". Holding HOLD_MS = "I'm OK, cancel": reported ONCE, the moment
// the threshold is reached while still held, so the rider gets feedback without letting go.
struct ButtonFSM {
  bool state = false, cand = false, fired = false;
  unsigned long cand_at = 0, down_at = 0;
  ButtonEvent update(unsigned long t_ms, bool pressed) {
    ButtonEvent ev = BTN_NONE;
    if (pressed != cand) { cand = pressed; cand_at = t_ms; }
    if (cand != state && t_ms - cand_at >= DEBOUNCE_MS) {
      state = cand;
      if (state) { down_at = cand_at; fired = false; }
      else {
        unsigned long held = cand_at - down_at;
        if (!fired && held >= MIN_SHORT_MS) ev = BTN_SHORT;
      }
    }
    if (state && !fired && t_ms - down_at >= HOLD_MS) { fired = true; ev = BTN_LONG; }
    return ev;
  }
  unsigned long held_ms(unsigned long t_ms) const { return state ? t_ms - down_at : 0; }
};

}  // namespace gh
