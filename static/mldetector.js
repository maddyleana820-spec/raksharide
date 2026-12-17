/* RakshaRide learned crash classifier - JS port of ml/hybrid.py (EXPERIMENTAL, opt-in).
 * Same API as GHDetector.CrashDetector: push / addSpeed / addAccel.
 * The model (static/ml_model.json) was trained on SYNTHETIC data only - see ml/RESULTS.md.
 * ml/parity_check.js verifies this port gives the same probabilities as the Python reference. */
(function (root) {
  'use strict';
  var G = 9.80665, CAND_G = 3.0, WINDOW_S = 4.0;

  function r(x, n) { var f = Math.pow(10, n); return Math.round(x * f) / f; }
  function std(xs) {
    if (xs.length < 2) return 0;
    var m = 0, i, s = 0;
    for (i = 0; i < xs.length; i++) m += xs[i];
    m /= xs.length;
    for (i = 0; i < xs.length; i++) s += (xs[i] - m) * (xs[i] - m);
    return Math.sqrt(s / xs.length);
  }
  function severityOf(peak, vb) {
    if ((vb !== null && vb >= 50 && peak >= 8) || peak >= 12) return 'critical';
    if ((vb !== null && vb >= 35) || peak >= 7) return 'major';
    return 'moderate';
  }
  function extract(accel, speeds, t0, peak) {
    var i, e, win = [], post = [], late = [], pre = [], preV = [], aftV = [], hi = [];
    for (i = 0; i < accel.length; i++) {
      e = accel[i]; var t = e[0], a = e[1];
      if (t >= t0 && t <= t0 + WINDOW_S) win.push(e);
      if (t >= t0 && t <= t0 + 1.5 && a >= 2.0 * G) hi.push(t);
      if (t >= t0 + 1.0 && t <= t0 + WINDOW_S) post.push(a);
      if (t >= t0 + 2.0 && t <= t0 + WINDOW_S) late.push(a);
      if (t >= t0 - 3.0 && t <= t0 - 0.2) pre.push(a);
    }
    for (i = 0; i < speeds.length; i++) {
      e = speeds[i];
      if (e[0] >= t0 - 6.0 && e[0] <= t0) preV.push(e[1]);
      if (e[0] >= t0 + 1.5 && e[0] <= t0 + WINDOW_S) aftV.push(e[1]);
    }
    var span = hi.length ? Math.max.apply(null, hi) - Math.min.apply(null, hi) : 0.0;
    var impulse = 0.0, prevT = null;
    for (i = 0; i < win.length; i++) {
      if (win[i][0] > t0 + 1.0) break;
      if (prevT !== null) impulse += Math.max(win[i][1] - G, 0.0) * (win[i][0] - prevT);
      prevT = win[i][0];
    }
    var hasB = preV.length ? 1.0 : 0.0, hasA = aftV.length ? 1.0 : 0.0;
    var vb = preV.length ? Math.max.apply(null, preV) : 0.0;
    var sa = aftV.length ? Math.min.apply(null, aftV) : vb;
    var drop = (preV.length && aftV.length) ? (vb - sa) / Math.max(vb, 1.0) : 0.0;
    var still = 0.0, mad = 0.0;
    if (late.length) { var c = 0; for (i = 0; i < late.length; i++) if (Math.abs(late[i] - G) < 0.5) c++; still = c / late.length; }
    if (post.length) { var s = 0; for (i = 0; i < post.length; i++) s += Math.abs(post[i] - G); mad = s / post.length; }
    var base = [peak / 1.0, span, impulse, vb, hasB, sa, hasA, drop, std(post), std(pre), still, mad, std(preV)];
    return base.concat(shapeFeatures(accel, speeds, t0, pre, mad, vb, preV, aftV));
  }
  function shapeFeatures(accel, speeds, t0, pre, postMad, vb, preV, aftV) {   // mirrors ml/hybrid.py _shape_features
    var i, e, t, a, ws = [], peaks = [], w05 = [], w2 = [], fx = [];
    for (i = 0; i < accel.length; i++) {
      e = accel[i]; t = e[0];
      if (t >= t0 && t <= t0 + 3.0) ws.push(e);
      if (t >= t0 && t <= t0 + 0.5) w05.push(e);
      if (t >= t0 && t <= t0 + 2.0) w2.push(e);
    }
    for (i = 0; i < ws.length; i++) {
      a = ws[i][1];
      if (a < 2.0 * G) continue;
      if (i > 0 && a < ws[i - 1][1]) continue;
      if (i + 1 < ws.length && a <= ws[i + 1][1]) continue;
      if (peaks.length && ws[i][0] - peaks[peaks.length - 1] < 0.1) continue;
      peaks.push(ws[i][0]);
    }
    var gap = 0.0;
    if (peaks.length >= 2) { var gs = 0; for (i = 0; i < peaks.length - 1; i++) gs += peaks[i + 1] - peaks[i]; gap = gs / (peaks.length - 1); }
    var tStill = WINDOW_S, runStart = null;
    for (i = 0; i < accel.length; i++) {
      t = accel[i][0]; a = accel[i][1];
      if (t < t0 + 0.3 || t > t0 + WINDOW_S) continue;
      if (Math.abs(a - G) < 0.5) {
        if (runStart === null) runStart = t;
        if (t - runStart >= 0.5) { tStill = runStart - t0; break; }
      } else runStart = null;
    }
    var decel = 0.0;
    if (preV.length && aftV.length) {
      var tm = 0, vm = 0, first = true;
      for (i = 0; i < speeds.length; i++) {
        t = speeds[i][0];
        if (t >= t0 + 1.5 && t <= t0 + WINDOW_S) { if (first || speeds[i][1] < vm) { tm = t; vm = speeds[i][1]; first = false; } }
      }
      decel = (vb - vm) / Math.max(tm - t0, 0.5);
    }
    var preMad = 0.0;
    if (pre.length) { var ps = 0; for (i = 0; i < pre.length; i++) ps += Math.abs(pre[i] - G); preMad = ps / pre.length; }
    var energy = postMad / (preMad + 0.1);
    var prePeak = pre.length ? Math.max.apply(null, pre) / G : 1.0;
    var jerk = 0.0;
    for (i = 1; i < w05.length; i++) { var dt = w05[i][0] - w05[i - 1][0]; if (dt > 0) jerk = Math.max(jerk, Math.abs(w05[i][1] - w05[i - 1][1]) / dt / G); }
    var dur = 0.0;
    for (i = 1; i < w2.length; i++) if (w2[i][1] >= 1.5 * G) dur += w2[i][0] - w2[i - 1][0];
    for (i = 0; i < speeds.length; i++) if (speeds[i][0] >= t0 && speeds[i][0] <= t0 + WINDOW_S) fx.push(speeds[i]);
    var slope = (fx.length >= 2 && fx[fx.length - 1][0] > fx[0][0]) ? (fx[fx.length - 1][1] - fx[0][1]) / (fx[fx.length - 1][0] - fx[0][0]) : 0.0;
    return [peaks.length, gap, tStill, decel, energy, prePeak, jerk, dur, slope];
  }
  function mlp(layers, x) {
    var h = x, i, j, k;
    for (k = 0; k < layers.length; k++) {
      var L = layers[k], out = [];
      for (j = 0; j < L.W.length; j++) {
        var s = 0, row = L.W[j];
        for (i = 0; i < row.length; i++) s += row[i] * h[i];
        out.push(s + L.b[j]);
      }
      if (k < layers.length - 1) { for (j = 0; j < out.length; j++) out[j] = Math.max(0.0, out[j]); }
      h = out;
    }
    var z = h[0];
    return z > -700 ? 1.0 / (1.0 + Math.exp(-z)) : 0.0;
  }
  function predict(model, feats) {            // ensemble: average of member probabilities
    var x = [], i, tot = 0, members = model.members || [{ layers: model.layers }];
    for (i = 0; i < model.mean.length; i++) x.push((feats[i] - model.mean[i]) / model.std[i]);   // v1/v2 use the first 13 features, v3 all 22
    for (i = 0; i < members.length; i++) tot += mlp(members[i].layers, x);
    return tot / members.length;
  }

  function HybridDetector(model, cooldownS) {
    this.model = model; this.cooldownS = cooldownS === undefined ? 10.0 : cooldownS;
    this.accel = []; this.speeds = []; this.pending = null; this.cooldownUntil = -1e18; this.candidates = [];
  }
  HybridDetector.prototype.push = function (t, a, v) {
    if (v !== undefined && v !== null) this.addSpeed(t, v);
    return this.addAccel(t, a);
  };
  HybridDetector.prototype.addSpeed = function (t, v) {
    this.speeds.push([t, v]);
    while (this.speeds.length && this.speeds[0][0] < t - 30) this.speeds.shift();
  };
  HybridDetector.prototype.addAccel = function (t, a) {
    this.accel.push([t, a]);
    while (this.accel.length && this.accel[0][0] < t - 12) this.accel.shift();
    if (this.pending === null) {
      if (t >= this.cooldownUntil && a / G >= CAND_G) this.pending = { t0: t, peak: a / G };
      return null;
    }
    this.pending.peak = Math.max(this.pending.peak, a / G);
    if (t - this.pending.t0 < WINDOW_S) return null;
    var pend = this.pending; this.pending = null; this.cooldownUntil = t + this.cooldownS;
    var feats = extract(this.accel, this.speeds, pend.t0, pend.peak);
    var rec = { t0: pend.t0, features: feats, prob: null, alert: false };
    this.candidates.push(rec);
    var m = this.model; if (!m) return null;
    var p = predict(m, feats); rec.prob = p;
    var hasBefore = feats[4] === 1.0, vb = feats[3];
    var gate = m.gate_moving_kmh === undefined ? 15.0 : m.gate_moving_kmh;
    if (hasBefore && vb < gate) return null;              // physical gate: was not moving
    if (p < m.threshold) return null;
    var gs = m.gate_stop;                                 // v4: a crash leaves the vehicle stopped
    if (gs && !(feats[6] === 1.0 ? feats[7] >= gs.drop_min : feats[10] >= gs.still_min)) return null;
    rec.alert = true;
    var sa = feats[6] === 1.0 ? feats[5] : null;
    return {
      t: pend.t0, decided_at: t, peak_g: r(pend.peak, 1), speed_before: hasBefore ? r(vb, 1) : null,
      speed_after: sa === null ? null : r(sa, 1), still_std: r(feats[8], 2), confidence: p >= 0.9 ? 'high' : 'medium',
      severity: severityOf(pend.peak, hasBefore ? vb : null), detector: 'ml-v' + (m.version || 1), ml_prob: r(p, 4)
    };
  };
  var api = { HybridDetector: HybridDetector, extract: extract, predict: predict };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.GHML = api;
})(typeof window !== 'undefined' ? window : this);
