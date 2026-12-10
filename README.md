# GoldenHour — crash alert & ambulance dispatch for rural roads

**Theme:** 3 — *Emergency Care that Saves Crash Victims*
**Road users protected:** two-wheeler riders (and any vehicle occupant) on rural highways and ghat roads, where help is far away and mobile signal is weak.
**Submission:** Road Safety Innovation Challenge & Hackathon 2027

> Crash severity in India rose from 21.6 to 36.3 deaths per 100 accidents (2005 → 2024, figures from the hackathon brief). On a rural road nobody may see a crash for a long time. GoldenHour shortens the time between **impact** and **an ambulance being sent**.

## What it does

1. **Detects a crash on the rider's phone** (browser/PWA, no install, no extra hardware). A crash needs *all four*: a hard impact, the vehicle was moving, the GPS speed collapsed, and the phone is then still. This is what separates a crash from a dropped phone, a speed bump or a pothole.
2. **Gives the rider 20 seconds to cancel** ("I'm OK") so false alarms never reach the control room.
3. **Sends the alert even with no signal**: data first → automatic retry queue → one-tap **SMS fallback** (pre-filled text to the control-room number).
4. **Control-room dashboard** shows the incident on a map with the rider's blood group and contacts, **ranks the nearest available ambulances and the best-suited hospitals** (distance *and* trauma capability, weighted by severity) and tracks **alert-to-dispatch time**.
5. **Rider sees the response live**: "Ambulance AMB-01 dispatched, ETA ~14 min → hospital".

![control room](docs/control_room.png)

## Run it (2 minutes)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                                          # http://127.0.0.1:5000
```

* Rider app: `http://127.0.0.1:5000/rider`
* Control room: `http://127.0.0.1:5000/dispatch` — PIN **1234** (set `GH_PIN` to change)

**Try the whole flow without crashing:** open both pages, press **"Crash at 58 km/h"** in the simulator, wait for the countdown, and watch the incident appear in the control room → pick ambulance + hospital → **Dispatch** → the rider's screen updates.
The simulator feeds *synthetic* sensor data through the **same detector code** as real sensors; those alerts are tagged `SIM` everywhere.

Environment variables: `GH_PIN`, `GH_SECRET`, `GH_DB`, `GH_SMS_NUMBER` (see top of `app.py`).

### Test on a real phone
Phone motion sensors only work on **HTTPS**. Easiest options:
* a tunnel: `cloudflared tunnel --url http://localhost:5000` (or `ngrok http 5000`) and open the https link on the phone, or
* deploy (e.g. Render / PythonAnywhere; `Procfile` included, keep **1 worker** because of SQLite).

On iPhone, tap *Start trip monitoring* — it asks for motion permission. Use **Record** to capture a CSV and replay it with `python eval/replay_csv.py file.csv`.

## How the detector works (`detector.py` ↔ `static/detector.js`)

| Condition | Default | Rejects |
|---|---|---|
| Impact | ≥ 4 g | normal riding, braking |
| Was moving | GPS ≥ 20 km/h before impact | phone dropped while standing/walking |
| Stopped abruptly | speed fell ≥ 60 % within 4 s | speed bumps, potholes, phone thrown onto a car seat |
| Settled | phone still after impact | — |

No GPS fix → much stricter fallback (≥ 8 g and perfectly still), alert marked `confidence: low`.
The Python file is the reference; the JavaScript file is a port that runs on the phone. `eval/parity_check.js` confirms they give identical results (66/66 traces).

## Results (honest)

> **These numbers come from SIMULATED traces** that I generated from stated assumptions (`eval/traces.py`). They show the logic behaves as designed. **They are NOT real-world accuracy** and I have not tested on real crashes (nobody should). Real-phone trials are listed below as not yet done.

Reproduce: `python eval/run_eval.py --n 300 --seed 7` (full table in `eval/RESULTS.md`).

| Scenario (300 traces each) | Should alert? | GoldenHour | Impact-only baseline |
|---|---|---|---|
| Crash 45–90 km/h | yes | 100 % | 100 % |
| Crash 25–45 km/h | yes | 100 % | 100 % |
| **Low-speed fall 10–30 km/h** | yes | **47.7 %** | 82.3 % |
| Phone dropped, standing | no | 0 % | 99.3 % |
| Phone dropped, walking | no | 0 % | 99.3 % |
| Speed bump | no | 0 % | 33.0 % |
| Pothole | no | 0 % | 67.7 % |
| Emergency braking | no | 0 % | 0 % |
| Phone thrown on car seat | no | 0 % | 97.0 % |
| Normal ride | no | 0 % | 0 % |
| **Phone falls off mount while riding** | no | **100 % (false alarm)** | 100 % |

What this honestly tells us:
* The multi-signal rule cuts false alarms vs a simple "big spike = crash" app (62 % → 12.5 % across this scenario mix — a mix I chose, so read the rows, not the total).
* The high-speed 100 % is partly **by construction** (I wrote the crash traces to look like crashes).
* **Known failures:** (1) *phone falls off its mount and lies still* → false alarm every time (the 20 s cancel is the safety net); (2) *low-speed falls* (< 20 km/h) are missed about half the time — by design, to avoid false alarms; (3) GPS speed lags ~1 s and is poor in tunnels / deep ghat sections; (4) night, rain and rough road were modelled only as extra vibration noise, **not** tested for real.

**Real-phone trials (TO DO before submitting — fill in or delete this table):**

| Test (phone mounted / pocket) | Trials | Alerts raised |
|---|---|---|
| Drop on bed / floor, standing | _ | _ |
| Speed bump on a bike/car | _ | _ |
| Hard brake | _ | _ |
| Normal ride 10 min | _ | _ |

## Plan for the real world

* **Who uses it:** riders install nothing (PWA). The **control room** is a 108 / district emergency-response centre or a highway patrol / concessionaire control desk.
* **Pilot:** one corridor (e.g. the Mettupalayam–Coonoor–Ooty ghat road), a handful of ambulances, 100 volunteer riders (tour-bike renters, delivery riders).
* **What it takes to run:** one small server, an SMS gateway (per-message cost), an up-to-date hospital/ambulance register, dispatcher training, and a privacy notice (location + medical info are sensitive; stored only for the incident).
* **Going live (not done in this repo):** (1) connect an SMS provider in `notify()` for contact alerts and as the inbound webhook `POST /api/sms/inbound`; (2) replace the straight-line ETA with a routing engine (OSRM); (3) replace the sample hospital list with an official register; (4) a native Android app could send SMS silently and read sensors in the background (browsers cannot); (5) TLS + proper dispatcher accounts instead of a shared PIN; (6) hand-over to / integration with 112 / 108.

## Honest limitations of this prototype

* Hospitals and ambulances are **sample data** (`data/*.csv`), labelled as such; ETA is straight-line × 1.4 at 40 km/h, not live routing.
* The emergency-contact SMS is **logged, not sent** (shown as "simulated" in the UI).
* A browser cannot send SMS by itself: the SMS fallback opens the SMS app with the text ready and the rider must press send.
* The web page must stay open and the screen on while riding (Wake Lock requested; background sensing needs a native app).
* Severity from impact g and speed is a rough heuristic, not medical triage.
* No real-crash data was used or exists in this repo.

## Tests

```bash
pytest -q tests                              # 14 API tests (lifecycle, auth, validation, SMS, rate limit)
python eval/run_eval.py                      # synthetic evaluation
python eval/export_parity.py && node eval/parity_check.js   # JS == Python detector
```
End-to-end flow (simulator → countdown → control room → dispatch → rider status) was also driven with a headless browser.

## API (short)

| Method | Path | Who |
|---|---|---|
| POST | `/api/alerts` | rider (idempotent on `client_id`, so retries are safe) |
| GET | `/api/alerts/<id>/status` · POST `/cancel` | rider |
| POST | `/api/sms/inbound` (`From`, `Body: GH1 lat lon peak_g speed name`) | SMS gateway |
| GET | `/api/incidents` · `/api/resources` | dispatcher |
| POST | `/api/incidents/<id>/dispatch` · `/status` · `/api/demo/reset` | dispatcher |

## Credits

* [Flask](https://flask.palletsprojects.com/), SQLite — backend.
* [Leaflet 1.9.4](https://leafletjs.com/) (BSD-2, vendored in `static/vendor/leaflet`) and © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors — map.
* Browser APIs: DeviceMotion, Geolocation, Wake Lock, Service Worker.
* Statistics quoted from the Road Safety Hackathon 2027 brief (MoRTH 2024 data as cited there).
* All detector logic, synthetic traces and sample data were written for this project. No external datasets or ML models are used.
