# RakshaRide — project report

**Event:** Road Safety Innovation Challenge & Hackathon 2027 (submissions 9–20 Dec 2026, shortlist 28 Dec, final pitch 9 Jan 2027)
**Theme:** 3 — Emergency Care that Saves Crash Victims
**Road users protected:** two-wheeler riders (and any vehicle occupant) on rural highways and ghat roads where help is far away and signal is weak
**Report date:** 17 Dec 2026 (3 days to the 20 Dec deadline)
**Folder:** `/home/user/goldenhour` (product name RakshaRide; the folder, database file and `GH_*` settings keep the old working name)

> **How to read this report.** Every claim is marked as **built and tested**, **built but never run on hardware**, **idea only**, or **not verified**. Nothing here has been tested on a real vehicle, a real crash, or a real emergency service. All ambulances, hospitals, cameras and "calls/SMS" are sample data or a simulated outbox.

---

## 1. The problem and the idea

On a rural road nobody may see a crash for a long time. RakshaRide shortens the time between **impact** and **an ambulance being sent**:

1. detect the crash (phone, and optionally a handlebar tracker),
2. give the rider a short window to cancel a false alarm (a **3-second hold**, so a bump in a pocket can't cancel),
3. if nobody cancels, alert the control room and the rider's contacts with position and (consented) medical details,
4. help the control room pick the nearest free ambulance and best-suited hospital.

## 2. What was built

### 2.1 Core app (Flask + SQLite, vanilla-JS PWA)
| Feature | Status |
|---|---|
| Phone crash detector (impact + was moving + abrupt stop + settled) with a rules version and experimental learned models; JS port runs on the phone, Python is the reference | Built, tested on **synthetic** data only |
| 20 s on-phone countdown fallback, offline retry queue, one-tap SMS fallback | Built, tested |
| Control room: incident map, ranked ambulances and hospitals, alert-to-dispatch time, hotspots, CSV export (no names/phones/medical) | Built, **sample data** |
| Public bystander report page (English / Tamil / Hindi), marked unverified | Built; Tamil/Hindi text is machine-written, **needs a native check** |
| Family live link and hospital pre-alert | Built, SMS to a **simulated** outbox |
| Camera integration | Built, tested against simulated feeds |

### 2.2 Rider accounts and the safety timer
- Sign-up, login, onboarding: basic details → **licence (DL or LL) confirming 18+** → vehicle → two emergency contacts → **mandatory medical details** → insurance (optional, a demo with invented plans).
- **Licence check** is a format/date sanity check only (state code, RTO, year, 7 digits, not expired, one licence per account). It is **not** verified with any government service.
- **90-second server-side timer** (`GH_SAFETY_S`) started by a crash, phone drop, unusual motion, or the tracker's impact/fall event. Because the clock is on the server, a broken phone or closed app changes nothing. Cancel only by holding **3 s** (enforced by the server).
- On expiry: control-room incident with medical note (only if consented) and **simulated** calls/SMS to 108 and contacts.
- **Engine cut-off** on by default once a tracker or the virtual bike is registered: the server only *asks*; the tracker cuts only when its own GPS **proves** the bike stopped (≥ 3 fixes in 4 s, all < 5 km/h, newest ≤ 2.5 s old; no fix never cuts). Relay is wired normally closed. A **virtual bike** demonstrates the software chain with no hardware.
- **Find my phone:** a short press on the handlebar button shows distance and direction on an OLED.

### 2.3 New this stretch
| Feature | What it does | Status |
|---|---|---|
| **Rename + redesign** | RakshaRide brand (`GH_APP_NAME`), teal→blue gradient, new logo, new home page, restyled sign-in and rider pages | Built; screenshots checked |
| **Dead-zone watch** | Rider enters stretch length and speed (e.g. 40 km at 40 km/h + 20 min buffer = alert after 1 h 20 min). Silence beyond that nudges contact 1 by SMS, then after a 10 min grace opens a **welfare-check incident** (never labelled a confirmed crash) with last position/heading/speed. Any later sign of life closes it and informs contacts. | Built, 12+1 tests, browser e2e |
| **Tracker fall rule** | Hit ≥ 4 g, then ≥ 65° off upright for 2 s while not moving → `fall` event → same server timer (`device_fall`, never auto-cancelled). Upright reference measured at power-on. | Logic parity-tested vs C++; sketch **never run**; thresholds are guesses |
| **Offline SOS by SMS** | Tracker runs its own 90 s countdown; if the server was not told, it texts `GH_SMS_CONTACTS` through an A7670C 4G modem with a map link. Non-blocking AT state machine with retries; stands down if the server took over; 3 s hold cancels. | Logic parity-tested; modem wiring **never connected** |
| **Phone-near restart lock** | Refuses `ignition_restore` unless Bluetooth signal says the phone is within ~2 m (`GH_PROXIMITY_LOCK=1`). | **Off by default** (a dead phone would keep the engine cut); needs a native/advertiser phone app |
| **Legal & compliance page** (`/legal`) | Data rights (DPDP Act), simulated 112/108, engine-cut cautions, radio/satellite rules, honest limits | Built; research-note items marked **not verified**; not legal advice |
| **Data deletion fix** | Account delete and export now include dead-zone watches | Fixed, tested |
| **Roadmap doc** | `docs/ROADMAP_CONNECTIVITY.md` | Written |

### 2.4 Hardware (ESP32 handlebar tracker)
Parts assumed: ESP32 DevKit, NEO-6M GPS, MPU-6050, SSD1306 OLED, button, buzzer, NC relay, optional compass, optional A7670C modem. The decision logic (`gh_logic.h`) is compiled with g++ and compared to the Python reference. **The sketch itself has only been type-checked against fake Arduino headers** (default build and with the proximity lock). It has **never been compiled for an ESP32 or run on hardware**.

## 3. Test results (17 Dec 2026)
- **238 tests pass** (full `pytest -q tests`, about 2 minutes; earlier in this work the count was 193). This includes the real-browser end-to-end flow, the parity tests for the firmware logic, the dead-zone tests and the tracker-simulator tests.
- Sketch type-check: OK (stub headers only).
- Earlier ML parity (JS vs Python): 360/360 (not re-run this stretch, ML code untouched).
- The simulated-data caveat is important: detector accuracy numbers come from traces generated by code I wrote from the same physics used to set thresholds. They show the code does what it was designed to do, **not** how it performs on real roads. Full numbers and limits are in `README.md` ("Results (honest)" and the learned-detector sections, including what failed).

## 4. The connectivity question (this session's discussion)
**Your situation:** no signal for about 40 km to the nearest coverage, an ESP32 (or ESP-12E) and a phone, and you need to **call or text** from inside the zone.

| Finding | Detail |
|---|---|
| **No ground-based link reaches out of a 40 km dead zone on its own.** | A phone or an ESP32 with a cellular modem still needs a tower. |
| **LoRa** | A single hop is realistically 3–10 km. Covering 40 km needs 3–4 solar repeaters plus an internet gateway. **You decided LoRa is not feasible.** |
| **Satellite** | The only route to a real call/text/alert from inside the zone. Options discussed: satellite phone, satellite messenger, Iridium Short Burst Data module for an ESP32, phone satellite SOS, 406 MHz PLB (manual), ISRO DAT-SG (needs permission). Regulatory status in India is **unverified** (your notes say messengers are not authorised and sat phones need a DoT licence/NOC). |
| **ESP-12E (ESP8266)** | Cannot run the current sketch (single core, one full UART, no Bluetooth, tight pins). A reduced port is possible. **ESP32 recommended** (similar price). |
| **Fleet device link** | `POST /api/fleet/position` (header `X-Fleet-Key`, ≤ 100 positions) and the Traccar/OsmAnd-style `GET /api/fleet/osmand/<key>`. Positions only: no engine-cut commands or crash events. Change `GH_FLEET_KEY` from the default `fleet-demo-key` before hosting. Tested with requests in that format, not a real vendor device. |
| **What is NOT solved** | Calling or texting out of the dead zone. No satellite hardware is connected, and nothing in the repo does it. |

**Honest pitch wording** that all the code supports: *live alert where there is signal; local alarm and a timer that escalates on silence where there isn't; satellite and passing-vehicle relays are the research direction.*

## 5. Honest limits (summary)
1. Firmware never built for or run on an ESP32; relay, modem, IMU, GPS, BLE untested; all thresholds are guesses.
2. Ambulances, hospitals, cameras, calls and SMS are simulated. **Nothing ever contacts 112/108/100.**
3. Detector numbers are from simulated data; no real-crash data exists in the repo.
4. Licence check is a sanity check, not verification.
5. Medical data is stored in plain SQLite: no encryption at rest, no retention limit, no grievance contact, no breach procedure (listed on `/legal`).
6. Dead-zone watch only detects silence and is late by design.
7. SMS from the tracker needs mobile signal at the crash spot, so it does not solve a true dead zone.
8. Phone-near lock needs a native app; off by default.
9. Regulatory claims (satellite, PLB, LoRa band, WPC/TEC/AIS-140, DPDP) come from your chat notes and my memory, were **not verified**, and are not legal advice.
10. The 8 IEEE papers in the roadmap doc are cited from the notes; **I have not read them**.
11. Tamil/Hindi strings and first-aid tips are unreviewed.

## 6. State of the work and what is left before 20 Dec
- **Nothing committed** since commit `a346a03` (you said "Not yet"). Uncommitted: licence/medical/engine cut-off, rename, redesign, dead-zone watch, tracker logic, legal page, docs. The project is currently shown as not a git repository in this environment: check before relying on version history, and note RideSafe (`/home/user/ridesafe`) has no repo.
- **Latest zip:** `dist/goldenhour_project.zip` (131 files, built 15 Dec). Not rebuilt since; the only files added after it are `docs/PROJECT_REPORT.md` and any edits made after the zip was sent. Rebuild before submitting.
- **Pitch deck** `docs/GoldenHour_pitch_deck.pptx` is **stale** (old name and design, no dead-zone/legal content). Rules: ≤ 10 slides, state theme and road users protected, report failures honestly, everything shown in the ≤ 2-min video must run from the repo. A Legal & Compliance slide is worth adding.
- **To do:** real-phone trial tables (the README has placeholders for them), put the GitHub link on the last slide, decide on the connectivity story (see section 4), record the demo video from what runs in the repo, check whether submitting both RakshaRide and RideSafe is allowed.
- **Hosting:** the app can run on any Python host (keep **one worker** because of SQLite; `Procfile` included). Phone motion sensors need HTTPS.

## 7. Suggested demo (≈ 2 minutes, all runnable from the repo)
1. Sign-up → licence → mandatory medical → virtual bike (≈ 30 s).
2. Phone drop with the bike moving: engine does **not** cut; bike stops: **ENGINE CUT OFF**; 2.5 s hold fails, 3 s hold cancels and restores.
3. Let a timer expire: incident appears in the control room with medical note; dispatch an ambulance; rider screen updates.
4. Dead-zone watch with the demo clock: overdue → nudge → welfare-check incident.
5. Tracker simulator: fall event with no phone → timer starts.
6. Close with the honest slide: what is simulated, what has never run on hardware, and satellite as the roadmap.

## 8. Where things are
| What | Where |
|---|---|
| Server | `app.py`, `riderkit.py`, `detector.py`, `hwlogic.py` |
| Phone app | `templates/`, `static/` (`rider.js`, `safety.js`, `zonewatch.js`, `detector.js`) |
| Firmware | `hardware/firmware/goldenhour_tracker/` (`.ino`, `gh_logic.h`, `secrets.example.h`) |
| Firmware tests/stubs | `hardware/test/` |
| Simulators | `integrations/device_simulator.py`, virtual bike in the app |
| Tests | `tests/` (including `tests/e2e/safety_flow.js`) |
| Docs | `README.md`, `hardware/README.md`, `docs/ROADMAP_CONNECTIVITY.md`, this report |
