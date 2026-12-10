#pragma once
#include "Arduino.h"
#include "WiFiClientSecure.h"
struct HTTPClient { bool begin(WiFiClientSecure&, String) { return true; } bool begin(String) { return true; } void setTimeout(int) {} void addHeader(const char*, const char*) {}
  int POST(String) { return 200; } String getString() { return String(); } void end() {} };
