# Connectivity roadmap — what works in a dead zone, and what does not

**Problem.** On many rural highways and ghat roads there is no mobile signal. A crash there cannot be reported by any app. This page
separates **what RakshaRide does today**, **what is only an idea (roadmap)**, and **what we looked at and ruled out**, so the pitch never
claims more than the code does.

> **Source quality.** The regulatory and product facts in the "roadmap" and "ruled out" sections come from our own chat research notes
> (`Road_Safety_Hackathon_-_Chat_Notes.pdf`, 14–15 Dec 2026), which cite the links listed at the bottom. **We have not re-verified them, we have not
> read the IEEE papers in full, and this is not legal advice.** Check each item with the named authority before relying on it.

## 1. Built today (all simulated end to end; nothing has run on real hardware)

| Idea | What the code does | Honest limit |
|---|---|---|
| **Dead-zone watch** ("I'm entering a stretch with no signal") | The rider enters the stretch length (km) and speed; the server computes *expected time + buffer*. If nothing is heard from phone or tracker for longer, contacts get a nudge SMS; after a 10 min grace period a **welfare-check incident** (never labelled "crash") goes to the control room with the last known position, heading and speed. A heartbeat any time later closes it. `riderkit.py` (`zone_*`), `static/zonewatch.js`, `tests/test_zone.py`. | It can only notice **silence afterwards**. It is slower than a live alert and cannot tell a crash from a flat battery or a long chai break. It needs the phone or tracker to be heard once before and after the stretch. |
| **Tracker texts for help itself** (A7670C 4G modem, own SIM) | After the tracker's own fall rule fires it runs a 90 s countdown; if the server was not reachable at the end it texts the contacts a one-line message with a map link (`hwlogic.SmsModem`, `gh_logic.h`). Non-blocking AT-command state machine with retries; parity-tested against the C++ port. | Needs **4G/2G signal at the crash spot**: in a true dead zone an SMS cannot leave either. It helps where data is down but voice/SMS works, or where the phone is dead/broken but the tracker's SIM has signal. Modem + wiring never bench-tested. (The A7670C is 4G. The older SIM800L is 2G-only, and 2G coverage cannot be relied on, so we do not use it.) |
| **Tilt-based fall rule** on the tracker | Hit ≥ 4 g, then bike lies ≥ 65° off upright for 2 s, not moving → `fall` event (`hwlogic.FallDetector`). Works without the phone. | Thresholds are engineering guesses, **not tuned on a real bike**. The "upright" reference is recorded at power-on, so the bike must be upright and still then. |
| **Phone-near-bike restart lock** (anti-theft) | `ProximityGate` averages Bluetooth RSSI to estimate distance; the tracker can refuse `ignition_restore` unless the phone is within ~2 m. | **Off by default.** RSSI is noisy (a few metres at best) and a dead/broken phone would keep the engine cut. The phone must advertise over BLE, which a PWA cannot do: needs a native app or an advertiser app such as nRF Connect. |

## 2. Roadmap (ideas, not built)

1. **Passing-vehicle store-and-forward.** The bike broadcasts a small signed alert over Bluetooth LE; any phone running the native app that passes by uploads it
   when it next has signal. Needs a native Android/iOS app (background BLE), a signing scheme so alerts cannot be forged, and enough app installs on the road to matter.
   *Not buildable as a PWA.*
2. **Highway LoRa repeaters.** Licence-free LoRa in India is limited to 865–867 MHz at low power (notes). A few km per hop, so a stretch needs solar-powered repeaters
   with a backhaul at one end. A cost/maintenance question for a highway authority, not a rider feature. Our notes (and the LoRa paper, #2 below) describe it as short-range.
3. **Satellite messaging (non-terrestrial 4G/NB-IoT).** Notes say there is no commercial satellite NB-IoT service for Indian customers yet. Re-check when it launches.
4. **406 MHz personal locator beacon (PLB).** Talks to Cospas-Sarsat satellites; alerts are handled by INMCC (ISRO, Bangalore). Notes: registration with INMCC is mandatory and free;
   import needs WPC clearance; cost roughly ₹38,000–50,000. **A PLB is switched on by hand**, so an unconscious rider cannot trigger it, and wiring our crash sensor into it voids its certification.
   Useful as a rider-carried backup, not as an automatic link. **Never press SOS to test one.**
5. **ISRO DAT-SG as "Road-DAT".** ISRO's second-generation distress alert terminal (built for fishing boats) sends alerts through INSAT/GSAT to INMCC and gets an acknowledgement back over NavIC.
   Notes: KELTRON makes it and NSIL can transfer the technology to licensed makers, so a licensed maker could add a crash-sensor input; using it on roads needs **ISRO/INMCC permission**.
   Pitch only as a *pilot proposal*: crash → DAT-SG → INMCC → state 112 system → ambulance → acknowledgement shown on the OLED ("help is coming"). We have no agreement with anyone.

## 3. Looked at and ruled out (per our notes)

| Option | Why not (as noted) |
|---|---|
| BeiDou short messages | Chinese system; in India any satellite phone/terminal needs a DoT licence or NOC. |
| NB-IoT satellite modules | No commercial service for Indian customers yet. |
| Starlink direct-to-phone | Waiting for Indian approval. |
| NavIC alone | NavIC's messaging only flows one way, down to users. |
| Satellite eCall | Research / simulator stage only. |
| Iridium / inReach style messengers | Not authorised in India (notes). |
| Live-testing 112 / 108 | Never. Wastes real ambulances; may be an offence. Everything here uses a simulated outbox. |

## 4. What this means for the pitch

* Say **"we detect silence and escalate"** for dead zones; do not say "we get an alert out of a dead zone". No ground-based design can.
* The honest one-line summary: *live alert where there is signal; welfare-check where there isn't; satellite and passing-vehicle relays are the research direction.*
* A **Legal & compliance** slide is worth adding: see `/legal` in the app (data rights, simulated 112, engine-cut cautions, radio rules).

## 5. Sources (from our notes — not independently verified)

IEEE papers the notes suggest citing (titles and one-line descriptions are the notes' own; **we have not read them**):

1. IoT-based Accident Detection and Emergency Alert System for Motorbikes (tilt angle tested on ten bikes; notes say 97.33 % of crashes detected) — https://ieeexplore.ieee.org/document/9466055/
2. IoT-based Accident Detection and Emergency Alert System using LoRa RF Module — https://ieeexplore.ieee.org/abstract/document/11335748/
3. Zone-Level Real-Time Accident Detection System — https://ieeexplore.ieee.org/abstract/document/11580614/
4. Design of BeiDou-based Multimode Communication Maritime Search and Rescue Terminal — https://ieeexplore.ieee.org/document/10426479/
5. VERON: Vehicle Emergency Response Over Non-Terrestrial Network — https://ieeexplore.ieee.org/document/10975966/
6. Satellite-Enabled Emergency and Warning Testbed for V2X Use Cases — https://ieeexplore.ieee.org/document/11174857/
7. Rapidly Deployable Satellite-Based Emergency Communications Infrastructure (survey) — https://ieeexplore.ieee.org/document/10685402/
8. The COSPAS-SARSAT System — https://ieeexplore.ieee.org/document/217840

Other links from the notes: ISRO Satellite Aided Search and Rescue (INMCC) https://www.isro.gov.in/SatelliteAidedSearchAndRescue.html ·
Cospas-Sarsat national PLB regulations https://cospas-sarsat.int/en/beacon-ownership/national-beacon-regulations-for-plbs ·
ISRO DAT-SG https://www.isro.gov.in/Second_Generation_DistressAlertTransmitter.html ·
NSIL DAT-SG technology transfer https://www.nsilindia.co.in/sites/default/files/u1/Distress%20Alert%20Transmitter%20-%20DAT-SG.pdf ·
MHA Nirbhaya/ERSS (112 input channels) https://www.mha.gov.in/index.php/nirbhayaerss-section ·
WPC import licence overview https://www.diligencecertification.com/wpc-import-license/
