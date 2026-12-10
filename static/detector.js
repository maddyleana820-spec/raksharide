/* GoldenHour crash detector - JS port of detector.py (keep the two in sync;
 * eval/parity_check.js verifies they agree on the same traces).
 * Works in the browser (window.GHDetector) and in Node (module.exports). */
(function (root) {
  'use strict';
  var G = 9.80665;
  var DEFAULTS = {
    impact_g: 4.0, window_s: 4.0, moving_kmh: 20.0, drop_frac: 0.6,
    still_std: 2.0, nogps_peak_g: 8.0, nogps_still_std: 0.5, cooldown_s: 10.0
  };

  function severityOf(peak, vb) {
    if ((vb !== null && vb >= 50 && peak >= 8) || peak >= 12) return 'critical';
    if ((vb !== null && vb >= 35) || peak >= 7) return 'major';
    return 'moderate';
  }
  function pstdev(xs) {
    var m = 0, i, s = 0;
    for (i = 0; i < xs.length; i++) m += xs[i];
    m /= xs.length;
    for (i = 0; i < xs.length; i++) s += (xs[i] - m) * (xs[i] - m);
    return Math.sqrt(s / xs.length);
  }
  function round(x, n) { var f = Math.pow(10, n); return Math.round(x * f) / f; }

  function CrashDetector(overrides) {
    this.p = {};
    var k;
    for (k in DEFAULTS) this.p[k] = DEFAULTS[k];
    if (overrides) for (k in overrides) this.p[k] = overrides[k];
    this.accel = [];   // [t, a]
    this.speeds = [];  // [t, kmh]
    this.pending = null;
    this.cooldownUntil = -1e18;
  }
  CrashDetector.prototype.push = function (t, a, v) {
    if (v !== undefined && v !== null) this.addSpeed(t, v);
    return this.addAccel(t, a);
  };
  CrashDetector.prototype.addSpeed = function (t, v) {
    this.speeds.push([t, v]);
    while (this.speeds.length && this.speeds[0][0] < t - 30) this.speeds.shift();
  };
  CrashDetector.prototype.addAccel = function (t, a) {
    this.accel.push([t, a]);
    while (this.accel.length && this.accel[0][0] < t - 12) this.accel.shift();
    var p = this.p;
    if (this.pending === null) {
      if (t >= this.cooldownUntil && a / G >= p.impact_g) this.pending = { t0: t, peak: a / G };
      return null;
    }
    var pend = this.pending;
    pend.peak = Math.max(pend.peak, a / G);
    if (t - pend.t0 < p.window_s) return null;
    this.pending = null;
    this.cooldownUntil = t + p.cooldown_s;
    return this._decide(pend, t);
  };
  CrashDetector.prototype._decide = function (pend, now) {
    var p = this.p, t0 = pend.t0, peak = pend.peak, i, e;
    var post = [], pre = [], aft = [];
    for (i = 0; i < this.accel.length; i++) {
      e = this.accel[i];
      if (e[0] >= t0 + 1.0 && e[0] <= t0 + p.window_s) post.push(e[1]);
    }
    for (i = 0; i < this.speeds.length; i++) {
      e = this.speeds[i];
      if (e[0] >= t0 - 6.0 && e[0] <= t0) pre.push(e[1]);
      if (e[0] >= t0 + 1.5 && e[0] <= t0 + p.window_s) aft.push(e[1]);
    }
    var std = post.length >= 5 ? pstdev(post) : null;
    var vb = pre.length ? Math.max.apply(null, pre) : null;
    var sa = aft.length ? Math.min.apply(null, aft) : null;
    if (std === null) return null;
    var conf = null;
    if (vb !== null) {
      if (vb < p.moving_kmh) return null;
      if (sa !== null) {
        if ((vb - sa) >= p.drop_frac * vb && std < p.still_std) conf = 'high';
      } else if (peak >= 6.0 && std < p.nogps_still_std) conf = 'medium';
    } else if (peak >= p.nogps_peak_g && std < p.nogps_still_std) conf = 'low';
    if (conf === null) return null;
    return {
      t: t0, decided_at: now, peak_g: round(peak, 1),
      speed_before: vb === null ? null : round(vb, 1),
      speed_after: sa === null ? null : round(sa, 1),
      still_std: round(std, 2), confidence: conf, severity: severityOf(peak, vb)
    };
  };

  var api = { CrashDetector: CrashDetector, G: G, DEFAULTS: DEFAULTS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.GHDetector = api;
})(typeof window !== 'undefined' ? window : this);
