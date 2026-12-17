// RakshaRide handlebar tracker - ESP32 (Arduino core) prototype firmware.
//
// !! STATUS: NEVER RUN ON HARDWARE. It only passes a type-check against fake Arduino headers (hardware/test/check_sketch.sh). !!
// The decision logic in gh_logic.h (button timing, stationary interlock, distance/direction, tilt/fall rule, SMS state machine,
// local countdown, phone-proximity average) IS unit-tested on a PC against the Python reference. Everything in THIS file (pins, I2C,
// HTTP, modem wiring, BLE scanning, OLED drawing, IMU thresholds, tilt calibration) is untested. Treat it as a starting
// point to bring up on a bench with the relay NOT connected to a vehicle, then follow hardware/README.md.
//
// Libraries (Arduino Library Manager): "Adafruit SSD1306", "Adafruit GFX", "TinyGPSPlus", "ArduinoJson" (v7). Board: "ESP32 Dev Module".
//
// What it does
//   * reads GPS (NEO-6M style, NMEA on Serial2), IMU (MPU-6050, own impact sensor), optional compass (QMC5883L), one button
//   * every ~1 s POSTs its position to /api/device/sync and receives: the server's emergency countdown, the phone's last position, relay commands
//   * SHORT press  -> asks the server "where is the phone?" and shows distance + direction arrow on the OLED
//   * HOLD 3 s     -> "cancel the emergency" (also restores the ignition)
//   * relay command "ignition_cut" is obeyed ONLY if gh::interlock_ok(): GPS proves the bike has stopped. No fix => never cut.
//   * FALL rule (tracker's own, no phone needed): hit >= 4 g, then the bike lies >= 65 deg off upright for 2 s while not moving
//     -> event "fall". Tilt is measured against the gravity direction recorded at power-on: SWITCH IT ON WITH THE BIKE UPRIGHT AND STILL.
//   * OFFLINE SOS: when the tracker sees a fall/impact it also runs its own 90 s countdown. If at the end the server has NOT been told
//     (no Wi-Fi/phone hotspot), it texts GH_SMS_CONTACTS itself through a 4G modem (A7670C on Serial1, USE_MODEM). A 3 s hold cancels.
//   * OPTIONAL anti-theft (GH_PROXIMITY_LOCK=1): "ignition_restore" is refused unless the phone's Bluetooth signal says it is about here.
//     Default OFF: a dead/broken phone would otherwise keep the engine cut. Needs an advertiser on the phone (see hardware/README.md).
//   * relay is wired NORMALLY CLOSED to the ignition kill line: if this board loses power or crashes, the engine can run.
#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <TinyGPSPlus.h>
#include <ArduinoJson.h>
#include "gh_logic.h"
#include "secrets.h"

#ifndef GH_PROXIMITY_LOCK
#define GH_PROXIMITY_LOCK 0            // build flag -DGH_PROXIMITY_LOCK=1 turns the Bluetooth "phone must be near to restart" rule on
#endif
#if GH_PROXIMITY_LOCK
#include <BLEDevice.h>
#include <BLEScan.h>
#include <BLEAdvertisedDevice.h>       // needs GH_PHONE_BLE_NAME in secrets.h
#endif

// ------------------------------------------------------------------ pins (change to match your wiring)
static const int PIN_BUTTON = 27;     // momentary switch to GND, internal pull-up
static const int PIN_RELAY  = 26;     // relay module IN. HIGH energises the coil = OPENS the NC contact = ignition CUT
static const int PIN_BUZZER = 25;
static const int PIN_GPS_RX = 16;     // ESP32 RX2  <- GPS TX
static const int PIN_GPS_TX = 17;     // ESP32 TX2  -> GPS RX
static const int PIN_SDA = 21, PIN_SCL = 22;
static const bool RELAY_ACTIVE_HIGH = true;      // set false for active-low relay boards (check: the engine must RUN with the ESP32 unpowered)
static const bool USE_COMPASS = false;           // QMC5883L at 0x0D. Not tilt-compensated: only meaningful when the unit is mounted level.
static const float IMPACT_G = 8.0f;              // own impact sensor threshold. NOT tuned on a real bike: potholes can reach several g. Calibrate.
static const unsigned long SYNC_MS = 1000;
static const bool USE_MODEM = false;             // true when an A7670C (4G, NOT the 2G-only SIM800L) is wired to Serial1. Bench first, with no vehicle.
static const int PIN_MODEM_RX = 18, PIN_MODEM_TX = 19;      // ESP32 RX1 <- modem TX, ESP32 TX1 -> modem RX. 3.3 V logic. The modem needs its own 2 A supply.
static const unsigned long LOCAL_COUNTDOWN_MS = 90000;       // keep equal to the server's GH_SAFETY_S (default 90 s)
static const char* const SMS_CONTACTS[] = GH_SMS_CONTACTS;   // from secrets.h, e.g. {"+91xxxxxxxxxx"}; texts go to every number
static const int SMS_CONTACT_N = sizeof(SMS_CONTACTS) / sizeof(SMS_CONTACTS[0]);
static const unsigned long TILT_CAL_MS = 1500;               // the bike must stand upright and still for this long after power-on

Adafruit_SSD1306 oled(128, 64, &Wire, -1);
TinyGPSPlus gps;
gh::ButtonFSM button;
gh::FallDetector fallDet;
gh::LocalEmergency localEm;          // only touched from loop()
gh::SmsModem sms;                    // only touched from loop()
gh::ProximityGate prox;              // written by the BLE callback, read by the net task: always under mux

// ------------------------------------------------------------------ shared state (loop task <-> network task)
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
struct Shared {
  bool fix = false; double lat = 0, lon = 0; float kmh = 0, heading = -1;
  gh::SpeedSample hist[8]; unsigned long histT[8]; int histN = 0;     // recent GPS speeds, timestamped with millis()
  volatile int pendingButton = 0;           // 0 none, 1 short, 2 long  (set by loop, consumed by net task)
  volatile int pendingKind = 0;             // event waiting for the server: 0 none, 1 impact (>= 8 g), 2 fall (hit + lying tilted). Cleared only after a good sync.
  volatile float pendingG = 0;
  bool relayCut = false;
  // from the server
  bool haveSession = false; char status[16] = ""; float secondsLeft = 0; unsigned long rxAt = 0;
  bool findValid = false, findAvail = false, findStale = false; float findDist = 0; int findArrow = -1; char findCard[4] = ""; char findMsg[24] = ""; unsigned long findUntil = 0;
  char note[24] = ""; unsigned long noteUntil = 0;
  bool online = false;
  volatile bool sawCounting = false;        // the server has been seen running a countdown since the tracker's own one started
} S;

static inline void relayWrite(bool cut) {
  digitalWrite(PIN_RELAY, (cut == RELAY_ACTIVE_HIGH) ? HIGH : LOW);
  portENTER_CRITICAL(&mux); S.relayCut = cut; portEXIT_CRITICAL(&mux);
}

static void beep(int ms) { digitalWrite(PIN_BUZZER, HIGH); delay(ms); digitalWrite(PIN_BUZZER, LOW); }

// Is the owner's phone close to the bike? Always true when the proximity lock is compiled out.
static bool phoneNear() {
#if GH_PROXIMITY_LOCK
  portENTER_CRITICAL(&mux); bool n = prox.near_phone(millis()); portEXIT_CRITICAL(&mux);
  return n;
#else
  return true;
#endif
}

// ------------------------------------------------------------------ HTTP
static bool httpPost(const char* path, const String& body, JsonDocument& reply) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure secure; secure.setInsecure();      // PROTOTYPE: no certificate check. For anything real, pin the CA with secure.setCACert().
  HTTPClient http;
  String url = String(GH_BASE_URL) + path;
  bool ok = url.startsWith("https") ? http.begin(secure, url) : http.begin(url);
  if (!ok) return false;
  http.setTimeout(4000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", GH_TRACKER_KEY);
  int code = http.POST(body);
  bool good = (code == 200);
  if (good) good = (deserializeJson(reply, http.getString()) == DeserializationError::Ok);
  http.end();
  return good;
}

static String baseBody() {
  portENTER_CRITICAL(&mux);
  bool fix = S.fix; double la = S.lat, lo = S.lon; float v = S.kmh; bool cut = S.relayCut;
  portEXIT_CRITICAL(&mux);
  char b[220];
  snprintf(b, sizeof b, "\"tracker_id\":\"%s\",\"fix\":%s,\"lat\":%.7f,\"lon\":%.7f,\"speed_kmh\":%.1f,\"ignition\":\"%s\",\"battery\":null",
           GH_TRACKER_ID, fix ? "true" : "false", la, lo, v, cut ? "cut" : "ok");
  return String("{") + b;                              // caller appends extra fields and the closing brace
}

// Is the bike PROVEN stopped right now? Uses only GPS readings taken by this unit.
static bool bikeProvenStopped() {
  gh::SpeedSample tmp[8]; int n;
  unsigned long now = millis();
  portENTER_CRITICAL(&mux);
  n = S.histN;
  for (int i = 0; i < n; i++) { tmp[i].kmh = S.hist[i].kmh; tmp[i].valid = S.hist[i].valid; tmp[i].age_s = (now - S.histT[i]) / 1000.0f; }
  portEXIT_CRITICAL(&mux);
  return gh::interlock_ok(tmp, n);
}

static void handleCommands(JsonArray cmds) {
  for (JsonObject c : cmds) {
    const char* cmd = c["cmd"] | "";
    int id = c["id"] | 0;
    char ack[120];
    if (!strcmp(cmd, "ignition_cut")) {
      bool allowed = bikeProvenStopped();
      if (allowed) relayWrite(true);
      snprintf(ack, sizeof ack, "{\"tracker_id\":\"%s\",\"command_id\":%d,\"ok\":%s,\"detail\":\"%s\"}", GH_TRACKER_ID, id,
               allowed ? "true" : "false", allowed ? "bike stopped, relay open" : "refused: bike not proven stopped");
    } else if (!strcmp(cmd, "ignition_restore")) {
      bool allowed = phoneNear();                                    // always true unless GH_PROXIMITY_LOCK=1
      if (allowed) relayWrite(false);
      else { portENTER_CRITICAL(&mux); strlcpy(S.note, "restart: phone far", sizeof S.note); S.noteUntil = millis() + 5000; portEXIT_CRITICAL(&mux); }
      snprintf(ack, sizeof ack, "{\"tracker_id\":\"%s\",\"command_id\":%d,\"ok\":%s,\"detail\":\"%s\"}", GH_TRACKER_ID, id,
               allowed ? "true" : "false", allowed ? "relay closed" : "phone too far");
    } else continue;
    JsonDocument r; httpPost("/api/device/ack", String(ack), r);
  }
}

static void doSync() {
  String body = baseBody();
  int kind = S.pendingKind; float g = S.pendingG;
  if (kind > 0) { char e[70]; snprintf(e, sizeof e, ",\"event\":{\"type\":\"%s\",\"peak_g\":%.1f}", kind == 2 ? "fall" : "impact", g); body += e; }
  body += "}";
  JsonDocument r;
  bool ok = httpPost("/api/device/sync", body, r);
  if (ok && kind > 0 && S.pendingKind == kind) { S.pendingKind = 0; S.pendingG = 0; }      // forget the event only once the server really has it
  portENTER_CRITICAL(&mux); S.online = ok; portEXIT_CRITICAL(&mux);
  if (!ok) return;
  JsonObject ses = r["session"];
  portENTER_CRITICAL(&mux);
  S.haveSession = !ses.isNull();
  if (S.haveSession) { strlcpy(S.status, ses["status"] | "", sizeof S.status); S.secondsLeft = ses["seconds_left"] | 0.0f; S.rxAt = millis(); if (!strcmp(S.status, "counting")) S.sawCounting = true; }
  portEXIT_CRITICAL(&mux);
  if (r["commands"].is<JsonArray>()) handleCommands(r["commands"].as<JsonArray>());
}

static void doButton(int kind) {
  portENTER_CRITICAL(&mux); double la = S.lat, lo = S.lon; float hd = S.heading; bool fix = S.fix; portEXIT_CRITICAL(&mux);
  char b[200];
  if (kind == 2) snprintf(b, sizeof b, "{\"tracker_id\":\"%s\",\"held_ms\":%lu}", GH_TRACKER_ID, (unsigned long)gh::HOLD_MS);
  else snprintf(b, sizeof b, "{\"tracker_id\":\"%s\",\"held_ms\":150,\"lat\":%.7f,\"lon\":%.7f,\"heading\":%s}", GH_TRACKER_ID, la, lo,
                hd >= 0 ? String(hd, 1).c_str() : "null");
  if (kind == 1 && !fix) { portENTER_CRITICAL(&mux); strlcpy(S.findMsg, "no GPS fix", sizeof S.findMsg); S.findValid = true; S.findAvail = false; S.findUntil = millis() + 6000; portEXIT_CRITICAL(&mux); return; }
  JsonDocument r;
  if (!httpPost("/api/device/button", String(b), r)) {
    portENTER_CRITICAL(&mux); strlcpy(S.note, kind == 2 ? "cancel: NO NETWORK" : "find: NO NETWORK", sizeof S.note); S.noteUntil = millis() + 5000; portEXIT_CRITICAL(&mux);
    return;
  }
  if (kind == 2) {
    portENTER_CRITICAL(&mux); strlcpy(S.note, (r["cancelled"] | false) ? "CANCELLED" : "nothing to cancel", sizeof S.note); S.noteUntil = millis() + 5000; S.haveSession = false; portEXIT_CRITICAL(&mux);
  } else {
    portENTER_CRITICAL(&mux);
    S.findValid = true; S.findStale = r["stale"] | false; S.findAvail = r["available"] | false; S.findDist = r["distance_m"] | 0.0f; S.findArrow = r["arrow"].isNull() ? -1 : (int)r["arrow"];
    strlcpy(S.findCard, r["cardinal"] | "", sizeof S.findCard); strlcpy(S.findMsg, r["reason"] | "", sizeof S.findMsg); S.findUntil = millis() + 8000;
    portEXIT_CRITICAL(&mux);
  }
}

static void netTask(void*) {
  unsigned long lastSync = 0;
  for (;;) {
    if (WiFi.status() != WL_CONNECTED) { WiFi.reconnect(); vTaskDelay(2000 / portTICK_PERIOD_MS); }
    int pb = S.pendingButton;
    if (pb) { S.pendingButton = 0; doButton(pb); }
    if (millis() - lastSync >= SYNC_MS || (S.pendingKind > 0 && millis() - lastSync >= 250)) { lastSync = millis(); doSync(); }
    vTaskDelay(20 / portTICK_PERIOD_MS);
  }
}

// ------------------------------------------------------------------ sensors
static void readGps() {
  while (Serial2.available()) gps.encode(Serial2.read());
  static unsigned long lastSample = 0;
  if (gps.location.isUpdated() || millis() - lastSample > 1500) {
    bool fix = gps.location.isValid() && gps.location.age() < 2500 && gps.speed.isValid();
    portENTER_CRITICAL(&mux);
    S.fix = fix;
    if (fix) { S.lat = gps.location.lat(); S.lon = gps.location.lng(); S.kmh = gps.speed.kmph(); }
    if (millis() - lastSample >= 900) {                      // ~1 Hz history for the interlock
      lastSample = millis();
      if (S.histN == 8) { for (int i = 1; i < 8; i++) { S.hist[i - 1] = S.hist[i]; S.histT[i - 1] = S.histT[i]; } S.histN = 7; }
      S.hist[S.histN].kmh = fix ? gps.speed.kmph() : 0; S.hist[S.histN].valid = fix; S.hist[S.histN].age_s = 0; S.histT[S.histN] = millis(); S.histN++;
    }
    portEXIT_CRITICAL(&mux);
  }
}

// Newest valid GPS readings -> "is it moving?". No fix counts as not moving (after a crash the GPS often drops).
static bool bikeNotMoving() {
  gh::SpeedSample tmp[8]; int n;
  unsigned long now = millis();
  portENTER_CRITICAL(&mux);
  n = S.histN;
  for (int i = 0; i < n; i++) { tmp[i].kmh = S.hist[i].kmh; tmp[i].valid = S.hist[i].valid; tmp[i].age_s = (now - S.histT[i]) / 1000.0f; }
  portEXIT_CRITICAL(&mux);
  return gh::not_moving(tmp, n);
}

static void tracker_event(int kind, float g) {               // fall (2) outranks a plain impact (1)
  if (kind > S.pendingKind) { S.pendingG = g; S.pendingKind = kind; }
  if (localEm.start(millis())) { S.sawCounting = false; portENTER_CRITICAL(&mux); strlcpy(S.note, "CRASH SENSED", sizeof S.note); S.noteUntil = millis() + 3000; portEXIT_CRITICAL(&mux); }
}

static void readImu() {                                      // MPU-6050 at 0x68, +-16 g range
  static bool init = false; static unsigned long last = 0;
  if (!init) { Wire.beginTransmission(0x68); Wire.write(0x6B); Wire.write(0); Wire.endTransmission(); Wire.beginTransmission(0x68); Wire.write(0x1C); Wire.write(0x18); Wire.endTransmission(); init = true; }
  if (millis() - last < 5) return;                            // ~200 Hz
  last = millis();
  Wire.beginTransmission(0x68); Wire.write(0x3B); if (Wire.endTransmission(false) != 0) return;
  if (Wire.requestFrom(0x68, 6) != 6) return;
  int16_t ax = (Wire.read() << 8) | Wire.read(), ay = (Wire.read() << 8) | Wire.read(), az = (Wire.read() << 8) | Wire.read();
  double v[3] = {ax / 2048.0, ay / 2048.0, az / 2048.0};      // 2048 LSB/g at +-16 g
  float g = sqrtf((float)(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]));
  unsigned long now = millis();

  // --- upright reference: average gravity over the first TILT_CAL_MS, only while the reading looks like 1 g (bike standing still)
  static double ref[3] = {0, 0, 0}, sum[3] = {0, 0, 0}; static int cnt = 0; static bool haveRef = false; static unsigned long calStart = 0;
  if (!haveRef) {
    if (!calStart) calStart = now;
    if (g > 0.9f && g < 1.1f) { for (int i = 0; i < 3; i++) sum[i] += v[i]; cnt++; } else { cnt = 0; sum[0] = sum[1] = sum[2] = 0; calStart = now; }   // disturbed: start again
    if (now - calStart >= TILT_CAL_MS && cnt > 50) { for (int i = 0; i < 3; i++) ref[i] = sum[i] / cnt; haveRef = true; }
  }
  // --- own impact sensor (>= 8 g twice in a row, as before) and the fall rule (hit >= 4 g, then lying tilted >= 65 deg for 2 s, not moving)
  static int over = 0; static float hitG = 0;
  over = (g >= IMPACT_G) ? over + 1 : 0;
  if (over >= 2) { tracker_event(1, g); over = 0; }            // two consecutive samples: ignore single-sample glitches
  if (g >= gh::FALL_IMPACT_G && g > hitG) hitG = g;
  static double sm[3] = {0, 0, 1}; static bool smInit = false;
  if (!smInit) { for (int i = 0; i < 3; i++) sm[i] = v[i]; smInit = true; }
  for (int i = 0; i < 3; i++) sm[i] += 0.2 * (v[i] - sm[i]);   // light smoothing so a bump does not fake a tilt
  float tilt = haveRef ? (float)gh::tilt_deg(ref, sm) : 0.0f;  // not calibrated yet => 0 => the fall rule cannot fire
  if (fallDet.update(now, g, tilt, bikeNotMoving())) { tracker_event(2, hitG > 0 ? hitG : g); hitG = 0; }
}

static void readCompass() {
  if (!USE_COMPASS) return;
  static unsigned long last = 0;
  if (millis() - last < 200) return;
  last = millis();
  Wire.beginTransmission(0x0D); Wire.write(0x00); if (Wire.endTransmission(false) != 0) return;
  if (Wire.requestFrom(0x0D, 4) != 4) return;
  int16_t x = Wire.read() | (Wire.read() << 8), y = Wire.read() | (Wire.read() << 8);
  float h = atan2f((float)y, (float)x) * 180.0f / PI; if (h < 0) h += 360.0f;
  portENTER_CRITICAL(&mux); S.heading = h; portEXIT_CRITICAL(&mux);   // needs hard/soft-iron calibration + a declination offset before it can be trusted
}

// ------------------------------------------------------------------ offline SOS by SMS (loop() only)
static void queueSos() {
  portENTER_CRITICAL(&mux); bool fix = S.fix; double la = S.lat, lo = S.lon; float v = S.kmh; portEXIT_CRITICAL(&mux);
  int hh = -1, mm = 0;
  if (gps.time.isValid()) { int m = (gps.time.hour() * 60 + gps.time.minute() + 330) % 1440; hh = m / 60; mm = m % 60; }   // UTC -> IST
  char text[200]; gh::sos_text(GH_RIDER_NAME, GH_BIKE_REG, fix, la, lo, hh, mm, v, text);
  int queued = 0;
  for (int i = 0; i < SMS_CONTACT_N; i++) if (sms.queue(SMS_CONTACTS[i], text)) queued++;
  Serial.printf("OFFLINE SOS: %d message(s) %s: %s\n", queued, USE_MODEM ? "queued for the modem" : "NOT sent (USE_MODEM is false)", text);
  portENTER_CRITICAL(&mux);
  strlcpy(S.note, USE_MODEM ? "SOS SMS SENDING" : "OFFLINE: no modem", sizeof S.note); S.noteUntil = millis() + 8000;
  portEXIT_CRITICAL(&mux);
}

// Non-blocking: reads whatever the modem sent, hands finished lines to the state machine, writes what it wants sent.
static void serviceModem() {
  if (!USE_MODEM) return;
  unsigned long now = millis();
  static char line[96]; static int len = 0;
  while (Serial1.available()) {
    int c = Serial1.read();
    if (c == '>' && len == 0) { sms.on_line(now, ">"); continue; }       // the "send the text now" prompt has no line ending
    if (c == '\n') { line[len] = 0; if (len) sms.on_line(now, line); len = 0; }
    else if (c != '\r' && len < (int)sizeof line - 1) line[len++] = (char)c;
  }
  const char* tx = sms.poll(now);
  if (tx) Serial1.print(tx);
}

static void serviceLocalEmergency() {
  // The server took over (it ran a countdown) and has since cancelled or escalated it: our own timer must not text anyone on top of that.
  portENTER_CRITICAL(&mux); bool counting = S.haveSession && !strcmp(S.status, "counting"); portEXIT_CRITICAL(&mux);
  if (localEm.active && S.sawCounting && !counting) { localEm.cancel(); S.sawCounting = false; }
  bool serverKnows = S.online && S.pendingKind == 0;          // the server got the event and is running the authoritative timer
  gh::LocalResult r = localEm.update(millis(), serverKnows);
  if (r == gh::LOCAL_SMS) queueSos();
  serviceModem();
}

#if GH_PROXIMITY_LOCK
class PhoneScanCb : public BLEAdvertisedDeviceCallbacks {
  void onResult(BLEAdvertisedDevice dev) override {
    if (dev.haveName() && dev.getName() == GH_PHONE_BLE_NAME) { portENTER_CRITICAL(&mux); prox.add(millis(), (float)dev.getRSSI()); portEXIT_CRITICAL(&mux); }
  }
};
static BLEScan* bleScan = nullptr;
static void bleStart() {
  BLEDevice::init("");
  bleScan = BLEDevice::getScan();
  bleScan->setAdvertisedDeviceCallbacks(new PhoneScanCb(), true);      // true = report every advertisement, not just the first
  bleScan->setActiveScan(false); bleScan->setInterval(100); bleScan->setWindow(99);
  bleScan->start(0, nullptr, false);                                   // 0 = scan forever
}
static void bleHousekeeping() {
  static unsigned long last = 0;
  if (bleScan && millis() - last > 10000) { last = millis(); bleScan->clearResults(); }     // stop the result list growing without bound
}
#endif

// ------------------------------------------------------------------ OLED
static const char ARROWS[8] = {'^', '/', '>', '\\', 'v', '/', '<', '\\'};     // crude; replace with bitmaps if you like
static void drawScreen() {
  portENTER_CRITICAL(&mux); Shared s = S; portEXIT_CRITICAL(&mux);    // copy (no strings are shared by pointer)
  unsigned long now = millis();
  oled.clearDisplay(); oled.setTextColor(SSD1306_WHITE); oled.setTextSize(1); oled.setCursor(0, 0);
  if (s.noteUntil > now) { oled.setTextSize(2); oled.println(s.note); }
  else if (s.findValid && s.findUntil > now) {
    oled.println("FIND PHONE");
    if (!s.findAvail) { oled.println(); oled.println(s.findMsg[0] ? s.findMsg : "unavailable"); }
    else {
      oled.setTextSize(3); oled.setCursor(0, 16); oled.print(s.findArrow >= 0 ? ARROWS[s.findArrow] : '?'); oled.setTextSize(2); oled.print(' ');
      if (s.findDist < 1000) { oled.print((int)(s.findDist + 0.5f)); oled.print(" m"); } else { oled.print(s.findDist / 1000.0f, 1); oled.print(" km"); }
      oled.setTextSize(1); oled.setCursor(0, 48); oled.print(s.findArrow >= 0 ? "arrow: relative to bike" : "no compass: toward "); if (s.findArrow < 0) oled.print(s.findCard);
      if (s.findStale) { oled.setCursor(0, 56); oled.print("(old phone position)"); }
    }
  } else if (s.haveSession && !strcmp(s.status, "counting")) {
    int left = (int)(s.secondsLeft - (now - s.rxAt) / 1000.0f + 0.999f); if (left < 0) left = 0;
    oled.println("!! EMERGENCY TIMER !!"); oled.setTextSize(3); oled.setCursor(10, 18); oled.printf("%02d:%02d", left / 60, left % 60);
    oled.setTextSize(1); oled.setCursor(0, 50); oled.println("HOLD BUTTON 3 s"); oled.println("TO CANCEL");
    if ((now / 500) % 2 == 0 && left <= 10) digitalWrite(PIN_BUZZER, HIGH); else digitalWrite(PIN_BUZZER, LOW);
  } else if (localEm.active && !(s.haveSession && !strcmp(s.status, "counting"))) {
    int left = (int)((localEm.left_ms(now) + 999) / 1000);
    oled.println("!! TRACKER TIMER !!"); oled.setTextSize(3); oled.setCursor(10, 18); oled.printf("%02d:%02d", left / 60, left % 60);
    oled.setTextSize(1); oled.setCursor(0, 50); oled.println(s.online ? "HOLD BUTTON 3 s" : "NO NET: will SMS"); oled.println("HOLD 3 s TO CANCEL");
  } else if (s.haveSession && !strcmp(s.status, "escalated")) {
    oled.println("ALERT SENT"); oled.println("Ambulance + contacts"); oled.println("called. Hold 3 s"); oled.println("if you are OK.");
  } else {
    oled.printf("RakshaRide  %s\n", s.relayCut ? "ENGINE CUT" : "engine ok");
    oled.printf("GPS: %s   net: %s\n", s.fix ? "ok" : "NO FIX", s.online ? "ok" : "OFFLINE");
    if (GH_PROXIMITY_LOCK) oled.printf("phone: %s\n", phoneNear() ? "near" : "FAR/unseen"); else oled.println();
    oled.println("Press: find phone"); oled.println("Hold 3 s: cancel");
    unsigned long h = button.held_ms(now); if (h) oled.printf("holding %.1f s", h / 1000.0f);
  }
  oled.display();
}

void setup() {
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  pinMode(PIN_BUZZER, OUTPUT); digitalWrite(PIN_BUZZER, LOW);
  pinMode(PIN_RELAY, OUTPUT); relayWrite(false);                  // boot with the engine ENABLED (relay de-energised)
  Serial.begin(115200);
  Serial2.begin(9600, SERIAL_8N1, PIN_GPS_RX, PIN_GPS_TX);
  if (USE_MODEM) Serial1.begin(115200, SERIAL_8N1, PIN_MODEM_RX, PIN_MODEM_TX);
  Wire.begin(PIN_SDA, PIN_SCL);
  oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  WiFi.mode(WIFI_STA); WiFi.begin(GH_WIFI_SSID, GH_WIFI_PASS);
#if GH_PROXIMITY_LOCK
  bleStart();
#endif
  xTaskCreatePinnedToCore(netTask, "net", 12288, nullptr, 1, nullptr, 0);   // network on core 0, buttons/display on core 1
}

void loop() {
  readGps(); readImu(); readCompass();
  serviceLocalEmergency();
#if GH_PROXIMITY_LOCK
  bleHousekeeping();
#endif
  bool pressed = digitalRead(PIN_BUTTON) == LOW;
  gh::ButtonEvent ev = button.update(millis(), pressed);
  if (ev == gh::BTN_SHORT) S.pendingButton = 1;
  else if (ev == gh::BTN_LONG) { S.pendingButton = 2; localEm.cancel(); beep(120); }     // the 3 s hold also stops the tracker's own timer
  static unsigned long lastDraw = 0;
  if (millis() - lastDraw >= 100) { lastDraw = millis(); drawScreen(); }
  delay(2);
}
