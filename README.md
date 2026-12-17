# RakshaRide — crash alert & ambulance dispatch for rural roads

**Theme:** 3 — *Emergency Care that Saves Crash Victims*
**Road users protected:** two-wheeler riders (and any vehicle occupant) on rural highways and ghat roads, where help is far away and mobile signal is weak.
**Submission:** Road Safety Innovation Challenge & Hackathon 2027

> Crash severity in India rose from 21.6 to 36.3 deaths per 100 accidents (2005 → 2024, figures from the hackathon brief). On a rural road nobody may see a crash for a long time. RakshaRide shortens the time between **impact** and **an ambulance being sent**.

## What it does

1. **Detects a crash on the rider's phone** (browser/PWA, no install, no extra hardware). A crash needs *all four*: a hard impact, the vehicle was moving, the GPS speed collapsed, and the phone is then still. This is what separates a crash from a dropped phone, a speed bump or a pothole.
2. **Gives the rider 20 seconds to cancel** ("I'm OK") so false alarms never reach the control room.
3. **Sends the alert even with no signal**: data first → automatic retry queue → one-tap **SMS fallback** (pre-filled text to the control-room number).
4. **Control-room dashboard** shows the incident on a map with the rider's blood group and contacts, **ranks the nearest available ambulances and the best-suited hospitals** (distance *and* trauma capability, weighted by severity) and tracks **alert-to-dispatch time**.
5. **Rider sees the response live**: "Ambulance AMB-01 dispatched, ETA ~14 min → hospital".
6. **Anyone can report a crash** at `/report` (no app, no login; English / தமிழ் / हिन्दी). It is queued as *unverified* until a rider alert or a camera agrees.
7. **Family live link + hospital pre-alert**: the emergency contact's SMS carries a `/track/<token>` link (status only, no personal data); when the dispatcher
   assigns a hospital it is sent a pre-alert (severity, ETA, blood group). Both SMS go to the *simulated* outbox in this build.
8. **Control-room extras**: crash-hotspot layer (cells with ≥ 2 real incidents), CSV export without names or phone numbers, camera feed, duplicate warnings.
9. **Rider accounts + safety timer + handlebar tracker** (new, see [below](#rider-accounts-safety-timer--handlebar-tracker)): sign-up/login, profile (vehicle, contacts, optional medical and insurance), a **90-second server-side timer** started by a crash, a phone drop, unusual motion or the bike's own impact sensor, cancelled only by **holding a button 3 seconds**, otherwise the ambulance line and the contacts are alerted. Optional ignition cut-off (only for a stopped bike) and a "find my phone" OLED.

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

**Name.** The product is called **RakshaRide** (the project folder, database file and `GH_*` variables keep the old working name *goldenhour* so nothing breaks). To rename it, set `GH_APP_NAME` (UI, page titles and SMS texts follow); the installable-app name in `static/manifest.json`, the OLED line in the firmware/simulator and the README titles are plain text to edit by hand.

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

| Scenario (300 traces each) | Should alert? | RakshaRide | Impact-only baseline |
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

## Learned detectors (experimental, opt-in)

The rule detector misses crashes that don't look like a textbook crash (low-speed falls, riders who slide). So there are two optional
**small neural networks** (three generations, below) that score every impact ≥ 3 g (13 features of the 6 s before / 4 s after), followed by a physical gate
("GPS says you weren't moving → no alert"). Pick one in the rider app under *Crash detector*. **Rules stay the default.**
Code: `ml/` (training in PyTorch, scikit-learn baselines), `static/mldetector.js` (browser port, no ML library at runtime),
`static/ml_model_v1.json` / `ml_model.json` / `ml_model_v3.json` (weights). Full tables: [`ml/RESULTS.md`](ml/RESULTS.md) (v1, v2) and [`ml/RESULTS_v3.md`](ml/RESULTS_v3.md).

* **v1** — one 13→16→8→1 net, trained on 800 simulated traces per scenario in a narrow range of sensor conditions.
* **v2 ("trained more")** — 5-net ensemble (hidden size chosen on validation), 2.5× more data, and a **wide** range of conditions:
  weak/strong sensor mounting, noise, smoothing, accelerometer saturation at 8–16 g, GPS noise up to 3.5 km/h, lag up to 2 s, 30% dropouts.

**Everything below is on SYNTHETIC data that I generated. There is no real crash data in this project.**

| Synthetic test (crash recall / false alarms on 10 everyday events) | Rules | Learned v1 | Learned v2 |
|---|---|---|---|
| Normal conditions | 76.5% / 0% | 94.8% / <0.1% | 94.8% / <0.1% |
| Shifted conditions (weak sensor, noisy GPS) | 33.0% / 0% | 68.8% / 0.2% | **80.8%** / 0.3% |
| *Unseen* harsher conditions (heavy smoothing, 6–8 g saturation, lag ~2.5 s, 50% GPS dropouts) | 3.4% / <0.1% | 12.8% / 0% | **18.2%** / 0.1% |
| Low-speed fall, normal conditions | 45.2% | 82.5% | 82.5% |

What the extra training did and did not buy (read this part):

* **Better with a poor sensor/GPS** (shifted 68.8% → 80.8%, unseen 12.8% → 18.2%) — but still low in absolute terms. Under heavy damping a
  3–6 g crash never reaches the 3 g trigger, so no impact-based method can see it. That is a physical limit, not a tuning problem.
* **Worse on situations it never saw.** Retrained *without* speed bumps, v2 false-alarms on 28% of them (v1: 1.2%); without rough road, 26% (v1: 0%).
  Wider sensor training bought sensitivity and cost safety against novel everyday events. **Both models are therefore opt-in; v1 is the safer.**
  On my pre-set adoption rules v1 passes all 8, v2 fails 2.
* **I changed the rules mid-way, and you should know:** after v2 first failed the held-out-family check I added a per-family false-alarm cap (≤3%)
  to the threshold choice. That helped normal and shifted tests but not held-out families, so those held-out numbers are no longer a clean pre-registered test.
* **Partly circular.** My generator makes training and test traces. "Unseen" conditions are outside v2's training *range*, not a different physics.
* **Cannot be solved with this sensor alone:** a phone that flies off the mount and a real crash look identical to the phone (`phone_off_mount`
  alerts 100% for every detector). A **camera event** is the natural second opinion for that case (below) — untested on real footage.
* The gate costs recall on falls that start below 15 km/h (100% → 82.5%) but removed 85–92% false alarms on phone drops in held-out tests.

### v3 — more features, harder look-alikes, tested on held-out families

* **9 extra "shape" features** (22 total): number of impact peaks, gap between peaks, time to stillness, deceleration rate, impact energy vs. the quiet before it,
  pre-impact build-up, peak jerk, time above 1.5 g, speed trend after the impact.
* **5 more simulated families** (20 total): `crash_rollover` (a crash) and four look-alikes that fooled v1/v2: `speed_bump_series`, `curb_hit`,
  `railway_crossing`, `emergency_stop_jolt`. These are my own assumptions about what such traces look like.
* **7-net ensemble**, 2000 traces per family, same wide training range, threshold chosen on validation only (same ≤2% mean / ≤3% per-family rule).

Numbers (synthetic; 20-family test set, so **not comparable** with the 15-family table above; full tables in `ml/RESULTS_v3.md`):

| | Rules | v1 | v2 | v3 |
|---|---|---|---|---|
| Normal conditions: crash recall / false alarms | 68.9% / 1.4% | 96.5% / **9.6%** | 95.4% / **8.6%** | 96.5% / 0.1% |
| Shifted: recall / false alarms | 30.2% / <0.1% | 73.5% / 1.1% | 82.8% / 1.3% | **86.0%** / 0.8% |
| *Unseen* harsher conditions: recall | 3.1% | 11.0% | 17.0% | **25.9%** |

* **v1 and v2 look worse here only because the test now contains look-alikes they never trained on** (e.g. v2 false-alarms on 78% of `emergency_stop_jolt`,
  25% of `railway_crossing`). That is a real finding about v1/v2, but note the new families are my own invention.
* **The ablation says the features, not the bigger ensemble, did the work.** A v2 recipe retrained on all 20 families with 13 features also drops false alarms to <0.1%
  but reaches only 12.9% on unseen conditions; adding the 9 features gives 25.9% (a gradient-boosting model on the same 22 features gets 26.5%).
* **v3 still FAILS my own adoption rules** (2 of 8: false alarms on *unseen non-crash families*). Leave-one-family-out, retrained without that family: speed bump 15.8% false alarms
  (v2 recipe: 1.5%), rough road 5.0% (0.2%), kerb hit 3.0% (0.5%), `emergency_stop_jolt` 76.8% (77.8%); better on held-out crashes (low-speed 71.8% vs 49.2%,
  rollover 77.8% vs 53.5%) and on railway crossings (2.8% vs 44.5%). **Mixed, not a clear win — which is why rules stay the default and v3 is a third opt-in.**
* A hard emergency stop that jolts the phone is indistinguishable from a crash to every learned model here; only the rules (17.8%) and extra signals do better.
* The 15 km/h gate costs v3 about 15 points on low-speed crashes (99.0% without the gate, 83.8% with), in exchange for fewer false alarms on drops. Permutation importance puts
  `n_peaks` and `speed_before` on top; correlated features share credit, so treat the ranking loosely.
* v3's validation threshold is low (0.26); a different validation draw could move it.

### "Train it more until it passes all 8" — what I tried, and why v3 still fails (v4 = tried, NOT shipped)

Details and tables: [`ml/RESULTS_v4.md`](ml/RESULTS_v4.md); code: `ml/train_v4.py`. I did not change the 8 criteria to make a model pass.

* **More data and a bigger search did not help.** 4000 traces per family, 10-net ensembles, 4 sizes × 2 training lengths: still fails. The failures are about families the model has *never seen*, and more of the same data does not teach it those.
* **3 extra features ("was it already slowing before the jolt?") made it worse** (some held-out families went from 10% to 46% false alarms), so they were dropped. Gradient boosting with monotonic constraints was no better.
* **A physical "stop gate" helped the look-alikes but cost too much recall, so I did not ship it.** Rule: no alert unless afterwards GPS speed at least halved (or the phone went quiet). It cut held-out false alarms (speed bump 11.8% → 0.2%, rough road 4.4% → 0%), but with a degraded phone it vetoes real crashes: crash recall **84.8% → 69.6%** (shifted) and **27.3% → 9.2%** (unseen conditions). I first judged it on clean data only, where it looked free (98.9% → 98.3% ceiling), and the full run showed otherwise.
* **Two held-out families still fail:** `speed_bump_series` (15.1%, limit 15%) and `emergency_stop_jolt` (74%). A hard stop that ends in a jolt looks like a crash once it is over; the only difference is that the vehicle was already slowing, and a phone's 1 Hz GPS is too slow to show it.
* **What would honestly change the verdict:** (a) real recorded rides and falls, (b) a second signal such as a camera (already integrated) for exactly the ambiguous cases, (c) agreeing, *before* seeing results, to treat the hard-stop jolt as an ambiguous case like `phone_off_mount`. Doing (c) now would be a goalpost move, so I report the failure instead.

Reproduce: `pip install torch scikit-learn` (training only), then `python -m ml.train` (v2, ~2 min on CPU) or `python -m ml.train_v3` (~6 min). Check the browser port with
`python -m ml.parity_export && node ml/parity_check.js` (360/360 traces over all 20 families and all three models identical to Python, max probability difference 1e-15).
The server records which detector raised each alert (`detector`, `ml_prob`) and the control room shows it.

## Camera integration

Two ways a camera can take part — both give the dispatcher **evidence**; neither decides that a crash happened.

1. **Roadside cameras / CCTV / ATMS / video-analytics systems → webhook.** `POST /api/camera/events` with header `X-Camera-Key`
   (env `GH_CAMERA_KEY`, default `camera-demo-key` — change it; set it empty to switch the API off):

```bash
curl -X POST http://localhost:5000/api/camera/events -H "Content-Type: application/json" -H "X-Camera-Key: camera-demo-key" \
  -d '{"camera_id": 1, "event_type": "collision", "confidence": 0.86, "snapshot_jpeg_b64": "<base64 JPEG, max 150 KB>"}'
```

   `event_type`: `collision`, `pedestrian_down`, `fire_smoke` (can open an incident), `stopped_vehicle`, `wrong_way`, `congestion` (logged only).
   **Fusion rules** (`app.py`, `cameras.py`): an event within 400 m and 3 min of an open rider/SMS alert **corroborates** it (a "confirmed" badge, no duplicate);
   a second event from the same camera merges; a serious event (≥ 60% confidence) with no rider alert opens a **"camera-detected — verify"** incident
   marked *unverified*; anything else is only logged. Cameras are registered in `data/cameras.csv` (**invented sample positions**) or `POST /api/cameras`.
2. **The rider's own phone camera (opt-in, off by default).** The rear camera keeps only the latest frame in memory; **one** still is attached to the alert
   if (and only if) an alert goes out. Nothing is recorded or uploaded while riding. Shown to the dispatcher only (`/api/snapshots/<id>` needs the PIN).

**Video worker** — `integrations/camera_worker.py` reads anything OpenCV can open (RTSP / ONVIF stream URL, MJPEG, a file, a webcam) and posts events:

```bash
python integrations/camera_worker.py --demo collision_tbone --dry-run          # synthetic clip, no camera needed
python integrations/camera_worker.py --source rtsp://user:pass@10.0.0.5/stream1 --camera-id 1 --server http://localhost:5000
```

It uses classical computer vision (background subtraction + a tiny tracker): *two vehicles merge, had been moving fast, then stay still* → `collision`.
**Honest limits:** it was tested only on **synthetic rectangles** ([`eval/CAMERA_RESULTS.md`](eval/CAMERA_RESULTS.md), 40 clips per scenario): rear-end 90%, T-bone 100%,
**low-contrast vehicles 10%**, and 0% false alerts for overtaking, queues, lighting drift and a car stopping (3 of 7 scenarios shown with 0/40, i.e. "below ~7%", not "zero").
It has **not** been run on a real camera: rain, night glare, shadows, occlusion, camera shake and dense traffic are untested. For real use, replace `SceneAnalyzer`
with a proper vehicle detector and keep the webhook. The API/fusion path is tested end to end (worker → HTTP → incident with snapshot).

## Rider accounts, safety timer & handlebar tracker

**Flow.** `/account/signup` → `/onboarding` (basic details → **licence (DL or LL)** → vehicle → personal + two emergency contacts → **medical (mandatory)** → insurance *(have it / see sample plans / skip: the only optional step)*) → `/rider`. `/rider?guest=1` is the old no-account demo.

**The timer.** A *crash*, a *phone drop* (free fall, then impact), *unusual motion* (sustained violent movement), or the tracker's *own impact sensor* starts a **90 s timer on the server** (`GH_SAFETY_S`). The phone shows a countdown and a big button; **holding it 3 s** cancels (a shorter press is rejected by the server, not just the page). The same hold on the **handlebar button** cancels too. If nobody holds for 90 s the server opens a control-room incident (source *safety timer*, medical note included only if the rider consented) and places **simulated** voice calls to 108 and both contacts and SMS to the second contact.
Because the clock is on the server, **a broken phone screen, a closed app or a dead phone changes nothing**: the deadline passes and the alert goes out. A phone drop or "unusual" start is cancelled automatically if the bike keeps going at ≥ 15 km/h for ≥ 20 s (the phone fell off, the rider is fine); a crash or tracker impact is never auto-cancelled.
If the phone has **no signal** when it detects the event it cannot start the server timer, so it falls back to the on-phone 20 s countdown with the queued alert + SMS option.

**Ignition cut (on by default once a tracker or the virtual bike is registered; the rider can switch it off).** The server only *asks*. The tracker's relay cuts **only if its own GPS shows the bike is stopped** (≥ 3 fixes in 4 s, all < 5 km/h, newest ≤ 2.5 s old; no fix ⇒ never). The relay is wired normally-closed so a dead tracker never stops an engine. Holding the button restores it. Wiring a relay into an ignition is a job for a mechanic: see [`hardware/README.md`](hardware/README.md).

**Find my phone.** The phone reports its position every ~8 s while monitoring. A *short press* on the handlebar button asks the server and shows **distance and direction** on a 0.96" OLED (arrow relative to the bike's heading if a compass is fitted, otherwise a compass direction). `integrations/device_simulator.py` prints the same screens.

**Bike position.** From the tracker's GPS, or from an existing fleet / locator system: `POST /api/fleet/position` (header `X-Fleet-Key`, ≤ 100 positions) or the Traccar/OsmAnd-style `GET /api/fleet/osmand/<key>?id=…&lat=…&lon=…&speed=<knots>`.

**Licence check (what it does and does not prove).** The rider chooses DL or LL, enters the number and expiry and ticks "I am 18 or older". The server checks: DL format (state code, RTO, year, 7 digits; older formats are rejected in this prototype), not expired, the year in the number is not before the rider's 16th birthday, one licence per account, and that the date of birth already makes them 18+. **It does not check with any transport authority**, so a made-up but well-formed number passes, and a licence never proves age on its own (a learner's licence can be issued before 18 for some vehicles). The number is stored for the account only, shown masked, left out of the data export and never sent to the control room. A real service would verify through an authorised government or DigiLocker service.

**Medical details are mandatory.** Blood group (or "I don't know"), allergies and conditions (write None if none) and the consent tick must all be given; there is no skip, and consent cannot be withdrawn while the account is used (delete the account instead). Anyone who skipped it in the earlier version is sent back to fill it in. Making this a condition of the service is a product choice that should have a legal review before a real launch.

**Engine cut-off without hardware: the virtual bike.** `Use the virtual bike` (onboarding or the rider page) registers a software stand-in for the tracker. You pick *Moving 40 km/h* or *Stopped*; it sends a reading each second and applies the same "proven stopped" rule as the real tracker (≥ 3 readings in 4 s, all < 5 km/h). With a phone drop running: *Moving* → the app shows `CUT REQUESTED - waiting for the bike to stop` and never cuts; *Stopped* for ~3 s → `ENGINE CUT OFF`; holding the cancel button 3 s → `ENGINE RUNNING`. This proves the **software chain**. It does not prove that a relay on a real bike cuts a real ignition: that part has not been built or tested. The cut-off is on by default for a registered tracker (the rider can switch it off); the honest cost is that a *false* start while stopped at a red light stalls the bike until the rider holds the button 3 s.

**Dead-zone watch ("I'm entering a stretch with no signal").** On the rider page the rider enters the stretch length and usual speed (e.g. 40 km at 40 km/h) and the app shows the alert time: *expected time + buffer* (40 km / 40 km/h + 20 min = 1 h 20 min). Any sign of life (phone position, tracker sync, a safety-timer call) resets it. If nothing is heard for longer, the second contact gets a **nudge SMS**; after a further **10 min grace** a **welfare-check incident** ("OVERDUE RIDER: silent N min, last heard at HH:MM heading NE at 42 km/h", medical note only if consented) goes to the control room, never labelled a confirmed crash. If the rider is heard again afterwards the incident note says so and contacts are told. **What it cannot do:** it only notices *silence*, later than a live alert; it cannot tell a crash from a flat battery, and in a real dead zone nothing can leave the bike. Code: `riderkit.py` (`zone_*`), `static/zonewatch.js`, tests `tests/test_zone.py`. A demo mode shortens the clocks for simulated riders only.

**Tracker: tilt/fall rule, offline SMS, phone-near lock (logic tested on a PC; wiring never run on hardware).**
* *Fall rule* (`hwlogic.FallDetector` ↔ `gh_logic.h`): a hit ≥ 4 g, then the bike lies ≥ 65° off upright for 2 s while not moving → the tracker sends a `fall` event, which starts the same server timer (trigger `device_fall`, never auto-cancelled). The "upright" direction is measured at power-on. Thresholds are guesses, **not tuned on a real bike**; the 65° figure and the 4 g hit come from our own notes, and we have not read the IEEE motorbike paper they cite.
* *Offline SOS by SMS* (`SmsModem`, `LocalEmergency`, `sos_text`): the tracker runs its own 90 s countdown on a fall/impact. If, at the end, the server was **not** told (no Wi-Fi/hotspot), it texts `GH_SMS_CONTACTS` through a 4G modem on its own SIM: one ASCII line with a map link, sent by a non-blocking AT-command state machine with retries (a duplicate SOS is the safe error). Holding the button 3 s cancels it, and it stands down if the server has taken over. An A7670C (4G) is assumed; the SIM800L is 2G-only. It needs mobile signal at the crash spot, so it is **not** a dead-zone solution.
* *Phone-must-be-near restart* (`ProximityGate`, build flag `GH_PROXIMITY_LOCK=1`): the tracker refuses `ignition_restore` ("phone too far", logged as `restore_refused`) unless Bluetooth signal strength says the phone is within about 2 m. **Off by default**, because a dead phone would then keep the engine cut and Bluetooth distance is only good to a few metres. A web page cannot advertise over Bluetooth, so this needs a native app or an advertiser app such as nRF Connect.
* The ESP32 sketch compiles against **fake** headers only (default build and with the lock on). The modem, BLE scan, IMU calibration and relay are untested.

**Legal & compliance.** `/legal` (linked from the home page and sign-up) states what data is kept, how to export/delete it (including dead-zone history), that 112/108 are never contacted, cautions on engine cut-off, and which radio/satellite/product rules apply. Facts taken from our notes are marked *not verified*; it is not legal advice. Encryption at rest, retention limits and a grievance contact are listed as **not built**. Connectivity ideas (store-and-forward, LoRa, PLB, DAT-SG, satellite) and what we ruled out: [`docs/ROADMAP_CONNECTIVITY.md`](docs/ROADMAP_CONNECTIVITY.md).

### What was tested, and what was not

| Piece | How | Result |
|---|---|---|
| Accounts, validation, onboarding, export/delete | `tests/test_riders.py` | pass |
| Licence rules, masked storage, one-licence-per-account, old-database migration | `tests/test_licence.py` | pass |
| Engine cut-off default; virtual bike (refuses while moving, cuts when stopped, restores on hold, stale readings never cut) | `tests/test_virtual_bike.py` | pass |
| Timer: 3 s hold rule, escalation, auto-resolve, medical consent, contacts/outbox, other rider can't cancel | `tests/test_safety.py` | pass |
| Tracker API: auth, relay commands, interlock refusal logged, hold/cancel, impact with no phone, find-phone | `tests/test_device.py`, `tests/test_tracker_sim.py` | pass |
| Fleet / OsmAnd feed: key, batch limit, replay, units | `tests/test_fleet.py` | pass |
| Button + interlock + distance/bearing + tilt + fall rule + SMS state machine + local countdown + phone-proximity average: C++ header vs Python reference | `tests/test_hw_logic.py` (g++) | pass; also type-checks the `.ino` (twice) against **fake** headers |
| Dead-zone watch: limit formula, nudge → grace → welfare incident, any heartbeat resets, regained-after-alert, validation, export/delete | `tests/test_zone.py` | pass |
| Tracker `fall` event starts the timer, never auto-resolves, cut + restore-refused logging | `tests/test_device.py`, `tests/test_tracker_sim.py` | pass |
| Whole flow in a real browser (sign-up → licence → mandatory medical → virtual bike: moving = no cut, stopped = ENGINE CUT OFF, 3 s hold restores → drop → 2.5 s hold fails, 3 s hold cancels → offline fallback → page closed → control room sees the alert) | `tests/e2e/safety_flow.js` via `tests/test_e2e_browser.py` | pass |
| Phone-drop / unusual-motion watcher on simulated sensor traces | `tests/test_watch.py` | see below |

**Watcher numbers (synthetic only).** Free-fall drops of 0.25–0.7 s: 300/300 start the timer. Hand-built tumbling traces: 200/200. Falls shorter than 0.12 s: 0/100 (by design). **False starts on 1,500 simulated rides** (normal, rough road, bump, pothole, hard brake, pocket, bump series, kerb, rail crossing, tossed in a car): 0. *Read these carefully:* the drop and tumble traces were written by me from the same physics I used to pick the thresholds, and the simulated rides contain no free-fall by construction, so this shows the code does what I designed, **not** how often real phones fall on real roads. A phone in a loose mount going over a crest may well produce a false start; each one costs the rider a countdown (and, with the cut-off on, an engine stop at a standstill only). The watcher alone catches 0/450 of the simulated *crash* traces: those are single sharp impacts with no free fall, which is the crash detector's job.

**Not tested or not true yet:**
* `goldenhour_tracker.ino` has **never been built for or run on an ESP32**, nor the relay, OLED, GPS, IMU or compass. The 8 g impact threshold is a guess. Bring it up on a bench with the relay **not** on a vehicle.
* The prototype tracker talks over Wi-Fi. If the phone is the thing that is broken, its hotspot is gone too: the sketch has an optional 4G-modem SMS path for that (`USE_MODEM`), but it has never been connected to a modem.
* A web page cannot sense motion with the screen off or the app in the background; the tracker's sensor is the answer to that, and it is untested. A native app would also be needed to read sensors in the background.
* The calls and SMS are **simulated** (written to the outbox, labelled so). Real calls would need a telephony provider and an arrangement with the emergency service. Do not rely on this prototype to summon help: dial 112 / 108.
* The insurance "buy" step is a **demo**: three invented sample plans, records interest, takes no payment, issues no policy.
* The OsmAnd endpoint was tested with requests in that format, not with a real Traccar Client app.
* Medical data is stored in plain SQLite; a real service needs encryption at rest, access logging and a legal basis review (India's DPDP Act; see `/legal`). Riders must be 18+; there is no identity verification or email confirmation. The sample privacy wording has not been reviewed by a lawyer.
* The cached `/rider` page can show a previous user's name offline on a shared device.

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
* **Bystander reports can be wrong or malicious.** They are rate-limited and shown as *unverified*, never auto-dispatched; there is no identity or call-back yet.
* The family link is an unguessable token in the SMS; anyone who gets the link sees the status (not names, phones or medical data). Tokens never expire in this prototype.
* The first-aid tips in the rider app are general guidance I wrote; they have **not** been reviewed by a clinician. The Tamil and Hindi strings on `/report` are machine-written and **need a native-speaker check**.
* Crash hotspots are only as good as the incidents in the database; with sample data they show nothing until two real alerts fall in the same ~550 m cell.

## Tests

```bash
pytest -q tests                              # 238 tests, ~2 min (API, SMS, learned detectors, camera, bystander/family features,
                                             #   accounts, safety timer, tracker API + simulator, fleet feed, firmware logic vs Python,
                                             #   watcher under node, and a real-browser flow; GH_SKIP_E2E=1 skips the browser test)
sh hardware/test/check_sketch.sh             # type-checks the ESP32 sketch against fake headers (NOT a hardware test)
python eval/run_eval.py                      # synthetic evaluation
python eval/export_parity.py && node eval/parity_check.js   # JS == Python detector
```
End-to-end flow (simulator → countdown → control room → dispatch → rider status) was also driven with a headless browser.

## API (short)

| Method | Path | Who |
|---|---|---|
| POST | `/api/alerts` (`reporter: "bystander"` for the public report page) | rider / bystander (idempotent on `client_id`, so retries are safe) |
| GET | `/report` · `/track/<token>` | public pages: bystander report, family live status |
| GET | `/api/export/incidents.csv` · `/api/blackspots` | dispatcher (CSV has no personal data; hotspots are counts per cell) |
| GET | `/api/alerts/<id>/status` · POST `/cancel` | rider |
| POST | `/api/sms/inbound` (`From`, `Body: GH1 lat lon peak_g speed name`) | SMS gateway |
| GET | `/api/incidents` · `/api/resources` | dispatcher |
| POST | `/api/camera/events` (header `X-Camera-Key`) | camera / CCTV / ATMS system |
| GET · POST | `/api/cameras` · `/api/snapshots/<id>` · `/api/demo/camera-event` | dispatcher |
| POST | `/api/incidents/<id>/dispatch` · `/status` · `/api/demo/reset` | dispatcher |
| GET · POST | `/account/signup` · `/account/login` · `/onboarding` · `PUT /api/me/{basic,vehicle,personal,medical,insurance}` · `GET /api/me/export` · `POST /api/me/delete` | rider (session cookie; HTML forms carry a CSRF token, APIs are JSON-only) |
| POST | `/api/safety/trigger` · `/api/safety/<id>/cancel` (`held_ms` ≥ 3000) · GET `/api/safety/active` · `/api/phone/position` | rider |
| POST | `/api/device/sync` · `/api/device/ack` · `/api/device/button` (header `X-Device-Key`) | handlebar tracker |
| POST · GET | `/api/fleet/position` (`X-Fleet-Key`) · `/api/fleet/osmand/<key>` | fleet / locator system |
| GET | `/api/me/vehicle/status` · POST `/api/me/vehicle/{tracker,ignition/restore}` · PUT `/api/me/vehicle/settings` | rider |
| GET | `/api/incidents/<id>/safety` | dispatcher |

## Credits

* [Flask](https://flask.palletsprojects.com/), SQLite — backend.
* [Leaflet 1.9.4](https://leafletjs.com/) (BSD-2, vendored in `static/vendor/leaflet`) and © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors — map.
* Browser APIs: DeviceMotion, Geolocation, Wake Lock, Service Worker.
* [OpenCV](https://opencv.org/) and [Pillow](https://python-pillow.org/) — the camera worker and the labelled demo camera frames.
* [PyTorch](https://pytorch.org/) and [scikit-learn](https://scikit-learn.org/) — training the experimental learned detector (training only; not needed to run the app).
* Statistics quoted from the Road Safety Hackathon 2027 brief (MoRTH 2024 data as cited there).
* All detector logic, synthetic traces and sample data were written for this project. No external datasets or pre-trained models are used.

## New in this version

- **Contact check-in link** (`/ok/<token>`): each emergency contact gets a private one-tap link in the alert SMS (simulated) and answers "reached them", "on the way" or "cannot reach". The answer shows in the control room.
- **Incident timeline + printable report** (`/incident/<id>/report`, `/api/incidents/<id>/timeline`, dispatcher only): every step of one incident with its time.
- **Tamil / English switch** on the rider safety screen (`static/i18n.js`). The Tamil text has not been proof-read by a native speaker.
- **90-second demo film**: `demo/RakshaRide_demo_90s.mp4`, recreated from the real app with `node demo/record_demo.js` (needs `playwright` and `ffmpeg`). The countdown is shortened to 15 s for the film; real alerts always get 90 s. Map tiles may be blank offline.
