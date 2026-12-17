# 2-minute demo video — shot list (record the screen; phone + laptop side by side if you can)

Rule from the brief: **everything in the video must run from the repo**, and say clearly what is simulated.

Before recording: `python app.py`, open `/dispatch` (PIN 1234) on the laptop, `/rider` in another window (or phone via https tunnel). Press **Reset demo** on the dashboard. Fill rider profile (name, blood group, contact). Turn **Sound on**. In the rider app switch on **Dashcam evidence** (optional) and pick a detector.

| Time | Show | Say (suggested) |
|---|---|---|
| 0:00–0:15 | Title / theme slide, then the stat | "In 2024 crash severity hit 36.3 deaths per 100 accidents. On rural roads, minutes pass before anyone finds a crash. RakshaRide is Theme 3: Emergency Care." |
| 0:15–0:35 | Simulator: **Speed bump**, then **Phone dropped** (spike on graph, *no alert*) | "A big spike alone is not a crash. Bumps and dropped phones are ignored: a crash needs impact, a moving vehicle, and speed collapsing to near zero." |
| 0:35–0:55 | **Crash at 58 km/h** → red countdown | "This is simulated sensor data through the same detector code as the real sensors. The rider has 20 seconds to cancel, so false alarms don't reach the control room." |
| 0:55–1:15 | Let it expire → control-room alert pops up, **KPI + map + ranked hospitals/ambulances** | "The control room sees who, where, blood group, and the nearest available ambulance and best-suited hospital. The dispatcher decides." |
| 1:05–1:15 | Click **Simulate camera** in the control room → "Confirmed by 1 camera event" badge appears on the same incident | "A roadside camera event near the same spot confirms the rider alert, so the dispatcher can trust it. A camera alone, with no rider alert, opens a *verify first* incident." |
| 1:15–1:30 | Click **Dispatch ambulance** → switch to rider screen: "AMB-01 dispatched, ETA ~14 min" | "The rider sees help is coming. We track alert-to-dispatch time." |
| 1:30–1:45 | Turn off wifi on the phone / show the **NOT SENT YET → Send alert by SMS** screen | "No signal on a ghat road? The alert queues and one tap sends a pre-filled SMS the control room parses." |
| 1:45–2:00 | README results table: **show the failures** | "Honest results on simulated traces: false alarms drop versus a simple spike detector, but low-speed falls are missed about half the time and a phone falling off its mount raises a false alarm. Real-phone testing is the next step." |

Tips: keep the cursor slow; zoom the browser to 110–125 %; if you have a real-phone test (even just a drop test showing *no alert*), add 10 s of it — real beats simulated.

**If you have 10 spare seconds (the 2-minute cap is tight, so swap one row rather than add):** open `/report` on a phone (language buttons: English / தமிழ் / हिन्दी), send a report, and show the control room queue
labelled **BYSTANDER · UNVERIFIED**; or show the **Crash hotspots** and **Export CSV** buttons. Say plainly that bystander reports are never auto-dispatched, and that the SMS to the family and hospital is simulated.


## Optional segment: signed-in rider, safety timer, "phone broken" (replaces the 0:35–0:55 rows if you have the time)

1. `/account/signup` → licence (say: format check only, not verified with the transport department) → medical (mandatory) → `/rider`. Press **Use the virtual bike** (say: software stand-in, no relay was built). The chip shows the rider and bike.
2. Press **Phone dropped** (simulation); the card flips to **ENGINE CUT OFF** after the bike has been Stopped a few seconds (try *Moving 40 km/h* first: it refuses). Then: the red 90-second timer appears (the simulator uses a 20 s demo clock and says SIMULATION). **Hold the button 1 second and let go** → still counting. **Hold 3 seconds** → cancelled.
3. Press **Phone dropped** again and **close the tab**. Say: "the clock is on the server, so a broken screen changes nothing." Wait for the clock → control room shows **SAFETY TIMER**, contacts, timeline, and says the calls are *simulated*.
4. If you have a second terminal: `python -m integrations.device_simulator --base http://127.0.0.1:5000 --id <tracker id> --key <key> --demo` to show the handlebar OLED text (say clearly: this is the software stand-in, **no hardware was built**).
