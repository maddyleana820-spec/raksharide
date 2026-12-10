// Fake with the tiny ArduinoJson-7-like surface the sketch uses (type-check only; it parses nothing).
#pragma once
#include "Arduino.h"
struct JsonArray; struct JsonObject; struct JsonVariant;
struct JsonVariant {
  JsonVariant operator[](const char*) const { return JsonVariant(); }
  bool isNull() const { return true; }
  template <class T> bool is() const { return false; }
  template <class T> T as() const { return T(); }
  operator int() const { return 0; }
  operator JsonObject() const;
  operator bool() const { return false; }
};
template <class T> T operator|(const JsonVariant&, T d) { return d; }
inline const char* operator|(const JsonVariant&, const char* d) { return d; }
struct JsonObject : JsonVariant {};
inline JsonObject toObj(const JsonVariant&) { return JsonObject(); }
inline JsonVariant::operator JsonObject() const { return JsonObject(); }
struct JsonArray : JsonVariant { const JsonObject* begin() const { return nullptr; } const JsonObject* end() const { return nullptr; } };
struct JsonDocument : JsonVariant {};
struct DeserializationError { enum Code { Ok } c; bool operator==(Code x) const { return c == x; } };
inline DeserializationError deserializeJson(JsonDocument&, String) { return DeserializationError{DeserializationError::Ok}; }
