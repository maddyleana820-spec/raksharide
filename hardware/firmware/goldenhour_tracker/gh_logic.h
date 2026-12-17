// gh_logic.h - the decision logic of the RakshaRide handlebar tracker, with NO Arduino dependencies,
// so it can be unit-tested on a PC. It mirrors hwlogic.py line for line; tests/test_hw_logic.py checks that both
// give the same answers on generated test vectors.
#pragma once
#include <math.h>
#include <stdio.h>
#include <string.h>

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


// ------------------------------------------------------------------ tilt / fall detection (mirrors hwlogic.py)
const float FALL_TILT_DEG = 65.0f, FALL_REARM_DEG = 40.0f, FALL_IMPACT_G = 4.0f, MOVING_KMH = 5.0f, MOVING_MAX_AGE_S = 3.0f;
const unsigned long FALL_HOLD_MS = 2000, FALL_IMPACT_WINDOW_MS = 10000;

// Angle between the gravity vector measured while the bike stood upright (ref) and now (cur).
static inline double tilt_deg(const double* ref, const double* cur) {
  double na = sqrt(ref[0] * ref[0] + ref[1] * ref[1] + ref[2] * ref[2]);
  double nb = sqrt(cur[0] * cur[0] + cur[1] * cur[1] + cur[2] * cur[2]);
  if (na < 1e-6 || nb < 1e-6) return 0.0;
  double c = (ref[0] * cur[0] + ref[1] * cur[1] + ref[2] * cur[2]) / (na * nb);
  if (c > 1.0) c = 1.0;
  if (c < -1.0) c = -1.0;
  return deg(acos(c));
}

// False only if the newest valid GPS reading (<= MOVING_MAX_AGE_S old) says the bike is still going. No fix => true.
static inline bool not_moving(const SpeedSample* s, int n) {
  bool any = false; float newest = 1e9f, kmh = 0;
  for (int i = 0; i < n; i++) {
    if (!s[i].valid || s[i].age_s < 0.0f || s[i].age_s > MOVING_MAX_AGE_S) continue;
    if (!any || s[i].age_s < newest || (s[i].age_s == newest && s[i].kmh < kmh)) { newest = s[i].age_s; kmh = s[i].kmh; any = true; }
  }
  return !any || kmh < MOVING_KMH;
}

// Hit >= 4 g in the last 10 s, then tilted >= 65 deg for 2 s, and not moving. Fires ONCE; re-arms below 40 deg.
struct FallDetector {
  bool have_impact = false, have_tilt = false, fired = false;
  unsigned long impact_at = 0, tilt_since = 0;
  bool update(unsigned long t_ms, float g, float tilt, bool stopped) {      // true = fall
    if (g >= FALL_IMPACT_G) { impact_at = t_ms; have_impact = true; }
    if (tilt < FALL_REARM_DEG) fired = false;
    if (tilt >= FALL_TILT_DEG) { if (!have_tilt) { tilt_since = t_ms; have_tilt = true; } }
    else have_tilt = false;
    if (!fired && have_tilt && t_ms - tilt_since >= FALL_HOLD_MS && have_impact && t_ms - impact_at <= FALL_IMPACT_WINDOW_MS && stopped) {
      fired = true;
      return true;
    }
    return false;
  }
};

// ------------------------------------------------------------------ SOS by SMS through a 4G modem (mirrors hwlogic.py)
const int SMS_MAX_CHARS = 159;

static inline void ascii_clean(const char* in, char* out, int n) {        // printable ASCII, no quote / backslash, at most n chars
  int k = 0;
  for (int i = 0; in[i] && k < n; i++) { unsigned char c = (unsigned char)in[i]; if (c >= 0x20 && c <= 0x7e && c != '"' && c != '\\') out[k++] = (char)c; }
  out[k] = 0;
}

// out must hold >= 200 bytes. hh < 0 = time unknown.
static inline void sos_text(const char* name, const char* reg, bool fix, double lat, double lon, int hh, int mm, float kmh, char* out) {
  char nm[24], rg[16], where[80], when[16] = "";
  ascii_clean(name, nm, 20); ascii_clean(reg, rg, 12);
  if (fix) snprintf(where, sizeof where, "https://maps.google.com/?q=%.5f,%.5f", lat, lon);
  else snprintf(where, sizeof where, "location unknown (no GPS fix)");
  if (hh >= 0) snprintf(when, sizeof when, " Time %02d:%02d", hh, mm);
  char full[260];
  snprintf(full, sizeof full, "ACCIDENT ALERT! %s, bike %s. %s%s Speed %d km/h", nm, rg, where, when, (int)(kmh + 0.5f));
  strncpy(out, full, SMS_MAX_CHARS); out[SMS_MAX_CHARS] = 0;
  if (strlen(full) < (size_t)SMS_MAX_CHARS) strcpy(out, full);
}

// Non-blocking text-mode SMS sender for a SIMCom A7670C style modem: no delay() calls.
//   const char* tx = m.poll(millis());   if (tx) modem.print(tx);        // write it to the modem
//   m.on_line(millis(), line);           // for every line the modem sends; the '>' prompt counts as a line
struct SmsModem {
  enum State { IDLE = 0, WAIT_CMGF = 1, WAIT_PROMPT = 2, WAIT_SENT = 3 };
  static const int CAP = 4;
  unsigned long retry_ms = 60000, step_ms = 8000, send_ms = 60000;
  int max_tries = 5;
  char number[CAP][20], text[CAP][SMS_MAX_CHARS + 1]; int tries[CAP]; int n = 0;
  State state = IDLE; unsigned long step_at = 0, next_at = 0; bool got_plus = false; int sent = 0, dropped = 0;
  char out[200]; bool have_out = false;

  bool queue(const char* num, const char* msg) {
    if (n >= CAP) return false;
    strncpy(number[n], num, 19); number[n][19] = 0; strncpy(text[n], msg, SMS_MAX_CHARS); text[n][SMS_MAX_CHARS] = 0; tries[n] = 0; n++;
    return true;
  }
  int pending() const { return n; }
  void set_out(const char* a, const char* b = "", const char* c = "") { snprintf(out, sizeof out, "%s%s%s", a, b, c); have_out = true; }
  void pop() { for (int i = 1; i < n; i++) { memcpy(number[i - 1], number[i], sizeof number[0]); memcpy(text[i - 1], text[i], sizeof text[0]); tries[i - 1] = tries[i]; } n--; }
  void fail(unsigned long t) {
    State was = state;
    tries[0]++;
    if (tries[0] >= max_tries) { pop(); dropped++; }
    state = IDLE; next_at = t + retry_ms;
    if (was == WAIT_PROMPT || was == WAIT_SENT) set_out("\x1b");           // ESC: leave the modem's '>' prompt
  }
  const char* take() { if (!have_out) return nullptr; have_out = false; return out; }
  const char* poll(unsigned long t) {
    if (have_out) return take();
    if (state == IDLE) {
      if (n > 0 && t >= next_at) { state = WAIT_CMGF; step_at = t; set_out("AT+CMGF=1\r"); return take(); }
    } else if (t - step_at >= (state == WAIT_SENT ? send_ms : step_ms)) {
      fail(t);
      if (have_out) return take();
    }
    return nullptr;
  }
  void on_line(unsigned long t, const char* raw) {
    char line[96]; int a = 0, b = (int)strlen(raw);
    while (a < b && (raw[a] == ' ' || raw[a] == '\r' || raw[a] == '\n' || raw[a] == '\t')) a++;
    while (b > a && (raw[b - 1] == ' ' || raw[b - 1] == '\r' || raw[b - 1] == '\n' || raw[b - 1] == '\t')) b--;
    int len = b - a; if (len > 95) len = 95;
    memcpy(line, raw + a, len); line[len] = 0;
    if (!len) return;
    bool bad = !strcmp(line, "ERROR") || !strncmp(line, "+CMS ERROR", 10);
    if (state == WAIT_CMGF) {
      if (!strcmp(line, "OK")) { state = WAIT_PROMPT; step_at = t; set_out("AT+CMGS=\"", number[0], "\"\r"); }
      else if (bad) fail(t);
    } else if (state == WAIT_PROMPT) {
      if (line[0] == '>') { state = WAIT_SENT; step_at = t; got_plus = false; set_out(text[0], "\x1a"); }
      else if (bad) fail(t);
    } else if (state == WAIT_SENT) {
      if (!strncmp(line, "+CMGS:", 6)) got_plus = true;
      else if (!strcmp(line, "OK") && got_plus) { pop(); sent++; state = IDLE; next_at = t; }
      else if (bad) fail(t);
    }
  }
};

// The tracker's own countdown, started when ITS sensors see a crash. At the end: server reachable => it runs the authoritative
// timer ("handoff"); not reachable => the tracker raises the alarm itself ("sms"). A 3 s hold cancels it.
enum LocalResult { LOCAL_NONE = 0, LOCAL_HANDOFF = 1, LOCAL_SMS = 2 };
struct LocalEmergency {
  unsigned long countdown_ms = 90000, t0 = 0; bool active = false;
  bool start(unsigned long t) { if (active) return false; active = true; t0 = t; return true; }
  bool cancel() { bool was = active; active = false; return was; }
  LocalResult update(unsigned long t, bool online) {
    if (active && t - t0 >= countdown_ms) { active = false; return online ? LOCAL_HANDOFF : LOCAL_SMS; }
    return LOCAL_NONE;
  }
  unsigned long left_ms(unsigned long t) const { return active && t - t0 < countdown_ms ? countdown_ms - (t - t0) : 0; }
};

// ------------------------------------------------------------------ is the phone next to the bike? (mirrors hwlogic.py)
const float PROX_TX_POWER_DBM = -59.0f, PROX_PATH_LOSS_N = 2.0f, PROX_MAX_M = 2.0f;
const int PROX_WINDOW = 10, PROX_MIN_SAMPLES = 6;
const unsigned long PROX_MAX_AGE_MS = 5000;

static inline double rssi_to_m(double rssi) { return pow(10.0, ((double)PROX_TX_POWER_DBM - rssi) / (10.0 * PROX_PATH_LOSS_N)); }

struct ProximityGate {
  unsigned long ts[PROX_WINDOW]; float rssi[PROX_WINDOW]; int n = 0;
  void add(unsigned long t, float r) {
    if (n == PROX_WINDOW) { for (int i = 1; i < PROX_WINDOW; i++) { ts[i - 1] = ts[i]; rssi[i - 1] = rssi[i]; } n--; }
    ts[n] = t; rssi[n] = r; n++;
  }
  // returns a negative number when unknown (fewer than PROX_MIN_SAMPLES fresh readings)
  double distance_m(unsigned long t) const {
    int c = 0; double sum = 0;
    for (int i = 0; i < n; i++) if (t >= ts[i] && t - ts[i] <= PROX_MAX_AGE_MS) { c++; sum += rssi[i]; }
    if (c < PROX_MIN_SAMPLES) return -1.0;
    return rssi_to_m(sum / c);
  }
  bool near_phone(unsigned long t, double max_m = PROX_MAX_M) const { double d = distance_m(t); return d >= 0 && d <= max_m; }
};

}  // namespace gh
