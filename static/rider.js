/* GoldenHour rider app: sensors -> detector -> countdown -> alert (data, queue, or SMS). */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var G = GHDetector.G, COUNTDOWN_S = 20, SMS_NUMBER = $('app').dataset.sms;
  // Logged-in riders: crash / phone-drop / unusual motion start the SERVER's safety timer (GHSafety); guests keep the old 20 s flow.
  var ACCT = !!$('app').dataset.account && !!window.GHSafety, watcher = (ACCT && window.GHWatch) ? new GHWatch.Watcher() : null;
  var SIM_COUNTDOWN_S = 20;                // simulator only: a shorter demo clock (the server ignores this for real alerts)
  var SIM_FIX = { lat: 11.3240, lon: 76.8842, acc: 12 };   // demo: Coonoor ghat road

  // Detector choice: rules (default) or one of two experimental learned models (opt-in).
  var MODEL_FILES = { 'ml-v1': '/static/ml_model_v1.json', 'ml-v2': '/static/ml_model.json', 'ml-v3': '/static/ml_model_v3.json' };
  var mlModels = {}, detMode = localStorage.getItem('gh_detector');
  if (!Object.prototype.hasOwnProperty.call(MODEL_FILES, detMode)) detMode = 'rules';
  function loadModels() {
    return Promise.all(Object.keys(MODEL_FILES).map(function (k) {
      return fetch(MODEL_FILES[k]).then(function (r) { return r.ok ? r.json() : null; })
        .then(function (m) { mlModels[k] = m; }).catch(function () { mlModels[k] = null; });
    }));
  }
  function makeDetector() {
    if (detMode !== 'rules' && mlModels[detMode] && window.GHML) return new GHML.HybridDetector(mlModels[detMode]);
    return new GHDetector.CrashDetector();
  }
  var det = makeDetector();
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
  if ($('app').dataset.profile) {                      // signed-in: the account is the source of truth for the offline fallback alert
    try { var acctP = JSON.parse($('app').dataset.profile); FIELDS.forEach(function (f) { if (acctP[f]) $(f).value = acctP[f]; }); } catch (e) { /* ignore */ }
  }
  function profile() { return { name: $('name').value, phone: $('phone').value, blood_group: $('blood').value, contact: $('contact').value }; }

  // ---------------------------------------------------------------- chart
  var cv = $('g'), cx = cv.getContext('2d');
  function fitCanvas() {
    var r = window.devicePixelRatio || 1, w = Math.round(cv.clientWidth * r), h = Math.round(cv.clientHeight * r);
    if (w && (cv.width !== w || cv.height !== h)) { cv.width = w; cv.height = h; }
  }
  function draw() {
    fitCanvas();
    var W = cv.width, H = cv.height, span = 8, maxG = 12, r = window.devicePixelRatio || 1;
    cx.clearRect(0, 0, W, H);
    cx.strokeStyle = 'rgba(255,255,255,.06)'; cx.lineWidth = 1;
    for (var gy = 2; gy < maxG; gy += 2) { var yy = H - gy / maxG * H; cx.beginPath(); cx.moveTo(0, yy); cx.lineTo(W, yy); cx.stroke(); }
    cx.strokeStyle = 'rgba(255,77,79,.8)'; cx.lineWidth = 1 * r; cx.setLineDash([6 * r, 4 * r]);
    var y4 = H - (4 / maxG) * H; cx.beginPath(); cx.moveTo(0, y4); cx.lineTo(W, y4); cx.stroke(); cx.setLineDash([]);
    if (hist.length > 1) {
      var tn = hist[hist.length - 1][0], i, x, y;
      cx.beginPath();
      for (i = 0; i < hist.length; i++) {
        x = W - ((tn - hist[i][0]) / span) * W; y = H - Math.min(hist[i][1], maxG) / maxG * H;
        if (i === 0) cx.moveTo(x, y); else cx.lineTo(x, y);
      }
      cx.strokeStyle = '#4da3ff'; cx.lineWidth = 2 * r; cx.lineJoin = 'round'; cx.stroke();
      cx.lineTo(W, H); cx.lineTo(W - ((tn - hist[0][0]) / span) * W, H); cx.closePath();
      var gr = cx.createLinearGradient(0, 0, 0, H); gr.addColorStop(0, 'rgba(77,163,255,.35)'); gr.addColorStop(1, 'rgba(77,163,255,0)');
      cx.fillStyle = gr; cx.fill();
    }
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  var MODE_NAME = { rules: 'Rules', 'ml-v1': 'Learned v1', 'ml-v2': 'Learned v2', 'ml-v3': 'Learned v3' };
  function status() {
    var state = monitoring ? (simulating ? 'sim' : 'watch') : 'off';
    $('ring').className = 'ring' + (state === 'off' ? '' : ' ' + state);
    $('vState').textContent = state === 'off' ? 'off' : (simulating ? 'simulating' : 'watching');
    $('tState').className = 'tile' + (state === 'watch' ? ' ok' : '');
    $('heroTitle').textContent = state === 'off' ? 'Monitoring is off' : (simulating ? 'Simulation running' : 'Watching your ride');
    var idleText = ACCT ? 'Mount the phone and start a trip. A crash, a phone drop or unusual motion starts a safety timer; if you do not hold the cancel button for 3 seconds before it ends, the ambulance line and your contacts are alerted. The timer runs on the server, so it still works if this screen breaks.'
                        : 'Mount the phone, keep the screen on, and start a trip. A crash starts a 20-second countdown before anyone is alerted.';
    $('heroSub').textContent = state === 'off' ? idleText
      : (simulating ? 'Synthetic sensor data is running through the real detector.'
                    : 'Detector: ' + MODE_NAME[detMode] + '. Keep this screen open and the phone mounted.');
    $('vGps').textContent = cur.speed == null ? '-' : Math.round(cur.speed);
    $('vG').textContent = cur.g.toFixed(1);
    setChip('chipNet', 'Network', navigator.onLine ? 'online' : 'OFFLINE', navigator.onLine ? 'ok' : 'bad');
    $('btnStart').style.display = monitoring ? 'none' : 'flex';
    $('btnStop').style.display = monitoring && !simulating ? 'flex' : 'none';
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
    if (watcher && !GHSafety.active()) {
      var w = watcher.push(t, mag);
      if (w) startSafety(w.trigger, { peak_g: w.peak_g }, simulating);
    }
  }
  function startSafety(kind, info, sim) {
    var fix = sim ? SIM_FIX : lastFix;
    log('SAFETY TIMER (' + kind + '): ' + (info.peak_g ? info.peak_g + ' g' : '') + (sim ? ' [simulation]' : ''));
    GHSafety.trigger(kind, { lat: fix ? fix.lat : null, lon: fix ? fix.lon : null, acc: fix ? fix.acc : null, peak_g: info.peak_g,
      speed_kmh: cur.speed, simulated: !!sim, countdown_s: sim ? SIM_COUNTDOWN_S : null }).then(function (r) {
      if (r && r.status) return;                       // the server has the timer: nothing more to do here
      // Could not reach the server (no signal): fall back to the on-phone 20 s countdown, whose alert is queued and offers an SMS.
      log('No connection to the server - using the on-phone countdown instead.');
      if (alertActive) return;
      onCrashLocal({ peak_g: info.peak_g || 0, severity: 'major', confidence: 'medium', speed_before: cur.speed, speed_after: null, detector: 'safety-offline' }, !!sim);
    });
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
    if (ACCT) GHSafety.reportPosition(lastFix);
    cur.speed = kmh;
    if (kmh !== null && !simulating) det.addSpeed(performance.now() / 1000, kmh);
    status();
  }

  (function setupDetectorPicker() {
    var btns = document.querySelectorAll('#detSeg button'), msg = $('detMsg');
    var TEXT = {
      'rules': 'Rules (default): needs a hard impact, fast speed before it, a sudden stop and a still phone. Easy to explain, validated most.',
      'ml-v1': 'Learned model v1 (experimental): catches more low-speed falls and slides. The safer of the two on situations it has not seen. Synthetic training data only.',
      'ml-v2': 'Learned model v2 (experimental): trained on 2.5x more data and a wider range of sensor quality, so it copes better with a poor phone/GPS, but it reacted worse to unfamiliar bumps in tests. Synthetic data only.',
      'ml-v3': 'Learned model v3 (experimental): adds 9 shape features (how many impact peaks, pre-impact build-up, how fast speed collapses) and was trained against 5 more look-alike events (speed-bump series, kerb hits, rail crossings, emergency-stop jolts). Best on unfamiliar conditions in tests, but still fails our own held-out-family checks. Synthetic data only.'
    };
    function paint() {
      Array.prototype.forEach.call(btns, function (b) {
        var on = b.dataset.mode === detMode; b.classList.toggle('on', on); b.setAttribute('aria-checked', on ? 'true' : 'false');
      });
      msg.textContent = (detMode !== 'rules' && !mlModels[detMode]) ? 'Model file not available - using rules.' : TEXT[detMode];
      status();
    }
    loadModels().then(paint);
    Array.prototype.forEach.call(btns, function (b) {
      b.addEventListener('click', function () {
        if (monitoring || simulating) { alert('Stop monitoring first, then switch detector.'); return; }
        detMode = TEXT[b.dataset.mode] ? b.dataset.mode : 'rules'; localStorage.setItem('gh_detector', detMode);
        det = makeDetector(); paint(); log('Detector set to ' + detMode.toUpperCase());
      });
    });
    paint();
  })();

  // ---------------------------------------------------------------- dashcam (opt-in): keep the latest frame, send ONE still with the alert
  var camStream = null, camOn = localStorage.getItem('gh_cam') === '1', pendingSnap = null;
  function camMsg(t) { $('camMsg').textContent = t; }
  async function camStart() {
    if (camStream) return true;
    try {
      camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 640 } }, audio: false });
      $('camVideo').srcObject = camStream; $('camPreview').classList.add('on'); camMsg('Camera ready. Only one still is sent, and only if an alert goes out.');
      return true;
    } catch (e) {
      camStream = null; $('camToggle').checked = false; camOn = false; localStorage.setItem('gh_cam', '0');
      $('camPreview').classList.add('on'); camMsg('Camera unavailable: ' + (e.message || e.name) + '. Alerts will go without a photo.');
      return false;
    }
  }
  function camStop() {
    if (camStream) camStream.getTracks().forEach(function (t) { t.stop(); });
    camStream = null; $('camVideo').srcObject = null; $('camPreview').classList.remove('on');
  }
  function grabStill() {
    var v = $('camVideo');
    if (!camStream || !v.videoWidth) return null;
    var c = document.createElement('canvas'), w = Math.min(480, v.videoWidth);
    c.width = w; c.height = Math.round(v.videoHeight * w / v.videoWidth);
    c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
    var q = 0.6, d = c.toDataURL('image/jpeg', q);
    while (d.length > 150000 && q > 0.2) { q -= 0.1; d = c.toDataURL('image/jpeg', q); }
    return d.length <= 190000 ? d : null;
  }
  $('camToggle').checked = camOn;
  $('camToggle').addEventListener('change', function () {
    camOn = $('camToggle').checked; localStorage.setItem('gh_cam', camOn ? '1' : '0');
    if (camOn) camStart(); else camStop();
  });
  if (camOn) camStart();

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
      monitoring = true; det = makeDetector(); if (watcher) watcher.reset();
      log('Monitoring started. Keep this screen open.'); status();
    } catch (e) { log('Cannot start sensors: ' + e.message + ' - use the simulator below.'); alert('Cannot start sensors: ' + e.message); }
  });
  $('btnStop').addEventListener('click', stopMonitoring);
  function stopMonitoring() {
    window.removeEventListener('devicemotion', onMotion);
    if (gpsWatch !== null) navigator.geolocation.clearWatch(gpsWatch);
    if (wakeLock) { try { wakeLock.release(); } catch (e) { /* ignore */ } wakeLock = null; }
    monitoring = false; gpsWatch = null; recording = false; $('btnRec').textContent = 'Start recording sensors';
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
      if (kind === 'drop' && ACCT && t >= te - 0.45 && t < te) a = Math.abs(0.5 + gauss() * 0.3);   // free fall before the impact (a real drop has this)
      for (k = 0; k < spikes.length; k++) a = Math.max(a, G * spikes[k][1] * Math.exp(-Math.pow((t - spikes[k][0]) / 0.04, 2)));
      if (t >= gpsNext) { v = Math.max(0, vAt(t - 0.5) + gauss()); gpsNext += 1; }
      out.push({ t: t, a: a, v: v });
    }
    return out;
  }
  var EXPLAIN = {
    crash: '',
    bump: 'Spike seen, but the vehicle kept moving - not a crash, no alert.',
    drop: ACCT ? '' : 'Spike seen, but the phone was not in a moving vehicle - not a crash, no alert.',
    brake: 'Strong braking but no impact spike - not a crash, no alert.'
  };
  function simulate(kind) {
    if (simulating || alertActive) return;
    if (monitoring && !simulating) { alert('Stop real monitoring before simulating.'); return; }
    var samples = makeScenario(kind, kind === 'crash' ? 11 : 5), idx = 0, simT = 0, fired = false, peak = 0;
    det = makeDetector(); hist = []; simulating = true; monitoring = true; if (watcher) watcher.reset(); if (ACCT) GHSafety.reportPosition(SIM_FIX);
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
        if (!fired && !(ACCT && GHSafety.active())) log('Simulation finished: peak ' + peak.toFixed(1) + ' g. ' + EXPLAIN[kind]);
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
    if (ACCT) { startSafety('crash', { peak_g: ev.peak_g }, sim); return; }
    onCrashLocal(ev, sim);
  }
  function onCrashLocal(ev, sim) {
    alertActive = true; pendingEvent = ev; pendingSim = sim; pendingSnap = camOn ? grabStill() : null;
    log('CRASH DETECTED: ' + ev.peak_g + ' g, ' + (ev.speed_before == null ? '?' : ev.speed_before) + ' km/h -> ' +
      (ev.speed_after == null ? '?' : ev.speed_after) + ' km/h (confidence ' + ev.confidence + ')');
    $('ovInfo').textContent = ev.peak_g + ' g impact' + (ev.speed_before != null ? ' at ~' + Math.round(ev.speed_before) + ' km/h' : '') +
      (sim ? '  (SIMULATION)' : '');
    $('overlay').classList.add('show');
    var left = COUNTDOWN_S; $('count').textContent = left; $('cdFg').style.transition = 'none'; $('cdFg').style.strokeDashoffset = 0; beep(880, 300);
    setTimeout(function () { $('cdFg').style.transition = ''; }, 60);
    if (navigator.vibrate) navigator.vibrate([400, 200, 400, 200, 400]);
    clearInterval(countdownTimer);
    countdownTimer = setInterval(function () {
      left--; $('count').textContent = Math.max(left, 0); $('cdFg').style.strokeDashoffset = 628.3 * (1 - Math.max(left, 0) / COUNTDOWN_S);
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
      detector: ev.detector || 'rules', ml_prob: ev.ml_prob == null ? null : ev.ml_prob,
      name: p.name, phone: p.phone, blood_group: p.blood_group, contact: p.contact,
      simulated: pendingSim, detected_at: Date.now() / 1000
    };
    if (pendingSnap) payload.snapshot = pendingSnap;
    pendingSnap = null;
    var q = loadQ(); q.push(payload); saveQ(q);
    alertActive = false; pendingEvent = null; monitoring = !!gpsWatch; cur.speed = null;
    log('Sending alert...'); renderSent(payload, 'sending'); status();
    flush();
  }

  function loadQ() { try { return JSON.parse(localStorage.getItem('gh_queue') || '[]'); } catch (e) { return []; } }
  function saveQ(q) {
    try { localStorage.setItem('gh_queue', JSON.stringify(q)); }
    catch (e) { q.forEach(function (p) { delete p.snapshot; }); localStorage.setItem('gh_queue', JSON.stringify(q)); }   // storage full: drop photos, keep alerts
  }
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
      '<br><button class="btn small" id="btnSafe">I\'m safe &mdash; cancel alert</button>' +
      '<details class="aid"><summary>While you wait: what to do</summary><ul>' +
      '<li>Move out of traffic if you can. Switch on hazard lights.</li>' +
      '<li>If you can, call <b>112</b> or <b>108</b> as well. This alert is a backup, not a replacement.</li>' +
      '<li>Do not remove a helmet or move someone with neck or back pain unless there is fire or danger.</li>' +
      '<li>Press firmly on heavy bleeding with a clean cloth.</li></ul>' +
      '<div class="note">General guidance only, not medical advice. Written by the developers, not reviewed by a clinician: have one review it before real use.</div></details>';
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
