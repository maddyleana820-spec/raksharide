/* Phone-drop and unusual-motion watcher. Feeds on the same accelerometer stream as the crash detector.
 *
 *   phone_drop : a stretch of near-zero acceleration (free fall, >= 0.12 s) followed within 0.8 s by an impact >= 2.5 g.
 *   unusual    : violent motion that does not look like riding - in the last 1.5 s, at least 45 % of samples are more than
 *                6 m/s2 away from 1 g (tumbling, being thrown). Needs >= 12 samples so one spike can't do it.
 *
 * Either one only STARTS A TIMER on the server; it does not alert anyone by itself. Thresholds were set from physics
 * (a 1 m drop is ~0.45 s of free fall) BEFORE testing; tests/test_watch.py reports how often they fire on simulated rides.
 */
(function (root) {
  'use strict';
  var G = 9.80665;
  var FF_MS2 = 3.0, FF_MIN_S = 0.12, FF_TO_IMPACT_S = 0.8, IMPACT_MS2 = 2.5 * G;
  var UNUSUAL_DEV = 6.0, UNUSUAL_FRAC = 0.45, UNUSUAL_WIN_S = 1.5, UNUSUAL_MIN_N = 12, COOLDOWN_S = 20, PEAK_WAIT_S = 0.15;

  function Watcher() { this.buf = []; this.ffStart = null; this.ffEnd = null; this.ffLen = 0; this.cool = -1e9; this.dropAt = null; this.dropPeak = 0; }
  Watcher.prototype.push = function (t, mag) {
    var b = this.buf; b.push([t, mag]);
    while (b.length && b[0][0] < t - 3.0) b.shift();
    // ---- free fall run
    if (mag < FF_MS2) { if (this.ffStart === null) this.ffStart = t; }
    else if (this.ffStart !== null) { this.ffLen = t - this.ffStart; this.ffEnd = (this.ffLen >= FF_MIN_S) ? t : null; this.ffStart = null; }
    if (t < this.cool) return null;
    // ---- phone drop: free fall, then impact soon after. Report after PEAK_WAIT_S so the peak is the real one, not the rising edge.
    if (this.dropAt !== null) {
      if (mag > this.dropPeak) this.dropPeak = mag;
      if (t - this.dropAt >= PEAK_WAIT_S) {
        var pk = this.dropPeak; this.dropAt = null; this.cool = t + COOLDOWN_S;
        return { trigger: 'phone_drop', peak_g: Math.round(pk / G * 10) / 10, reason: 'free fall then impact' };
      }
      return null;
    }
    if (this.ffEnd !== null) {
      if (t - this.ffEnd > FF_TO_IMPACT_S) this.ffEnd = null;
      else if (mag >= IMPACT_MS2) { this.ffEnd = null; this.dropAt = t; this.dropPeak = mag; return null; }
    }
    // ---- unusual: violent, sustained, un-riding-like motion
    var n = 0, hit = 0, peak = 0;
    for (var i = b.length - 1; i >= 0 && b[i][0] >= t - UNUSUAL_WIN_S; i--) {
      n++; if (Math.abs(b[i][1] - G) >= UNUSUAL_DEV) hit++; if (b[i][1] > peak) peak = b[i][1];
    }
    if (n >= UNUSUAL_MIN_N && hit / n >= UNUSUAL_FRAC) {
      this.cool = t + COOLDOWN_S; this.buf = [];
      return { trigger: 'unusual', peak_g: Math.round(peak / G * 10) / 10, reason: 'violent sustained motion' };
    }
    return null;
  };
  Watcher.prototype.reset = function () { this.buf = []; this.ffStart = this.ffEnd = this.dropAt = null; this.dropPeak = 0; this.cool = -1e9; };

  var api = { Watcher: Watcher, G: G };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.GHWatch = api;
})(typeof window !== 'undefined' ? window : this);
