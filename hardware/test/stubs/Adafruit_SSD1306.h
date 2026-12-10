#pragma once
#include "Arduino.h"
#include "Wire.h"
#define SSD1306_WHITE 1
#define SSD1306_SWITCHCAPVCC 2
struct Adafruit_SSD1306 : Print { Adafruit_SSD1306(int, int, TwoWire*, int) {} bool begin(int, int) { return true; } void clearDisplay() {} void display() {}
  void setTextColor(int) {} void setTextSize(int) {} void setCursor(int, int) {} void print(char) {} void print(int) {} void print(float, int) {} void print(const char*) {} };
