/* GoldenHour control room dashboard (polls every 3 s). */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  var LABEL = { new: 'NEW', dispatched: 'Dispatched', on_scene: 'On scene', transporting: 'Transporting', closed: 'Closed', false_alarm: 'False alarm' };
  var incidents = [], selected = null, seen = null, soundOn = false, audio = null;
  var map = null, layers = { inc: {}, h: {}, a: {}, lines: null };
  var resources = { hospitals: [], ambulances: [] }, pick = { amb: null, hosp: null };
  var fmt = function (s) { if (s == null) return '-'; s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

  function api(path, opts) {
    return fetch(path, opts).then(function (r) {
      if (r.status === 401) { location.href = '/login'; throw new Error('login'); }
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; });
    });
  }
  function post(path, body) { return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); }

  // ------------------------------------------------------------ sound
  $('btnSound').onclick = function () {
    soundOn = !soundOn; $('btnSound').textContent = 'Sound: ' + (soundOn ? 'on' : 'off');
    if (soundOn) { beep(); }
  };
  function beep() {
    try {
      if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.25, 0.5].forEach(function (d) {
        var o = audio.createOscillator(), g = audio.createGain();
        o.frequency.value = 940; g.gain.value = 0.2; o.connect(g); g.connect(audio.destination);
        o.start(audio.currentTime + d); o.stop(audio.currentTime + d + 0.15);
      });
    } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------ map
  function initMap() {
    if (typeof L === 'undefined') { $('map').innerHTML = '<div class="nomap">Map library could not load (no internet). The incident list and dispatch still work.</div>'; return; }
    map = L.map('map', { zoomControl: true }).setView([11.25, 76.85], 10);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
    layers.lines = L.layerGroup().addTo(map);
  }
  function icon(cls, txt) { return L.divIcon({ className: '', html: '<div class="mk ' + cls + '">' + txt + '</div>', iconSize: [26, 26], iconAnchor: [13, 13] }); }
  function drawResources() {
    if (!map) return;
    resources.hospitals.forEach(function (h) {
      if (!layers.h[h.id]) layers.h[h.id] = L.marker([h.lat, h.lon], { icon: icon('h', 'H') }).addTo(map).bindTooltip(h.name);
    });
    resources.ambulances.forEach(function (a) {
      var m = layers.a[a.id], cls = 'a' + (a.status === 'available' ? '' : ' busy');
      if (!m) layers.a[a.id] = L.marker([a.lat, a.lon], { icon: icon(cls, 'A') }).addTo(map).bindTooltip(a.callsign + ' (' + a.status + ')');
      else { m.setLatLng([a.lat, a.lon]); m.setIcon(icon(cls, 'A')); m.setTooltipContent(a.callsign + ' (' + a.status + ')'); }
    });
  }
  function drawIncidents() {
    if (!map) return;
    var ids = {}; incidents.forEach(function (i) { ids[i.id] = 1; if (i.lat == null) return;
      if (!layers.inc[i.id]) layers.inc[i.id] = L.marker([i.lat, i.lon], { icon: icon('inc', '!'), zIndexOffset: 1000 }).addTo(map)
        .on('click', function () { select(i.id); });
    });
    Object.keys(layers.inc).forEach(function (k) { if (!ids[k]) { map.removeLayer(layers.inc[k]); delete layers.inc[k]; } });
  }
  function drawLines() {
    if (!map) return; layers.lines.clearLayers();
    var i = current(); if (!i || i.lat == null) return;
    var amb = i.ambulance || (i.suggest_ambulances || []).filter(function (a) { return a.id === pick.amb; })[0];
    var hosp = i.hospital || (i.suggest_hospitals || []).filter(function (h) { return h.id === pick.hosp; })[0];
    if (amb) L.polyline([[amb.lat, amb.lon], [i.lat, i.lon]], { color: '#22c55e', dashArray: '6 6' }).addTo(layers.lines);
    if (hosp) L.polyline([[i.lat, i.lon], [hosp.lat, hosp.lon]], { color: '#38bdf8', dashArray: '6 6' }).addTo(layers.lines);
  }
  function current() { return incidents.filter(function (i) { return i.id === selected; })[0]; }

  // ------------------------------------------------------------ list
  function renderKpis(m) {
    $('kOpen').textContent = m.open; $('kWait').textContent = m.awaiting_dispatch;
    $('kTtd').textContent = m.median_time_to_dispatch_s == null ? '-' : fmt(m.median_time_to_dispatch_s);
    $('kEta').textContent = m.median_ambulance_eta_min == null ? '-' : m.median_ambulance_eta_min + ' min';
  }
  function renderList() {
    var el = $('list');
    if (!incidents.length) { el.innerHTML = '<div class="muted card">No open incidents. Alerts from the rider app appear here instantly.</div>'; return; }
    el.innerHTML = incidents.map(function (i) {
      var src = i.simulated ? 'SIM' : i.source.toUpperCase();
      return '<div class="inc' + (i.id === selected ? ' sel' : '') + (i.status === 'new' ? ' fresh' : '') + '" data-id="' + i.id + '">' +
        '<div class="t"><span class="who">' + esc(i.name || 'Unknown rider') + '</span><span class="pill ' + i.severity + '">' + i.severity + '</span></div>' +
        '<div class="t small" style="margin-top:4px"><span><span class="pill ' + i.status + '">' + LABEL[i.status] + '</span> <span class="pill src">' + esc(src) + '</span></span>' +
        '<span class="muted tick" data-t="' + i.created_at + '"></span></div>' +
        '<div class="small muted" style="margin-top:4px">' + (i.peak_g != null ? i.peak_g + ' g' : '') + (i.speed_kmh != null ? ' &middot; ' + Math.round(i.speed_kmh) + ' km/h' : '') +
        (i.lat == null ? ' &middot; <b style="color:var(--amber)">no location</b>' : '') + '</div></div>';
    }).join('');
    Array.prototype.forEach.call(el.querySelectorAll('.inc'), function (n) { n.onclick = function () { select(+n.dataset.id); }; });
    tick();
  }
  function tick() {
    var now = Date.now() / 1000;
    Array.prototype.forEach.call(document.querySelectorAll('.tick'), function (n) { n.textContent = fmt(now - (+n.dataset.t)) + ' ago'; });
  }
  setInterval(tick, 1000);

  // ------------------------------------------------------------ detail
  function select(id) {
    selected = id; var i = current();
    pick.amb = i && i.suggest_ambulances && i.suggest_ambulances[0] ? i.suggest_ambulances[0].id : null;
    pick.hosp = i && i.suggest_hospitals && i.suggest_hospitals[0] ? i.suggest_hospitals[0].id : null;
    renderList(); renderDetail(true); drawLines();
    if (map && i && i.lat != null) map.setView([i.lat, i.lon], Math.max(map.getZoom(), 11));
  }
  function renderDetail(force) {
    var i = current(), el = $('detail');
    if (!i) { el.innerHTML = '<span class="muted">Select an incident.</span>'; return; }
    if (!force && el.dataset.sig === i.status + '|' + i.id) return;   // do not clobber the dispatcher's selection on each poll
    el.dataset.sig = i.status + '|' + i.id;
    var h = '<div class="t" style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:18px">' + esc(i.name || 'Unknown rider') + '</b>' +
      '<span><span class="pill ' + i.severity + '">' + i.severity + '</span> <span class="pill ' + i.status + '">' + LABEL[i.status] + '</span></span></div>';
    h += '<div class="small muted" style="margin:4px 0 8px">' +
      (i.simulated ? '<b style="color:var(--amber)">SIMULATED ALERT</b> &middot; ' : '') +
      'Impact ' + esc(i.peak_g) + ' g &middot; speed ' + (i.speed_kmh != null ? Math.round(i.speed_kmh) + ' km/h' : '?') +
      ' &middot; detector confidence ' + esc(i.confidence) + '</div>';
    h += '<div class="small">Phone: <b>' + esc(i.phone || '-') + '</b> &nbsp; Blood group: <b>' + esc(i.blood_group || '-') + '</b> &nbsp; Contact: <b>' + esc(i.contact || '-') + '</b></div>';
    if (i.lat != null) h += '<div class="small">Location: ' + i.lat.toFixed(5) + ', ' + i.lon.toFixed(5) + ' (&plusmn;' + Math.round(i.accuracy_m || 0) + ' m) &middot; ' +
      '<a target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=' + i.lat + '&mlon=' + i.lon + '#map=16/' + i.lat + '/' + i.lon + '">open map</a></div>';
    else h += '<div class="small" style="color:var(--amber)"><b>No GPS location received &mdash; call the rider on ' + esc(i.phone || 'their number') + '.</b></div>';

    if (i.status === 'new' && i.suggest_hospitals) {
      h += '<table style="margin-top:10px"><tr><th></th><th>Ambulance</th><th>Base</th><th>Dist</th><th>ETA</th></tr>' +
        (i.suggest_ambulances.length ? i.suggest_ambulances.map(function (a) {
          return '<tr class="' + (a.id === pick.amb ? 'pick' : '') + '"><td><input type="radio" name="amb" value="' + a.id + '"' + (a.id === pick.amb ? ' checked' : '') + ' style="width:auto"></td><td><b>' + esc(a.callsign) + '</b></td><td>' + esc(a.base) + '</td><td>' + a.distance_km + ' km</td><td>~' + a.eta_min + ' min</td></tr>';
        }).join('') : '<tr><td colspan="5" style="color:var(--amber)">No ambulance available &mdash; escalate to neighbouring district.</td></tr>') + '</table>';
      h += '<table style="margin-top:10px"><tr><th></th><th>Hospital (best first)</th><th>Capability</th><th>Dist</th><th>ETA</th></tr>' +
        i.suggest_hospitals.map(function (x) {
          return '<tr class="' + (x.id === pick.hosp ? 'pick' : '') + '"><td><input type="radio" name="hosp" value="' + x.id + '"' + (x.id === pick.hosp ? ' checked' : '') + ' style="width:auto"></td><td><b>' + esc(x.name) + '</b></td><td class="small">' + esc(x.why) + '</td><td>' + x.distance_km + ' km</td><td>~' + x.eta_min + ' min</td></tr>';
        }).join('') + '</table>';
      h += '<div class="dispatch-bar"><button class="btn primary" id="btnDispatch"' + (pick.amb ? '' : ' disabled') + '>Dispatch ambulance</button>' +
        '<button class="btn small" id="btnFalse">Mark false alarm</button><span class="small muted" id="msg"></span></div>';
    } else if (i.status === 'new') {
      h += '<div class="dispatch-bar"><button class="btn small" id="btnFalse">Mark false alarm</button></div>';
    } else {
      h += '<div style="margin-top:10px" class="small">Ambulance: <b>' + esc(i.ambulance ? i.ambulance.callsign : '-') + '</b> (ETA ~' + esc(i.eta_min) + ' min) &rarr; ' +
        '<b>' + esc(i.hospital ? i.hospital.name : '-') + '</b><br>Alert-to-dispatch: <b>' + fmt(i.time_to_dispatch_s) + '</b> (min:sec)</div>';
      var next = { dispatched: ['on_scene', 'Ambulance on scene'], on_scene: ['transporting', 'Transporting to hospital'], transporting: ['closed', 'Arrived &mdash; close case'] }[i.status];
      h += '<div class="dispatch-bar">' + (next ? '<button class="btn primary" id="btnNext" data-s="' + next[0] + '">' + next[1] + '</button>' : '') +
        (i.status !== 'closed' && i.status !== 'false_alarm' ? '<button class="btn small" id="btnFalse">Mark false alarm</button>' : '') + '<span class="small muted" id="msg"></span></div>';
    }
    if (i.notifications && i.notifications.length) {
      h += '<div class="note" style="margin-top:10px">Emergency-contact SMS (' + (i.notifications[0].simulated ? '<b>simulated</b> - provider not connected' : 'sent') + '): ' + esc(i.notifications[0].to_number) + ' &mdash; &ldquo;' + esc(i.notifications[0].body) + '&rdquo;</div>';
    }
    el.innerHTML = h;
    Array.prototype.forEach.call(el.querySelectorAll('input[name=amb]'), function (r) { r.onchange = function () { pick.amb = +r.value; renderDetail(true); drawLines(); }; });
    Array.prototype.forEach.call(el.querySelectorAll('input[name=hosp]'), function (r) { r.onchange = function () { pick.hosp = +r.value; renderDetail(true); drawLines(); }; });
    var d = $('btnDispatch'); if (d) d.onclick = function () {
      d.disabled = true;
      post('/api/incidents/' + i.id + '/dispatch', { ambulance_id: pick.amb, hospital_id: pick.hosp }).then(refresh)
        .catch(function (e) { $('msg').textContent = e.message; d.disabled = false; refresh(); });
    };
    var n = $('btnNext'); if (n) n.onclick = function () { post('/api/incidents/' + i.id + '/status', { status: n.dataset.s }).then(refresh).catch(function (e) { $('msg').textContent = e.message; }); };
    var f = $('btnFalse'); if (f) f.onclick = function () { post('/api/incidents/' + i.id + '/status', { status: 'false_alarm' }).then(refresh); };
  }

  // ------------------------------------------------------------ polling
  function refresh() {
    return Promise.all([api('/api/incidents'), api('/api/resources')]).then(function (res) {
      var data = res[0]; resources = res[1];
      var newOnes = data.incidents.filter(function (i) { return i.status === 'new'; }).map(function (i) { return i.id; });
      if (seen !== null && newOnes.some(function (id) { return seen.indexOf(id) < 0; })) { if (soundOn) beep(); }
      seen = (seen || []).concat(newOnes);
      incidents = data.incidents;
      if (selected === null && incidents.length) { select(incidents[0].id); }
      else if (selected !== null && !current()) { selected = null; $('detail').dataset.sig = ''; }
      renderKpis(data.metrics); renderList(); renderDetail(false); drawResources(); drawIncidents(); drawLines();
    }).catch(function () { /* transient */ });
  }
  $('btnReset').onclick = function () {
    if (confirm('Clear ALL incidents and free all ambulances? (demo only)')) post('/api/demo/reset').then(function () { selected = null; seen = null; layers.lines && layers.lines.clearLayers(); refresh(); });
  };
  initMap(); refresh(); setInterval(refresh, 3000);
})();
