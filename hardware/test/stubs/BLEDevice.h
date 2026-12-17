// Fake of the ESP32 BLE Arduino library (core 2.x style), ONLY to type-check the sketch. Encodes my assumptions about the API.
#pragma once
#include "Arduino.h"
class BLEAdvertisedDevice {
 public:
  bool haveName() { return false; }
  std::string getName() { return ""; }
  int getRSSI() { return -60; }
};
class BLEAdvertisedDeviceCallbacks {
 public:
  virtual ~BLEAdvertisedDeviceCallbacks() {}
  virtual void onResult(BLEAdvertisedDevice) {}
};
class BLEScan {
 public:
  void setAdvertisedDeviceCallbacks(BLEAdvertisedDeviceCallbacks*, bool = false) {}
  void setActiveScan(bool) {}
  void setInterval(int) {}
  void setWindow(int) {}
  bool start(int, void (*)(BLEScan*) = nullptr, bool = false) { return true; }
  void clearResults() {}
};
class BLEDevice {
 public:
  static void init(const char*) {}
  static BLEScan* getScan() { static BLEScan s; return &s; }
};
