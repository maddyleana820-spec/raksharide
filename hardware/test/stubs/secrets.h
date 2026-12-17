// Copy to secrets.h (which is git-ignored) and fill in. NEVER commit real values.
#pragma once
#define GH_WIFI_SSID   "your-hotspot-or-wifi"     // PROTOTYPE ONLY: see hardware/README.md - a phone hotspot dies with the phone
#define GH_WIFI_PASS   "your-password"
#define GH_BASE_URL    "https://your-goldenhour-host"   // no trailing slash. HTTPS strongly recommended.
#define GH_TRACKER_ID  "GH-XXXXXXXX"                    // shown once in the app: Account -> Tracker & engine cut-off
#define GH_TRACKER_KEY "paste-the-key-shown-once"
#define GH_RIDER_NAME  "Rider Name"                      // used ONLY in the offline SOS text message (ASCII, max 20 chars shown)
#define GH_BIKE_REG    "TN00AB0000"                      // ditto, max 12 chars
#define GH_SMS_CONTACTS { "+910000000000" }              // numbers texted when the tracker sees a crash and the server cannot be reached. Needs USE_MODEM.
#define GH_PHONE_BLE_NAME "RakshaRidePhone"              // only for -DGH_PROXIMITY_LOCK=1: the Bluetooth name your phone advertises (e.g. via nRF Connect)
