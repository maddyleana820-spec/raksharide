// GoldenHour handlebar tracker - ESP32 (Arduino core) prototype firmware.
//
// !! STATUS: NOT COMPILED AND NOT RUN ON HARDWARE. !!
// The decision logic in gh_logic.h (button timing, stationary interlock, distance/direction) IS unit-tested on a PC against the
// Python reference. Everything in THIS file (pins, I2C, HTTP, OLED drawing, IMU threshold) is untested. Treat it as a starting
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

Adafruit_SSD1306 oled(128, 64, &Wire, -1);
TinyGPSPlus gps;
gh::ButtonFSM button;

// ------------------------------------------------------------------ shared state (loop task <-> network task)
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
struct Shared {
  bool fix = false; double lat = 0, lon = 0; float kmh = 0, heading = -1;
  gh::SpeedSample hist[8]; unsigned long histT[8]; int histN = 0;     // recent GPS speeds, timestamped with millis()
  volatile int pendingButton = 0;           // 0 none, 1 short, 2 long  (set by loop, consumed by net task)
  volatile float pendingImpactG = 0;        // >0 when the IMU saw an impact
  bool relayCut = false;
  // from the server
  bool haveSession = false; char status[16] = ""; float secondsLeft = 0; unsigned long rxAt = 0;
  bool findValid = false, findAvail = false, findStale = false; float findDist = 0; int findArrow = -1; char findCard[4] = ""; char findMsg[24] = ""; unsigned long findUntil = 0;
  char note[24] = ""; unsigned long noteUntil = 0;
  bool online = false;
} S;

static inline void relayWrite(bool cut) {
  digitalWrite(PIN_RELAY, (cut == RELAY_ACTIVE_HIGH) ? HIGH : LOW);
  portENTER_CRITICAL(&mux); S.relayCut = cut; portEXIT_CRITICAL(&mux);
}

static void beep(int ms) { digitalWrite(PIN_BUZZER, HIGH); delay(ms); digitalWrite(PIN_BUZZER, LOW); }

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
      relayWrite(false);
      snprintf(ack, sizeof ack, "{\"tracker_id\":\"%s\",\"command_id\":%d,\"ok\":true,\"detail\":\"relay closed\"}", GH_TRACKER_ID, id);
    } else continue;
    JsonDocument r; httpPost("/api/device/ack", String(ack), r);
  }
}

static void doSync() {
  String body = baseBody();
  float g = S.pendingImpactG;
  if (g > 0) { char e[60]; snprintf(e, sizeof e, ",\"event\":{\"type\":\"impact\",\"peak_g\":%.1f}", g); body += e; S.pendingImpactG = 0; }
  body += "}";
  JsonDocument r;
  bool ok = httpPost("/api/device/sync", body, r);
  portENTER_CRITICAL(&mux); S.online = ok; portEXIT_CRITICAL(&mux);
  if (!ok) return;
  JsonObject ses = r["session"];
  portENTER_CRITICAL(&mux);
  S.haveSession = !ses.isNull();
  if (S.haveSession) { strlcpy(S.status, ses["status"] | "", sizeof S.status); S.secondsLeft = ses["seconds_left"] | 0.0f; S.rxAt = millis(); }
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
    if (millis() - lastSync >= SYNC_MS || S.pendingImpactG > 0) { lastSync = millis(); doSync(); }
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

static void readImu() {                                      // MPU-6050 at 0x68, +-16 g range
  static bool init = false; static unsigned long last = 0;
  if (!init) { Wire.beginTransmission(0x68); Wire.write(0x6B); Wire.write(0); Wire.endTransmission(); Wire.beginTransmission(0x68); Wire.write(0x1C); Wire.write(0x18); Wire.endTransmission(); init = true; }
  if (millis() - last < 5) return;                            // ~200 Hz
  last = millis();
  Wire.beginTransmission(0x68); Wire.write(0x3B); if (Wire.endTransmission(false) != 0) return;
  if (Wire.requestFrom(0x68, 6) != 6) return;
  int16_t ax = (Wire.read() << 8) | Wire.read(), ay = (Wire.read() << 8) | Wire.read(), az = (Wire.read() << 8) | Wire.read();
  float g = sqrtf((float)ax * ax + (float)ay * ay + (float)az * az) / 2048.0f;   // 2048 LSB/g at +-16 g
  static int over = 0;
  over = (g >= IMPACT_G) ? over + 1 : 0;
  if (over >= 2 && S.pendingImpactG == 0) { S.pendingImpactG = g; over = 0; }     // two consecutive samples: ignore single-sample glitches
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
  } else if (s.haveSession && !strcmp(s.status, "escalated")) {
    oled.println("ALERT SENT"); oled.println("Ambulance + contacts"); oled.println("called. Hold 3 s"); oled.println("if you are OK.");
  } else {
    oled.printf("GoldenHour  %s\n", s.relayCut ? "ENGINE CUT" : "engine ok");
    oled.printf("GPS: %s   net: %s\n", s.fix ? "ok" : "NO FIX", s.online ? "ok" : "OFFLINE");
    oled.println(); oled.println("Press: find phone"); oled.println("Hold 3 s: cancel");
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
  Wire.begin(PIN_SDA, PIN_SCL);
  oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  WiFi.mode(WIFI_STA); WiFi.begin(GH_WIFI_SSID, GH_WIFI_PASS);
  xTaskCreatePinnedToCore(netTask, "net", 12288, nullptr, 1, nullptr, 0);   // network on core 0, buttons/display on core 1
}

void loop() {
  readGps(); readImu(); readCompass();
  bool pressed = digitalRead(PIN_BUTTON) == LOW;
  gh::ButtonEvent ev = button.update(millis(), pressed);
  if (ev == gh::BTN_SHORT) S.pendingButton = 1;
  else if (ev == gh::BTN_LONG) { S.pendingButton = 2; beep(120); }
  static unsigned long lastDraw = 0;
  if (millis() - lastDraw >= 100) { lastDraw = millis(); drawScreen(); }
  delay(2);
}
