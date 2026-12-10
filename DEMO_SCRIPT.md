# 2-minute demo video — shot list (record the screen; phone + laptop side by side if you can)

Rule from the brief: **everything in the video must run from the repo**, and say clearly what is simulated.

Before recording: `python app.py`, open `/dispatch` (PIN 1234) on the laptop, `/rider` in another window (or phone via https tunnel). Press **Reset demo** on the dashboard. Fill rider profile (name, blood group, contact). Turn **Sound: on**.

| Time | Show | Say (suggested) |
|---|---|---|
| 0:00–0:15 | Title / theme slide, then the stat | "In 2024 crash severity hit 36.3 deaths per 100 accidents. On rural roads, minutes pass before anyone finds a crash. GoldenHour is Theme 3: Emergency Care." |
| 0:15–0:35 | Simulator: **Speed bump**, then **Phone dropped** (spike on graph, *no alert*) | "A big spike alone is not a crash. Bumps and dropped phones are ignored: a crash needs impact, a moving vehicle, and speed collapsing to near zero." |
| 0:35–0:55 | **Crash at 58 km/h** → red countdown | "This is simulated sensor data through the same detector code as the real sensors. The rider has 20 seconds to cancel, so false alarms don't reach the control room." |
| 0:55–1:15 | Let it expire → control-room alert pops up, **KPI + map + ranked hospitals/ambulances** | "The control room sees who, where, blood group, and the nearest available ambulance and best-suited hospital. The dispatcher decides." |
| 1:15–1:30 | Click **Dispatch ambulance** → switch to rider screen: "AMB-01 dispatched, ETA ~14 min" | "The rider sees help is coming. We track alert-to-dispatch time." |
| 1:30–1:45 | Turn off wifi on the phone / show the **NOT SENT YET → Send alert by SMS** screen | "No signal on a ghat road? The alert queues and one tap sends a pre-filled SMS the control room parses." |
| 1:45–2:00 | README results table: **show the failures** | "Honest results on simulated traces: false alarms drop versus a simple spike detector, but low-speed falls are missed about half the time and a phone falling off its mount raises a false alarm. Real-phone testing is the next step." |

Tips: keep the cursor slow; zoom the browser to 110–125 %; if you have a real-phone test (even just a drop test showing *no alert*), add 10 s of it — real beats simulated.
