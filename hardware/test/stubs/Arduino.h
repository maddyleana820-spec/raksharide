// Minimal fake of the Arduino-ESP32 core: ONLY to type-check the sketch on a PC. Encodes my assumptions about the API, nothing more.
#pragma once
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <math.h>
#include <string>
#include <cstdarg>
#define HIGH 1
#define LOW 0
#define INPUT_PULLUP 2
#define OUTPUT 3
#define PI 3.14159265f
#define SERIAL_8N1 0
#define WL_CONNECTED 3
#define WIFI_STA 1
#define portTICK_PERIOD_MS 1
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
inline void portENTER_CRITICAL(portMUX_TYPE*) {}
inline void portEXIT_CRITICAL(portMUX_TYPE*) {}
inline unsigned long millis() { return 0; }
inline void delay(unsigned long) {}
inline void pinMode(int, int) {}
inline void digitalWrite(int, int) {}
inline int digitalRead(int) { return 1; }
inline void vTaskDelay(int) {}
inline void xTaskCreatePinnedToCore(void (*)(void*), const char*, int, void*, int, void*, int) {}
inline size_t strlcpy(char* d, const char* s, size_t n) { if (n) { strncpy(d, s, n - 1); d[n - 1] = 0; } return strlen(s); }
class String {
 public:
  std::string s;
  String() {}
  String(const char* c) : s(c) {}
  String(float v, int d) { char b[32]; snprintf(b, sizeof b, "%.*f", d, v); s = b; }
  String operator+(const String& o) const { String r; r.s = s + o.s; return r; }
  String operator+(const char* o) const { String r; r.s = s + o; return r; }
  String& operator+=(const char* o) { s += o; return *this; }
  const char* c_str() const { return s.c_str(); }
  bool startsWith(const char* p) const { return s.rfind(p, 0) == 0; }
};
struct Print { void print(...) {} void println(...) {} void printf(const char*, ...) {} };
struct HardwareSerial : Print { void begin(...) {} int available() { return 0; } int read() { return 0; } };
extern HardwareSerial Serial, Serial1, Serial2;
