/* GoldenHour rider app: sensors -> detector -> countdown -> alert (data, queue, or SMS). */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var G = GHDetector.G, COUNTDOWN_S = 20, SMS_NUMBER = $('app').dataset.sms;
  var SIM_FIX = { lat: 11.3240, lon: 76.8842, acc: 12 };   // demo: Coonoor ghat road

  var det = new GHDetector.CrashDetector();
  var monitoring = false, simulating = false, simTimer = null;
  var lastFix = null, gpsWatch = null, wakeLock = null, audio = null;
  var hist = [];                       // [t, g] for the chart
  var cur = { g: 1, speed: null };
  var recording = false, recRows = [], recT0 = 0;
  var alertActive = false, countdownTimer = null, flushing = false, pollTimer = null, retryTimer = null;

  // ---------------------------------------------------------------- utils
  function log(m) {
    var el = $('log'), t = new Date().toLocaleTimeString();
    el.insertAdjacentHTML('afterbegin', '<div>' + t + ' &nbsp;' + esc(m) + '</div>');
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function uuid() { return (crypto.randomUUID ? crypto.randomUUID() : 'id-' + Date.now() + '-' + Math.random().toString(16).slice(2)); }
  function setChip(id, label, val, cls) { var el = $(id); el.innerHTML = label + ': <b>' + esc(val) + '</b>'; el.className = 'chip' + (cls ? ' ' + cls : ''); }
  function beep(freq, ms) {
    try {
      if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
      var o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = freq; g.gain.value = 0.15; o.connect(g); g.connect(audio.destination);
      o.start(); o.stop(audio.currentTime + ms / 1000);
    } catch (e) { /* audio not available */ }
  }

  // ---------------------------------------------------------------- profile
  var FIELDS = ['name', 'phone', 'blood', 'contact'];
  FIELDS.forEach(function (f) {
    var v = localStorage.getItem('gh_' + f); if (v) $(f).value = v;
    $(f).addEventListener('input', function () { localStorage.setItem('gh_' + f, $(f).value); });
  });
  function profile() { return { name: $('name').value, phone: $('phone').value, blood_group: $('blood').value, contact: $('contact').value }; }

  // ---------------------------------------------------------------- chart
  var cv = $('g'), cx = cv.getContext('2d');
  function draw() {
    var W = cv.width, H = cv.height, span = 8, maxG = 12;
    cx.clearRect(0, 0, W, H);
    cx.strokeStyle = '#ef4444'; cx.lineWidth = 1; cx.setLineDash([6, 4]);
    var y4 = H - (4 / maxG) * H; cx.beginPath(); cx.moveTo(0, y4); cx.lineTo(W, y4); cx.stroke(); cx.setLineDash([]);
    if (hist.length > 1) {
      var tn = hist[hist.length - 1][0];
      cx.strokeStyle = '#38bdf8'; cx.lineWidth = 2; cx.beginPath();
      for (var i = 0; i < hist.length; i++) {
        var x = W - ((tn - hist[i][0]) / span) * W, y = H - Math.min(hist[i][1], maxG) / maxG * H;
        if (i === 0) cx.moveTo(x, y); else cx.lineTo(x, y);
      }
      cx.stroke();
    }
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  function status() {
    setChip('chipState', 'Detector', monitoring ? (simulating ? 'simulating' : 'watching') : 'off', monitoring ? 'ok' : '');
    setChip('chipGps', 'Speed', cur.speed == null ? '-' : Math.round(cur.speed) + ' km/h');
    setChip('chipG', 'Motion', cur.g.toFixed(1) + ' g');
    setChip('chipNet', 'Network', navigator.onLine ? 'online' : 'OFFLINE', navigator.onLine ? 'ok' : 'bad');
  }
  window.addEventListener('online', function () { status(); flush(); });
  window.addEventListener('offline', status);
  status();
  if (!window.isSecureContext) $('secureWarn').style.display = 'block';

  // ---------------------------------------------------------------- feeding the detector
  function feed(t, mag, v) {
    cur.g = mag / G;
    hist.push([t, cur.g]);
    while (hist.length && hist[0][0] < t - 10) hist.shift();
    var ev = det.push(t, mag, v);
    if (ev && !alertActive) onCrash(ev, simulating);
  }

  function onMotion(e) {
    var a = e.accelerationIncludingGravity;
    if (!a || a.x == null) return;
    var t = performance.now() / 1000;
    feed(t, Math.sqrt(a.x * a.x + a.y * a.y + a.z * a.z));
    if (recording) recRows.push([(t - recT0).toFixed(3), a.x.toFixed(3), a.y.toFixed(3), a.z.toFixed(3),
      cur.speed == null ? '' : cur.speed.toFixed(1)]);
  }
  function onGps(pos) {
    var c = pos.coords, kmh = c.speed == null ? null : c.speed * 3.6;
    lastFix = { lat: c.latitude, lon: c.longitude, acc: c.accuracy };
    cur.speed = kmh;
    if (kmh !== null && !simulating) det.addSpeed(performance.now() / 1000, kmh);
    status();
  }

  $('btnStart').addEventListener('click', async function () {
    try {
      if (typeof DeviceMotionEvent !== 'undefined' && typeof DeviceMotionEvent.requestPermission === 'function') {
        var r = await DeviceMotionEvent.requestPermission();
        if (r !== 'granted') throw new Error('motion permission denied');
      }
      if (!window.isSecureContext) throw new Error('needs HTTPS for sensors');
      window.addEventListener('devicemotion', onMotion);
      if (navigator.geolocation) gpsWatch = navigator.geolocation.watchPosition(onGps,
        function (e) { log('GPS: ' + e.message); }, { enableHighAccuracy: true, maximumAge: 1000, timeout: 15000 });
      try { if (navigator.wakeLock) wakeLock = await navigator.wakeLock.request('screen'); } catch (e) { /* optional */ }
      beep(600, 80);
      monitoring = true; det = new GHDetector.CrashDetector();
      $('btnStart').style.display = 'none'; $('btnStop').style.display = 'block';
      log('Monitoring started. Keep this screen open.'); status();
    } catch (e) { log('Cannot start sensors: ' + e.message + ' - use the simulator below.'); alert('Cannot start sensors: ' + e.message); }
  });
  $('btnStop').addEventListener('click', stopMonitoring);
  function stopMonitoring() {
    window.removeEventListener('devicemotion', onMotion);
    if (gpsWatch !== null) navigator.geolocation.clearWatch(gpsWatch);
    if (wakeLock) { try { wakeLock.release(); } catch (e) { /* ignore */ } wakeLock = null; }
    monitoring = false; gpsWatch = null; recording = false; $('btnRec').textContent = 'Start recording sensors';
    $('btnStart').style.display = 'block'; $('btnStop').style.display = 'none';
    log('Monitoring stopped.'); status();
  }

  // ---------------------------------------------------------------- recorder
  $('btnRec').addEventListener('click', function () {
    if (!recording) {
      if (!monitoring || simulating) { alert('Start trip monitoring first (real sensors).'); return; }
      recRows = []; recT0 = performance.now() / 1000; recording = true;
      $('btnRec').textContent = 'Stop and download CSV'; log('Recording...');
    } else {
      recording = false; $('btnRec').textContent = 'Start recording sensors';
      var csv = 't,ax,ay,az,speed_kmh\n' + recRows.map(function (r) { return r.join(','); }).join('\n');
      var a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
      a.download = 'trace_' + new Date().toISOString().replace(/[:.]/g, '-') + '.csv'; a.click();
      log('Saved ' + recRows.length + ' samples.');
    }
  });

  // ---------------------------------------------------------------- simulator (synthetic, same detector)
  function mulberry32(a) { return function () { a |= 0; a = a + 0x6D2B79F5 | 0; var t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  function makeScenario(kind, seed) {
    var r = mulberry32(seed), HZ = 50, dur = 22, n = dur * HZ, te = 8 + r() * 2, out = [], i;
    function gauss() { var u = 0, v; while (u === 0) u = r(); v = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }
    var v0, pk, dec, f, spikes, vAt, sigAt, baseAt;
    if (kind === 'crash') { v0 = 58; pk = 9.1; dec = 1.6; spikes = [[te, pk], [te + 0.25, pk * 0.5]]; }
    if (kind === 'bump') { v0 = 35; f = 0.7; pk = 3.6; spikes = [[te, pk], [te + 0.15, pk * 0.7]]; }
    if (kind === 'drop') { v0 = 0; pk = 8; spikes = [[te, pk], [te + 0.2, 3]]; }
    if (kind === 'brake') { v0 = 50; dec = 4; spikes = []; }
    var rn = function (v) { return 0.25 + 0.012 * v; };
    vAt = function (t) {
      if (kind === 'crash') return t < te ? v0 : Math.max(0, v0 * (1 - (t - te) / dec));
      if (kind === 'bump') return v0 * (1 - (1 - f) * Math.exp(-Math.pow((t - te) / 1.2, 2)));
      if (kind === 'drop') return 0;
      return t < te ? v0 : Math.max(0, v0 * (1 - (t - te) / dec));
    };
    sigAt = function (t) {
      if (kind === 'crash') { if (t < te) return rn(v0); if (t < te + 1.2) return 3 * Math.exp(-(t - te) / 0.5); return 0.04; }
      if (kind === 'bump') return rn(v0);
      if (kind === 'drop') { if (t < te) return 0.15; if (t < te + 0.8) return 2 * Math.exp(-(t - te) / 0.4); return 0.04; }
      return vAt(t) > 1 ? rn(v0) : 0.04;
    };
    baseAt = function (t) { return (kind === 'brake' && t > te && t < te + dec) ? Math.sqrt(G * G + Math.pow(v0 / 3.6 / dec, 2)) : G; };
    var gpsNext = 0.3;
    for (i = 0; i < n; i++) {
      var t = i / HZ, a = baseAt(t) + gauss() * sigAt(t), v = null, k;
      for (k = 0; k < spikes.length; k++) a = Math.max(a, G * spikes[k][1] * Math.exp(-Math.pow((t - spikes[k][0]) / 0.04, 2)));
      if (t >= gpsNext) { v = Math.max(0, vAt(t - 0.5) + gauss()); gpsNext += 1; }
      out.push({ t: t, a: a, v: v });
    }
    return out;
  }
  var EXPLAIN = {
    crash: '',
    bump: 'Spike seen, but the vehicle kept moving - not a crash, no alert.',
    drop: 'Spike seen, but the phone was not in a moving vehicle - not a crash, no alert.',
    brake: 'Strong braking but no impact spike - not a crash, no alert.'
  };
  function simulate(kind) {
    if (simulating || alertActive) return;
    if (monitoring && !simulating) { alert('Stop real monitoring before simulating.'); return; }
    var samples = makeScenario(kind, kind === 'crash' ? 11 : 5), idx = 0, simT = 0, fired = false, peak = 0;
    det = new GHDetector.CrashDetector(); hist = []; simulating = true; monitoring = true;
    beep(600, 60); log('SIMULATING "' + kind + '" (synthetic data, 4x speed)'); status();
    simTimer = setInterval(function () {
      simT += 0.16;
      while (idx < samples.length && samples[idx].t <= simT) {
        var s = samples[idx++]; peak = Math.max(peak, s.a / G);
        if (s.v !== null) cur.speed = s.v;
        if (alertActive) continue;
        var before = alertActive; feed(s.t, s.a, s.v);
        if (!before && alertActive) fired = true;
      }
      status();
      if (idx >= samples.length) {
        clearInterval(simTimer); simTimer = null; simulating = false;
        if (!alertActive) { monitoring = false; cur.speed = null; }
        if (!fired) log('Simulation finished: peak ' + peak.toFixed(1) + ' g. ' + EXPLAIN[kind]);
        status();
      }
    }, 40);
  }
  $('simCrash').onclick = function () { simulate('crash'); };
  $('simBump').onclick = function () { simulate('bump'); };
  $('simDrop').onclick = function () { simulate('drop'); };
  $('simBrake').onclick = function () { simulate('brake'); };

  // ---------------------------------------------------------------- crash -> countdown -> send
  var pendingEvent = null, pendingSim = false;
  function onCrash(ev, sim) {
    alertActive = true; pendingEvent = ev; pendingSim = sim;
    log('CRASH DETECTED: ' + ev.peak_g + ' g, ' + (ev.speed_before == null ? '?' : ev.speed_before) + ' km/h -> ' +
      (ev.speed_after == null ? '?' : ev.speed_after) + ' km/h (confidence ' + ev.confidence + ')');
    $('ovInfo').textContent = ev.peak_g + ' g impact' + (ev.speed_before != null ? ' at ~' + Math.round(ev.speed_before) + ' km/h' : '') +
      (sim ? '  (SIMULATION)' : '');
    $('overlay').classList.add('show');
    var left = COUNTDOWN_S; $('count').textContent = left; beep(880, 300);
    if (navigator.vibrate) navigator.vibrate([400, 200, 400, 200, 400]);
    clearInterval(countdownTimer);
    countdownTimer = setInterval(function () {
      left--; $('count').textContent = Math.max(left, 0);
      beep(left <= 5 ? 1200 : 880, 150);
      if (navigator.vibrate) navigator.vibrate(150);
      if (left <= 0) { clearInterval(countdownTimer); $('overlay').classList.remove('show'); dispatchAlert(); }
    }, 1000);
  }
  $('btnImOk').addEventListener('click', function () {
    clearInterval(countdownTimer); $('overlay').classList.remove('show');
    alertActive = false; pendingEvent = null;
    if (simulating === false && !gpsWatch) monitoring = false;
    log('Rider cancelled - false alarm avoided. No alert sent.'); status();
  });

  async function currentFix() {
    if (pendingSim) return SIM_FIX;
    if (lastFix) return lastFix;
    if (!navigator.geolocation) return null;
    return new Promise(function (res) {
      navigator.geolocation.getCurrentPosition(function (p) { res({ lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }); },
        function () { res(null); }, { timeout: 5000, maximumAge: 60000 });
    });
  }
  async function dispatchAlert() {
    var fix = await currentFix(), ev = pendingEvent, p = profile();
    var payload = {
      client_id: uuid(), lat: fix ? fix.lat : null, lon: fix ? fix.lon : null, accuracy_m: fix ? fix.acc : null,
      speed_kmh: ev.speed_before, peak_g: ev.peak_g, severity: ev.severity, confidence: ev.confidence,
      name: p.name, phone: p.phone, blood_group: p.blood_group, contact: p.contact,
      simulated: pendingSim, detected_at: Date.now() / 1000
    };
    var q = loadQ(); q.push(payload); saveQ(q);
    alertActive = false; pendingEvent = null; monitoring = !!gpsWatch; cur.speed = null;
    log('Sending alert...'); renderSent(payload, 'sending'); status();
    flush();
  }

  function loadQ() { try { return JSON.parse(localStorage.getItem('gh_queue') || '[]'); } catch (e) { return []; } }
  function saveQ(q) { localStorage.setItem('gh_queue', JSON.stringify(q)); }
  async function flush() {
    if (flushing) return; flushing = true;
    try {
      var q = loadQ();
      while (q.length) {
        var p = q[0], ctl = new AbortController(), to = setTimeout(function () { ctl.abort(); }, 8000), r;
        try {
          r = await fetch('/api/alerts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(p), signal: ctl.signal });
          clearTimeout(to);
          if (r.ok) { q.shift(); saveQ(q); log('Alert delivered to control room.'); renderSent(p, 'sent'); startPoll(p); continue; }
          if (r.status >= 400 && r.status < 500 && r.status !== 429) { q.shift(); saveQ(q); log('Server rejected alert: ' + r.status); renderSent(p, 'rejected'); continue; }
          throw new Error('server ' + r.status);
        } catch (e) {
          clearTimeout(to); log('No connection - alert queued, retrying. Use the SMS button.'); renderSent(p, 'offline');
          clearTimeout(retryTimer); retryTimer = setTimeout(flush, 10000); break;
        }
      }
    } finally { flushing = false; }
  }
  window.addEventListener('load', function () { var q = loadQ(); if (q.length) { renderSent(q[0], 'offline'); flush(); } });

  function smsHref(p) {
    if (p.lat == null) return null;
    var body = 'GH1 ' + p.lat.toFixed(5) + ' ' + p.lon.toFixed(5) + ' ' + p.peak_g + ' ' + Math.round(p.speed_kmh || 0) + ' ' + (p.name || '');
    return 'sms:' + SMS_NUMBER + '?&body=' + encodeURIComponent(body.trim());
  }
  function renderSent(p, state) {
    var c = $('sentCard'), h = '';
    c.style.display = 'block'; c.className = 'card sent';
    if (state === 'sending') h = '<div class="big">Sending alert...</div>';
    if (state === 'sent') h = '<div class="big" style="color:var(--green)">Alert received by control room</div><div id="stat" class="muted">Waiting for dispatcher...</div>' +
      '<br><button class="btn small" id="btnSafe">I\'m safe &mdash; cancel alert</button>';
    if (state === 'rejected') h = '<div class="big" style="color:var(--red)">Alert rejected by server</div><div class="muted">Call 108 / 112 directly.</div>';
    if (state === 'offline') {
      var href = smsHref(p);
      c.className = 'card sent'; c.style.borderColor = 'var(--amber)';
      h = '<div class="big" style="color:var(--amber)">NOT SENT YET - no signal</div><div class="muted">Retrying automatically. You can also send by SMS now:</div><br>' +
        (href ? '<a class="btn danger block" href="' + href + '">Send alert by SMS</a><div class="note">Opens your SMS app with the message ready; press send. (Browsers cannot send SMS silently.)</div>'
              : '<div class="muted">No GPS fix, so no SMS text could be prepared. Call 108 / 112.</div>') +
        '<div class="note">Always dial <b>112</b> / <b>108</b> if you can.</div>';
    }
    if (state !== 'offline') c.style.borderColor = '';
    c.innerHTML = h;
    var safe = $('btnSafe');
    if (safe) safe.onclick = function () {
      fetch('/api/alerts/' + encodeURIComponent(p.client_id) + '/cancel', { method: 'POST' }).then(function () { log('Alert cancelled by rider.'); });
    };
  }
  var STATUS_TXT = { new: 'Waiting for dispatcher...', dispatched: 'Ambulance dispatched', on_scene: 'Ambulance on scene', transporting: 'On the way to hospital', closed: 'Case closed', false_alarm: 'Alert cancelled' };
  function startPoll(p) {
    clearInterval(pollTimer);
    function tick() {
      fetch('/api/alerts/' + encodeURIComponent(p.client_id) + '/status').then(function (r) { return r.json(); }).then(function (s) {
        var el = $('stat'); if (!el || !s.status) return;
        var t = STATUS_TXT[s.status] || s.status;
        if (s.ambulance) t += ' - ' + s.ambulance + (s.eta_min != null ? ', ETA ~' + s.eta_min + ' min' : '');
        if (s.hospital) t += ' -> ' + s.hospital;
        el.textContent = t;
        if (s.status === 'closed' || s.status === 'false_alarm') clearInterval(pollTimer);
      }).catch(function () { /* offline - keep trying */ });
    }
    tick(); pollTimer = setInterval(tick, 4000);
  }
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(function () { /* optional */ });
})();
