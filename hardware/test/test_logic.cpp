// Reads test vectors on stdin, prints this implementation's answers. tests/test_hw_logic.py compares them with hwlogic.py.
#include <stdio.h>
#include <string.h>
#include "../firmware/goldenhour_tracker/gh_logic.h"

int main() {
  char kind[4];
  while (scanf("%3s", kind) == 1) {
    if (kind[0] == 'F') {
      double lat, lon, hd, plat, plon;
      scanf("%lf %lf %lf %lf %lf", &lat, &lon, &hd, &plat, &plon);
      gh::FindInfo f = gh::find_info(lat, lon, hd, plat, plon);
      printf("%.3f %.3f %d %.3f %d\n", f.distance_m, f.bearing_deg, f.cardinal, f.relative_deg, f.arrow);
    } else if (kind[0] == 'I') {
      int n; scanf("%d", &n);
      gh::SpeedSample s[64];
      for (int i = 0; i < n && i < 64; i++) { float a, v; int ok; scanf("%f %f %d", &a, &v, &ok); s[i] = {a, v, ok != 0}; }
      printf("%d\n", gh::interlock_ok(s, n) ? 1 : 0);
    } else if (kind[0] == 'B') {
      int n; scanf("%d", &n);
      gh::ButtonFSM b;
      for (int i = 0; i < n; i++) {
        unsigned long t; int p; scanf("%lu %d", &t, &p);
        gh::ButtonEvent e = b.update(t, p != 0);
        if (e == gh::BTN_SHORT) printf("%lu:short ", t);
        if (e == gh::BTN_LONG) printf("%lu:long ", t);
      }
      printf("\n");
    }
  }
  return 0;
}
