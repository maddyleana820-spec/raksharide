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
    } else if (kind[0] == 'T') {
      double a[3], c[3]; scanf("%lf %lf %lf %lf %lf %lf", &a[0], &a[1], &a[2], &c[0], &c[1], &c[2]);
      printf("%.4f\n", gh::tilt_deg(a, c));
    } else if (kind[0] == 'M') {
      int n; scanf("%d", &n);
      gh::SpeedSample s[64];
      for (int i = 0; i < n && i < 64; i++) { float a, v; int ok; scanf("%f %f %d", &a, &v, &ok); s[i] = {a, v, ok != 0}; }
      printf("%d\n", gh::not_moving(s, n) ? 1 : 0);
    } else if (kind[0] == 'D') {
      int n; scanf("%d", &n);
      gh::FallDetector f;
      for (int i = 0; i < n; i++) {
        unsigned long t; float g, tilt; int st; scanf("%lu %f %f %d", &t, &g, &tilt, &st);
        if (f.update(t, g, tilt, st != 0)) printf("%lu ", t);
      }
      printf("\n");
    } else if (kind[0] == 'R') {
      int n; scanf("%d", &n);
      gh::ProximityGate g;
      for (int i = 0; i < n; i++) { unsigned long t; float r; scanf("%lu %f", &t, &r); g.add(t, r); }
      unsigned long q; scanf("%lu", &q);
      printf("%.4f %d\n", g.distance_m(q), g.near_phone(q) ? 1 : 0);
    } else if (kind[0] == 'S') {
      char name[64], reg[64]; int fix, hh, mm; double lat, lon; float kmh;
      scanf("%63s %63s %d %lf %lf %d %d %f", name, reg, &fix, &lat, &lon, &hh, &mm, &kmh);
      for (char* c = name; *c; c++) if (*c == '~') *c = ' ';
      for (char* c = reg; *c; c++) if (*c == '~') *c = ' ';
      char out[260]; gh::sos_text(name, reg, fix != 0, lat, lon, hh, mm, kmh, out);
      for (char* c = out; *c; c++) if (*c == ' ') *c = '~';
      printf("%s\n", out);
    } else if (kind[0] == 'Q') {
      int n; scanf("%d", &n);
      gh::SmsModem m;
      for (int i = 0; i < n; i++) {
        char op[4]; unsigned long t; scanf("%3s %lu", op, &t);
        if (op[0] == 'q') {
          char num[32], txt[200]; scanf("%31s %199s", num, txt);
          for (char* c = txt; *c; c++) if (*c == '~') *c = ' ';
          printf("q:%d ", m.queue(num, txt) ? 1 : 0);
        } else if (op[0] == 'p') {
          const char* w = m.poll(t);
          if (w) {
            printf("w:");
            for (const char* c = w; *c; c++) { if (*c == '\r') printf("\\r"); else if (*c == 0x1a) printf("^Z"); else if (*c == 0x1b) printf("ESC"); else if (*c == ' ') printf("~"); else printf("%c", *c); }
            printf(" ");
          } else printf("- ");
        } else if (op[0] == 'l') {
          char ln[96]; scanf("%95s", ln);
          for (char* c = ln; *c; c++) if (*c == '~') *c = ' ';
          m.on_line(t, ln);
        }
      }
      printf("| sent=%d dropped=%d pending=%d\n", m.sent, m.dropped, m.pending());
    } else if (kind[0] == 'L') {
      int n; unsigned long cd; scanf("%lu %d", &cd, &n);
      gh::LocalEmergency e; e.countdown_ms = cd;
      for (int i = 0; i < n; i++) {
        char op[4]; unsigned long t; int online; scanf("%3s %lu %d", op, &t, &online);
        if (op[0] == 's') printf("s:%d ", e.start(t) ? 1 : 0);
        else if (op[0] == 'c') printf("c:%d ", e.cancel() ? 1 : 0);
        else { gh::LocalResult r = e.update(t, online != 0); printf("u:%s ", r == gh::LOCAL_SMS ? "sms" : r == gh::LOCAL_HANDOFF ? "handoff" : "none"); }
      }
      printf("\n");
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
