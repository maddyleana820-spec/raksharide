# GoldenHour handlebar tracker (prototype)

A small box on the handlebar that does four things the phone alone cannot:

1. **Knows where the bike is** (its own GPS) — so the app can link to the bike's position without the phone.
2. **Cuts the ignition, but only when the bike has stopped** (relay on the spark/ignition feed).
3. **Cancel button** — hold 3 s to say "I'm OK", even if the phone screen is broken or the phone is gone.
4. **Find my phone** — short press shows *distance and direction* to the phone on a 0.96" OLED.

It also has its own impact sensor, so a hard hit starts the emergency timer even if the phone is destroyed.

> ## Read this first: what is and is not verified
>
> | Part | Status |
> |---|---|
> | Decision logic (`gh_logic.h`): button debounce, short vs 3 s hold, stationary interlock, distance/bearing/arrow | **Tested.** Compiled with g++ and compared against the Python reference on generated cases (`tests/test_hw_logic.py`). |
> | Server side (timer, cancel, relay commands, escalation, find-phone API) | **Tested** (`tests/test_safety.py`, `test_device.py`, `test_fleet.py`). |
> | Whole chain with a software tracker (`integrations/device_simulator.py`) | **Tested** against the real API (`tests/test_tracker_sim.py`). |
> | `goldenhour_tracker.ino` (pins, I2C, HTTP, OLED drawing) | **Type-checked only**, against fake headers (`hardware/test/check_sketch.sh`). **Never built for an ESP32, never run on hardware.** |
> | Impact threshold (8 g), compass, GPS timing, relay wiring on a real bike | **Not tested.** The 8 g threshold is a guess; potholes can hit several g. Calibrate on a bench and a slow test ride before trusting it. |
>
> Treat the sketch as a starting point to bring up **on the bench, with the relay not connected to any vehicle.**

## The two things that make or break it

**1. The phone's hotspot is not a network for this device.** The sketch connects over Wi-Fi so you can prototype. But the case you care about is *the phone is broken or lost* — and then its hotspot is gone too, and the tracker cannot reach the server. For a real build, replace `httpPost()` with a cellular modem (A7670 / SIM7600 class, own SIM). Only `httpPost()` needs to change.
With no network the tracker still shows the screens and reads the button, but **cannot cancel**; the server's timer keeps running and **will alert**. That fails toward alerting, which is the safe direction, but it means a rider who is fine and offline gets a false alert.

**2. The ignition cut is dangerous if done wrong.** Read the next section before touching a vehicle.

## Ignition cut: how it is meant to work

* The relay is wired **normally closed (NC)** in series with the ignition feed. The coil is *energised only to cut*. If the box loses power, crashes, or its fuse blows, the contact closes and **the engine can run**. It can never be the reason an engine will not start.
* The server only **asks**. The tracker obeys only when `gh::interlock_ok()` says its **own GPS** has proven the bike is stopped: at least 3 valid readings in the last 4 s, all under 5 km/h, the newest no older than 2.5 s. No fix means **no cut**. Cutting a moving bike is the dangerous case; the interlock exists to prevent it, including when the phone sends a false "drop".
* Cutting is **opt-in per vehicle** in the app (off by default) and only for a registered tracker.
* Holding the button 3 s (or the app's cancel) restores the ignition. There is also a "Restore ignition" button in the app.

**Do not wire this yourself on a road vehicle.** Ignition systems differ (CDI, ECU, immobiliser, fuel-injected, EV with high voltage). Have a qualified mechanic identify the right wire, fit an inline fuse, and use a relay rated well above the load. Do not tap fuel-pump or ECU lines without the manufacturer's guidance. Check local rules, warranty and your insurance terms before modifying a vehicle. On electric bikes or anything above 12 V, do not attempt this at all without a qualified technician.

## Parts (prototype)

| Part | Notes |
|---|---|
| ESP32 DevKit (30/38-pin) | Needs the Arduino-ESP32 core |
| GPS module (NEO-6M / M8N) with antenna | Needs sky view; cold start can take a minute |
| SSD1306 0.96" I2C OLED | address 0x3C |
| MPU-6050 | own impact sensor, I2C 0x68, set to ±16 g |
| QMC5883L (optional) | compass for the arrow; mount level, calibrate, set declination |
| 1-channel relay module, **optocoupled**, contact rated ≥10 A | use the NC and COM terminals |
| Momentary push button, weatherproof | handlebar-reachable |
| Buzzer (active), 12 V→5 V buck converter, inline fuse, enclosure IP65 | |
| **LTE modem + SIM (for real use)** | see above |

## Wiring (matches the pins in the sketch)

| ESP32 | To |
|---|---|
| GPIO 21 / 22 | OLED, MPU-6050, (compass): SDA / SCL, 3.3 V, GND |
| GPIO 16 (RX2) / 17 (TX2) | GPS TX / GPS RX |
| GPIO 27 | button to GND (internal pull-up) |
| GPIO 26 | relay IN (check polarity: set `RELAY_ACTIVE_HIGH` so the contact is **closed with the ESP32 unplugged**) |
| GPIO 25 | buzzer |
| Relay NC + COM | in series with the ignition feed (mechanic) |

## Bench bring-up (relay NOT on a vehicle)

1. Register the tracker in the app (*Account → Tracker & engine cut-off*). The key is shown **once**. Put it in `secrets.h` (copy `secrets.example.h`; `secrets.h` is git-ignored).
2. Flash. OLED should show `GoldenHour engine ok`, `GPS`/`net` status.
3. With a meter on the relay's COM–NC contacts: **continuity with the board unpowered** (engine can run). Continuity must also be present on power-up before the sketch runs.
4. Take it outdoors for a GPS fix. Press the button briefly with the app open on a phone a few metres away: the OLED should show distance and an arrow/direction.
5. In the app, run *Phone dropped* (simulation). The OLED countdown should appear within ~2 s. **Hold 3 s**: it should cancel. Do not press for 90 s once, to see the alert (simulated calls in the control room).
6. Enable *engine cut-off* in the app, repeat step 5 and watch the relay: it must **not** click while you walk with the unit (speed above ~5 km/h) and **should** click once you stand still. If it ever clicks while moving, stop and report it.
7. Only after all of that, and with a mechanic, consider a vehicle.

## OLED screens (128×64)

```
GoldenHour  engine ok      !! EMERGENCY TIMER !!      FIND PHONE
GPS: ok   net: ok               01:12                   >  120 m
                                                        toward NE
Press: find phone          HOLD BUTTON 3 s
Hold 3 s: cancel           TO CANCEL
```

The arrow is relative to the bike's heading when a compass is fitted; without one the OLED shows only the compass direction ("toward NE") because GPS course is meaningless when standing still. `integrations/device_simulator.py` prints the same screens as text.

## Known limits

* GPS speed is noisy at a standstill; the interlock may refuse a cut it could safely have made. That is the safe direction.
* The compass has no tilt compensation and no calibration routine in the sketch.
* The sketch uses `setInsecure()` for TLS in the prototype (no certificate check). Pin the server certificate before any real use.
* If the phone's last position is old (the phone died), the OLED still points to where it *was*, and says so ("old position").
