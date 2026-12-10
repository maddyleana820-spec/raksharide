# Camera worker - evaluation on SYNTHETIC video

40 randomised clips per scenario (rectangles on a grey road, seeds 1000+). **Not real footage.** A real camera adds rain, night glare, shadows, occlusion, camera shake and dense traffic that none of this models.

| Scenario | 'collision' alert rate | 'stopped_vehicle' (log only) |
|---|---|---|
| collision_rear (CRASH) | 90% | 85% |
| collision_tbone (CRASH) | 100% | 100% |
| collision_lowcontrast (CRASH) | 10% | 30% |
| overtake | 0% | 0% |
| traffic_stop | 0% | 100% |
| slow_queue | 0% | 0% |
| free_flow | 0% | 0% |
| lighting_drift | 0% | 0% |

Crashes: want high in the first column. Everything else: want 0% in the first column (`traffic_stop` and `slow_queue` legitimately produce 'stopped_vehicle' log entries; the server never opens an incident for those).
