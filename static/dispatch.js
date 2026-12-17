/* RakshaRide control room (polls every 3 s): incident queue | map + camera feed | incident detail. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  var IC = {   // inline icons (same stroke style as templates/_icons.html)
    cam: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>',
    phone: '<svg class="ic" viewBox="0 0 24 24"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 005 5L15 13l5 2v4a2 2 0 01-2 2A16 16 0 013 6a2 2 0 012-2z"/></svg>',
    alert: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/></svg>',
    check: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 12l5 5L20 6"/></svg>',
    info: '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.5"/></svg>',
    siren: '<svg class="ic" viewBox="0 0 24 24"><path d="M7 18v-6a5 5 0 0110 0v6"/><path d="M5 18h14v3H5z"/><path d="M12 2v2M4.2 5.2l1.4 1.4M19.8 5.2l-1.4 1.4"/></svg>',
    sms: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>'
  };
  var LABEL = { new: 'NEW', dispatched: 'Dispatched', on_scene: 'On scene', transporting: 'Transporting', closed: 'Closed', false_alarm: 'False alarm' };
  var CAM_TXT = { collision: 'Collision', pedestrian_down: 'Pedestrian down', fire_smoke: 'Fire / smoke', stopped_vehicle: 'Stopped vehicle', wrong_way: 'Wrong-way vehicle', congestion: 'Congestion' };
  var incidents = [], selected = null, seen = null, soundOn = false, audio = null, camData = { cameras: [], recent_events: [] };
  var map = null, layers = { inc: {}, h: {}, a: {}, c: {}, b: {}, lines: null }, show = { c: true, h: true, a: true, b: false };
  var resources = { hospitals: [], ambulances: [] }, pick = { amb: null, hosp: null };
  var fmt = function (s) { if (s == null) return '-'; s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

  function api(path, opts) {
    return fetch(path, opts).then(function (r) {
      if (r.status === 401) { location.href = '/login'; throw new Error('login'); }
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; });
    });
  }
  function post(path, body) { return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); }

  // ------------------------------------------------------------ sound, lightbox, live pill
  $('btnSound').onclick = function () {
    soundOn = !soundOn; $('btnSound').querySelector('span').textContent = 'Sound ' + (soundOn ? 'on' : 'off');
    if (soundOn) beep();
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
  function lightbox(id, cap) { $('lbImg').src = '/api/snapshots/' + id; $('lbCap').textContent = cap || ''; $('lightbox').classList.add('show'); }
  $('lightbox').onclick = function () { $('lightbox').classList.remove('show'); };
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') $('lightbox').classList.remove('show'); });
  document.addEventListener('click', function (e) {
    var t = e.target.closest ? e.target.closest('[data-snap]') : null;
    if (t) { e.stopPropagation(); lightbox(t.dataset.snap, t.dataset.cap); }
  }, true);
  function live(ok) { var p = $('livePill'); p.className = 'live' + (ok ? '' : ' off'); p.querySelector('span').textContent = ok ? 'Live' : 'Offline'; }

  // ------------------------------------------------------------ map
  function initMap() {
    if (typeof L === 'undefined') { $('map').innerHTML = '<div class="nomap">Map library could not load (no internet). The incident list and dispatch still work.</div>'; return; }
    map = L.map('map', { zoomControl: true }).setView([11.25, 76.85], 10);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
    layers.lines = L.layerGroup().addTo(map);
  }
  function icon(cls, txt, size) { size = size || 30; return L.divIcon({ className: '', html: '<div class="mk ' + cls + '">' + txt + '</div>', iconSize: [size, size], iconAnchor: [size / 2, size / 2] }); }
  function setLayerVisible(kind, on) {
    if (!map) return;
    Object.keys(layers[kind]).forEach(function (k) { var m = layers[kind][k]; if (on) m.addTo(map); else map.removeLayer(m); });
  }
  Array.prototype.forEach.call(document.querySelectorAll('.toggle[data-layer]'), function (b) {
    b.onclick = function () { var k = b.dataset.layer; show[k] = !show[k]; b.classList.toggle('on', show[k]); setLayerVisible(k, show[k]); if (k === 'b') drawBlackspots(); };
  });
  // crash hotspots: counts per ~550 m cell, real incidents only (server aggregates; no individual records)
  function drawBlackspots() {
    if (!map || !show.b) return;
    api('/api/blackspots').then(function (d) {
      Object.keys(layers.b).forEach(function (k) { map.removeLayer(layers.b[k]); delete layers.b[k]; });
      (d.blackspots || []).forEach(function (s, n) {
        layers.b[n] = L.circle([s.lat, s.lon], { radius: 275, color: '#ff5a5c', weight: 1, fillColor: '#ff5a5c', fillOpacity: Math.min(0.55, 0.15 + s.count * 0.08) })
          .bindTooltip(s.count + ' incidents in this ~550 m cell').addTo(map);
      });
    }).catch(function () { /* optional layer */ });
  }
  function drawResources() {
    if (!map) return;
    resources.hospitals.forEach(function (h) {
      if (!layers.h[h.id]) { layers.h[h.id] = L.marker([h.lat, h.lon], { icon: icon('h', 'H') }).bindTooltip(h.name); if (show.h) layers.h[h.id].addTo(map); }
    });
    resources.ambulances.forEach(function (a) {
      var m = layers.a[a.id], cls = 'a' + (a.status === 'available' ? '' : ' busy');
      if (!m) { m = layers.a[a.id] = L.marker([a.lat, a.lon], { icon: icon(cls, 'A') }).bindTooltip(a.callsign + ' (' + a.status + ')'); if (show.a) m.addTo(map); }
      else { m.setLatLng([a.lat, a.lon]); m.setIcon(icon(cls, 'A')); m.setTooltipContent(a.callsign + ' (' + a.status + ')'); }
    });
    var now = Date.now() / 1000;
    camData.cameras.forEach(function (c) {
      var hot = c.last_event && now - c.last_event.created_at < 180, cls = 'c' + (hot ? ' hot' : ''), tip = c.name + (c.last_event ? ' - last: ' + (CAM_TXT[c.last_event.event_type] || c.last_event.event_type) : '');
      var m = layers.c[c.id];
      if (!m) { m = layers.c[c.id] = L.marker([c.lat, c.lon], { icon: icon(cls, '&#9679;', 26) }).bindTooltip(tip); if (show.c) m.addTo(map); }
      else { m.setIcon(icon(cls, '&#9679;', 26)); m.setTooltipContent(tip); }
    });
  }
  function drawIncidents() {
    if (!map) return;
    var ids = {};
    incidents.forEach(function (i) {
      ids[i.id] = 1; if (i.lat == null) return;
      if (!layers.inc[i.id]) layers.inc[i.id] = L.marker([i.lat, i.lon], { icon: icon('hotinc', '!'), zIndexOffset: 1000 }).addTo(map).on('click', function () { select(i.id); });
    });
    Object.keys(layers.inc).forEach(function (k) { if (!ids[k]) { map.removeLayer(layers.inc[k]); delete layers.inc[k]; } });
  }
  function drawLines() {
    if (!map) return; layers.lines.clearLayers();
    var i = current(); if (!i || i.lat == null) return;
    var amb = i.ambulance || (i.suggest_ambulances || []).filter(function (a) { return a.id === pick.amb; })[0];
    var hosp = i.hospital || (i.suggest_hospitals || []).filter(function (h) { return h.id === pick.hosp; })[0];
    if (amb) L.polyline([[amb.lat, amb.lon], [i.lat, i.lon]], { color: '#2fd18f', dashArray: '6 6' }).addTo(layers.lines);
    if (hosp) L.polyline([[i.lat, i.lon], [hosp.lat, hosp.lon]], { color: '#4da3ff', dashArray: '6 6' }).addTo(layers.lines);
    (i.camera_evidence || []).forEach(function (e) {
      var c = camData.cameras.filter(function (x) { return x.name === e.camera; })[0];
      if (c) L.polyline([[c.lat, c.lon], [i.lat, i.lon]], { color: '#a083ff', dashArray: '2 6', weight: 2 }).addTo(layers.lines);
    });
  }
  function current() { return incidents.filter(function (i) { return i.id === selected; })[0]; }

  // ------------------------------------------------------------ KPIs, camera feed
  function renderKpis(m) {
    $('kOpen').textContent = m.open; $('kWait').textContent = m.awaiting_dispatch;
    $('kTtd').textContent = m.median_time_to_dispatch_s == null ? '-' : fmt(m.median_time_to_dispatch_s);
    $('kEta').textContent = m.median_ambulance_eta_min == null ? '-' : m.median_ambulance_eta_min + ' min';
    var now = Date.now() / 1000;
    $('kCam').textContent = (camData.recent_events || []).filter(function (e) { return now - e.created_at < 600; }).length;
  }
  function renderCams() {
    var el = $('cams'), evs = camData.recent_events || [], now = Date.now() / 1000;
    $('camCount').textContent = camData.cameras.length + ' camera' + (camData.cameras.length === 1 ? '' : 's');
    if (!evs.length) { el.innerHTML = '<div class="empty" style="padding:16px;width:100%">' + IC.cam + '<div class="small">No camera events yet. Camera systems post to <code>/api/camera/events</code>; use <b>Simulate camera</b> to try it.</div></div>'; return; }
    el.innerHTML = evs.slice(0, 8).map(function (e) {
      var img = e.snapshot_id ? '<div class="img" data-snap="' + e.snapshot_id + '" data-cap="' + esc(e.camera + ' - ' + (CAM_TXT[e.event_type] || e.event_type)) + '"><img loading="lazy" src="/api/snapshots/' + e.snapshot_id + '" alt=""></div>'
                              : '<div class="img">' + IC.cam + '</div>';
      return '<div class="camcard">' + img + '<div class="b"><b title="' + esc(e.camera) + '">' + esc(e.camera) + '</b>' +
        '<span class="muted">' + esc(CAM_TXT[e.event_type] || e.event_type) + ' &middot; ' + Math.round(e.confidence * 100) + '% &middot; ' + fmt(now - e.created_at) + ' ago</span>' +
        (e.simulated ? ' <span class="pill src">SIM</span>' : '') + '</div></div>';
    }).join('');
  }

  // ------------------------------------------------------------ queue
  function badges(i) {
    var b = [], src = i.simulated ? 'SIM' : (i.source || '').toUpperCase();
    if (i.source === 'bystander') b.push('<span class="pill src">BYSTANDER</span><span class="pill new" style="box-shadow:inset 0 0 0 1px var(--gold);color:var(--gold);background:var(--gold-bg)">Unverified</span>');
    else if (i.source === 'camera') b.push('<span class="pill cam">Camera</span><span class="pill new" style="box-shadow:inset 0 0 0 1px var(--gold);color:var(--gold);background:var(--gold-bg)">Verify</span>');
    else if (i.source === 'overdue') b.push('<span class="pill src">' + (i.simulated ? 'SIM ' : '') + 'OVERDUE RIDER</span>');
    else if (i.source === 'safety') b.push('<span class="pill src">' + (i.simulated ? 'SIM ' : '') + 'SAFETY TIMER</span>' + (i.safety && i.safety.ignition && i.safety.ignition !== 'ok' ? '<span class="pill major">engine ' + esc({ cut: 'cut', cut_requested: 'cut pending', restore_requested: 'restoring' }[i.safety.ignition] || i.safety.ignition) + '</span>' : ''));
    else b.push('<span class="pill src">' + esc(src) + '</span>');
    if (i.simulated && i.source === 'camera') b.push('<span class="pill src">SIM</span>');
    if (i.detector && i.detector.indexOf('ml-') === 0) b.push('<span class="pill ml">ML ' + esc(i.detector.slice(3)) + '</span>');
    if (i.source !== 'camera' && (i.camera_evidence || []).length) b.push('<span class="pill cam">' + IC.cam + ' confirmed</span>');
    if ((i.related_incidents || []).length) b.push('<span class="pill src" title="Another open incident is close in space and time">possible duplicate</span>');
    return b.join(' ');
  }
  function renderList() {
    var el = $('list'); $('qCount').textContent = incidents.length;
    if (!incidents.length) { el.innerHTML = '<div class="empty">' + IC.siren + '<div><b>All quiet</b></div><div class="small">Alerts from riders, SMS and cameras appear here instantly.</div></div>'; return; }
    el.innerHTML = incidents.map(function (i) {
      var who = i.source === 'camera' ? esc(i.name || 'Camera') : (i.source === 'bystander' ? 'Bystander report' : esc(i.name || 'Unknown rider'));
      return '<div class="inc sev-' + i.severity + (i.id === selected ? ' sel' : '') + (i.status === 'new' ? ' fresh' : '') + '" data-id="' + i.id + '">' +
        '<div class="t"><span class="who">' + (i.source === 'camera' ? IC.cam : IC.phone) + who + '</span><span class="pill ' + i.severity + '">' + i.severity + '</span></div>' +
        '<div class="meta"><span class="pill ' + i.status + '">' + LABEL[i.status] + '</span>' + badges(i) + '<span class="muted small tick" style="margin-left:auto" data-t="' + i.created_at + '"></span></div>' +
        '<div class="small muted" style="margin-top:6px">' + (i.peak_g != null ? i.peak_g + ' g' : '') + (i.speed_kmh != null ? ' &middot; ' + Math.round(i.speed_kmh) + ' km/h' : '') +
        (i.lat == null ? ' <b style="color:var(--gold)">no location</b>' : '') + '</div></div>';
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
    if (map && i && i.lat != null) map.setView([i.lat, i.lon], Math.max(map.getZoom(), 12));
  }
  function evidenceHtml(i) {
    var h = '', evs = i.camera_evidence || [];
    if (i.source === 'camera') {
      h += '<div class="banner warn">' + IC.alert + '<div><b>Camera-detected &mdash; nobody has reported this.</b> Look at the frame before sending an ambulance. If it is real, dispatch; if not, mark a false alarm.</div></div>';
    } else if (evs.length) {
      h += '<div class="banner good">' + IC.check + '<div><b>Confirmed by ' + evs.length + ' camera event' + (evs.length > 1 ? 's' : '') + '</b> near this location &mdash; the rider alert is corroborated.</div></div>';
    }
    if ((i.related_incidents || []).length) {
      h += '<div class="banner info">' + IC.info + '<div>Possibly the same crash as ' + i.related_incidents.map(function (r) {
        return '<a href="#" data-goto="' + r.id + '">#' + r.id + ' (' + esc(r.source) + ')</a>'; }).join(', ') + '. Check before dispatching two ambulances.</div></div>';
    }
    evs.forEach(function (e) {
      var s = e.snapshot_ids && e.snapshot_ids[0];
      h += '<div class="evi">' + (s ? '<img src="/api/snapshots/' + s + '" alt="camera frame" data-snap="' + s + '" data-cap="' + esc(e.camera) + '">' : '') +
        '<div class="x"><b>' + esc(e.camera) + '</b>' + esc(CAM_TXT[e.event_type] || e.event_type) + ' &middot; ' + Math.round(e.confidence * 100) + '% confidence<br><span class="muted">' +
        e.distance_m + ' m away &middot; ' + (e.offset_s >= 0 ? '+' : '') + e.offset_s + ' s' + (e.simulated ? ' &middot; <b>SIMULATED</b>' : '') + '</span></div></div>';
    });
    (i.snapshot_ids || []).forEach(function (sid) {
      h += '<div class="evi"><img src="/api/snapshots/' + sid + '" alt="rider dashcam" data-snap="' + sid + '" data-cap="Rider phone camera"><div class="x"><b>Rider&rsquo;s dashcam photo</b><span class="muted">Opt-in, taken when the crash was detected.</span></div></div>';
    });
    return h ? '<div class="sec"><h4>' + IC.cam + ' Evidence</h4>' + h + '</div>' : '';
  }
  var TRIG = { phone_drop: 'Phone dropped', unusual: 'Unusual motion', crash: 'Crash detected by phone', manual: 'Rider asked for help', device_impact: 'Impact sensed on the bike (tracker)', device_fall: 'Bike down: hit, then lying on its side (tracker)' };
  var IGN = { ok: 'normal', cut_requested: 'cut requested (waiting for the bike to stop)', cut: 'CUT - engine off', restore_requested: 'restoring' };
  function safetyHtml(sf) {
    var h = '<div class="sec"><h4>' + IC.alert + ' Safety timer</h4><dl class="kv"><dt>Trigger</dt><dd>' + esc(TRIG[sf.trigger] || sf.trigger) + '</dd>' +
      '<dt>Rider had</dt><dd>' + esc(sf.countdown_s) + ' s to hold the cancel button for 3 s</dd>' +
      '<dt>Ignition</dt><dd>' + esc(IGN[sf.ignition] || sf.ignition || 'no tracker') + '</dd>';
    if (sf.bike) h += '<dt>Bike</dt><dd>' + sf.bike.lat.toFixed(5) + ', ' + sf.bike.lon.toFixed(5) + (sf.bike.age_s != null ? ' (' + sf.bike.age_s + ' s ago)' : '') + '</dd>';
    if (sf.phone) h += '<dt>Phone</dt><dd>' + sf.phone.lat.toFixed(5) + ', ' + sf.phone.lon.toFixed(5) + (sf.phone.age_s != null ? ' (' + sf.phone.age_s + ' s ago)' : '') + '</dd>';
    if (sf.phone_to_bike_m != null) h += '<dt>Phone-to-bike</dt><dd>' + sf.phone_to_bike_m + ' m' + (sf.phone_to_bike_m > 100 ? ' &mdash; they may be apart: check both places' : '') + '</dd>';
    h += '</dl>';
    if (sf.medical) h += '<h4 style="margin-top:10px">Medical (rider consented to share)</h4><dl class="kv"><dt>Blood group</dt><dd>' + esc(sf.medical.blood_group || '-') + '</dd><dt>Allergies</dt><dd>' + esc(sf.medical.allergies || '-') +
      '</dd><dt>Conditions</dt><dd>' + esc(sf.medical.conditions || '-') + '</dd><dt>Medication</dt><dd>' + esc(sf.medical.medications || '-') + '</dd></dl>';
    if ((sf.contacts || []).length) h += '<h4 style="margin-top:10px">Contacts called</h4><dl class="kv">' + sf.contacts.map(function (c) { return '<dt>' + esc(c.relation || 'Contact') + '</dt><dd>' + esc(c.name || '') + ' ' + esc(c.phone) + '</dd>'; }).join('') + '</dl>';
    if (sf.insurance) h += '<div class="small muted" style="margin-top:6px">Insurance: ' + esc(sf.insurance.provider || '-') + ' ' + esc(sf.insurance.policy_no || '') + '</div>';
    h += '<h4 style="margin-top:10px">Timeline</h4><div class="small">' + (sf.timeline || []).map(function (e) {
      return '<div><span class="muted">' + new Date(e.ts * 1000).toLocaleTimeString() + '</span> &nbsp;' + esc(e.detail || e.event) + '</div>'; }).join('') + '</div></div>';
    return h;
  }
  function zoneHtml(z) {
    var h = '<div class="sec"><h4>' + IC.alert + ' Overdue rider (welfare check)</h4><div class="banner warn">' + IC.alert + '<div>This is <b>not a confirmed crash</b>. The rider said they would be out of signal for about ' +
      esc(z.stretch_km) + ' km and nothing has been heard for ' + esc(z.silent_min) + ' min (allowed ' + esc(z.limit_min) + ' min). Search up to ~' + esc(z.stretch_km) + ' km along the road from the last position.</div></div><dl class="kv">';
    if (z.last_heard) h += '<dt>Last heard</dt><dd>' + z.last_heard.lat.toFixed(5) + ', ' + z.last_heard.lon.toFixed(5) + ' (' + Math.round(z.last_heard.age_s / 60) + ' min ago, via ' + esc(z.last_heard.source) + ')' +
      (z.last_heard.speed_kmh != null ? ' at ' + Math.round(z.last_heard.speed_kmh) + ' km/h' : '') + '</dd>';
    else h += '<dt>Last heard</dt><dd>no position was heard after the watch started</dd>';
    h += '</dl>';
    if (z.medical) h += '<h4 style="margin-top:10px">Medical (rider consented to share)</h4><dl class="kv"><dt>Blood group</dt><dd>' + esc(z.medical.blood_group || '-') + '</dd><dt>Allergies</dt><dd>' + esc(z.medical.allergies || '-') +
      '</dd><dt>Conditions</dt><dd>' + esc(z.medical.conditions || '-') + '</dd></dl>';
    if ((z.contacts || []).length) h += '<h4 style="margin-top:10px">Contacts told</h4><dl class="kv">' + z.contacts.map(function (c) { return '<dt>' + esc(c.relation || 'Contact') + '</dt><dd>' + esc(c.name || '') + ' ' + esc(c.phone) + '</dd>'; }).join('') + '</dl>';
    h += '<h4 style="margin-top:10px">Timeline</h4><div class="small">' + (z.timeline || []).map(function (e) {
      return '<div><span class="muted">' + new Date(e.ts * 1000).toLocaleTimeString() + '</span> &nbsp;' + esc(e.detail || e.event) + '</div>'; }).join('') + '</div></div>';
    return h;
  }
  function renderDetail(force) {
    var i = current(), el = $('detail');
    if (!i) { el.innerHTML = '<div class="empty">' + IC.siren + '<div>Select an incident from the queue.</div></div>'; return; }
    var sig = i.status + '|' + i.id + '|' + (i.camera_evidence || []).length + '|' + (i.snapshot_ids || []).length + '|' + (i.related_incidents || []).length + '|' + (i.safety ? i.safety.timeline.length + (i.safety.ignition || '') : '') + '|' + (i.zone ? i.zone.timeline.length + i.zone.status : '');
    if (!force && el.dataset.sig === sig) return;   // do not clobber the dispatcher's selection on each poll
    el.dataset.sig = sig;
    var isCam = i.source === 'camera';
    var h = '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px"><div><h3>' + esc(isCam ? (i.name || 'Camera event') : (i.source === 'bystander' ? 'Bystander report' : (i.name || 'Unknown rider'))) + '</h3>' +
      '<div class="small muted">Incident #' + i.id + ' &middot; ' + (i.simulated ? '<b style="color:var(--gold)">SIMULATED</b> &middot; ' : '') + esc((i.source || '')) + '</div></div>' +
      '<div style="text-align:right"><span class="pill ' + i.severity + '">' + i.severity + '</span> <span class="pill ' + i.status + '">' + LABEL[i.status] + '</span></div></div>';
    h += evidenceHtml(i);
    h += '<div class="sec"><h4>' + (isCam ? IC.cam : IC.phone) + ' Detection</h4><dl class="kv">' +
      (isCam ? '<dt>Source</dt><dd>Camera analytics (no rider alert)</dd>' :
        '<dt>Impact</dt><dd>' + (i.peak_g != null ? esc(i.peak_g) + ' g' : 'not measured') + '</dd><dt>Speed</dt><dd>' + (i.speed_kmh != null ? Math.round(i.speed_kmh) + ' km/h' : 'not measured') + '</dd>' +
        '<dt>Detector</dt><dd>' + (i.detector && i.detector.indexOf('ml-') === 0 ? 'Learned model ' + esc(i.detector.slice(3)) + (i.ml_prob != null ? ' (p=' + esc(i.ml_prob) + ')' : '') : esc(i.detector || 'rules')) + '</dd>') +
      '<dt>Confidence</dt><dd>' + esc(i.confidence) + '</dd>' + (i.note ? '<dt>Note</dt><dd>' + esc(i.note) + '</dd>' : '') + '</dl></div>';
    if (!isCam) h += '<div class="sec"><h4>Rider</h4><dl class="kv"><dt>Phone</dt><dd>' + esc(i.phone || '-') + '</dd><dt>Blood group</dt><dd>' + esc(i.blood_group || '-') +
      '</dd><dt>Contact</dt><dd>' + esc(i.contact || '-') + '</dd></dl></div>';
    if (i.safety) h += safetyHtml(i.safety);
    if (i.zone) h += zoneHtml(i.zone);
    if (i.lat != null) h += '<div class="small" style="margin-top:10px">Location: ' + i.lat.toFixed(5) + ', ' + i.lon.toFixed(5) + (i.accuracy_m ? ' (&plusmn;' + Math.round(i.accuracy_m) + ' m)' : '') +
      ' &middot; <a target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=' + i.lat + '&mlon=' + i.lon + '#map=16/' + i.lat + '/' + i.lon + '">open map</a></div>';
    else h += '<div class="banner warn">' + IC.alert + '<div><b>No GPS location received &mdash; call the rider on ' + esc(i.phone || 'their number') + '.</b></div></div>';

    if (i.status === 'new' && i.suggest_hospitals) {
      h += '<div class="sec"><h4>Ambulance</h4><table><tr><th></th><th>Unit</th><th>Base</th><th>Dist</th><th>ETA</th></tr>' +
        (i.suggest_ambulances.length ? i.suggest_ambulances.map(function (a) {
          return '<tr class="' + (a.id === pick.amb ? 'pick' : '') + '"><td><input type="radio" name="amb" value="' + a.id + '"' + (a.id === pick.amb ? ' checked' : '') + '></td><td><b>' + esc(a.callsign) + '</b></td><td>' + esc(a.base) + '</td><td>' + a.distance_km + ' km</td><td>~' + a.eta_min + ' min</td></tr>';
        }).join('') : '<tr><td colspan="5" style="color:var(--gold)">No ambulance available &mdash; escalate to neighbouring district.</td></tr>') + '</table></div>';
      h += '<div class="sec"><h4>Hospital (best first)</h4><table><tr><th></th><th>Name</th><th>Why</th><th>Dist</th><th>ETA</th></tr>' +
        i.suggest_hospitals.map(function (x) {
          return '<tr class="' + (x.id === pick.hosp ? 'pick' : '') + '"><td><input type="radio" name="hosp" value="' + x.id + '"' + (x.id === pick.hosp ? ' checked' : '') + '></td><td><b>' + esc(x.name) + '</b></td><td class="small muted">' + esc(x.why) + '</td><td>' + x.distance_km + ' km</td><td>~' + x.eta_min + ' min</td></tr>';
        }).join('') + '</table></div>';
      h += '<div class="dispatch-bar"><button class="btn primary" id="btnDispatch"' + (pick.amb ? '' : ' disabled') + '>' + (isCam ? 'Verified &mdash; dispatch ambulance' : 'Dispatch ambulance') + '</button>' +
        '<button class="btn small" id="btnFalse">Mark false alarm</button><span class="small muted" id="msg"></span></div>';
    } else if (i.status === 'new') {
      h += '<div class="dispatch-bar"><button class="btn small" id="btnFalse">Mark false alarm</button></div>';
    } else {
      h += '<div class="sec"><h4>Response</h4><dl class="kv"><dt>Ambulance</dt><dd>' + esc(i.ambulance ? i.ambulance.callsign : '-') + ' (ETA ~' + esc(i.eta_min) + ' min)</dd>' +
        '<dt>Hospital</dt><dd>' + esc(i.hospital ? i.hospital.name : '-') + '</dd><dt>Alert to dispatch</dt><dd>' + fmt(i.time_to_dispatch_s) + ' (min:sec)</dd></dl></div>';
      var next = { dispatched: ['on_scene', 'Ambulance on scene'], on_scene: ['transporting', 'Transporting to hospital'], transporting: ['closed', 'Arrived &mdash; close case'] }[i.status];
      h += '<div class="dispatch-bar">' + (next ? '<button class="btn primary" id="btnNext" data-s="' + next[0] + '">' + next[1] + '</button>' : '') +
        (i.status !== 'closed' && i.status !== 'false_alarm' ? '<button class="btn small" id="btnFalse">Mark false alarm</button>' : '') + '<span class="small muted" id="msg"></span></div>';
    }
    if (i.notifications && i.notifications.length) {
      h += '<div class="note" style="margin-top:12px">Emergency-contact SMS (' + (i.notifications[0].simulated ? '<b>simulated</b> - provider not connected' : 'sent') + '): ' + esc(i.notifications[0].to_number) + ' &mdash; &ldquo;' + esc(i.notifications[0].body) + '&rdquo;</div>';
    }
    if (i.checkins && i.checkins.length) {
      h += '<div class="sec"><h4>Contact check-in</h4><table>' + i.checkins.map(function (c) {
        return '<tr><td>' + esc(c.contact_name || c.contact_phone) + '</td><td>' + (c.label ? '<b>' + esc(c.label) + '</b>' : '<span class="muted">link sent, no answer yet</span>') + '</td></tr>';
      }).join('') + '</table></div>';
    }
    h += '<div class="small" style="margin-top:10px"><a href="/incident/' + i.id + '/report" target="_blank" rel="noopener" id="lnkReport">Open printable incident report</a></div>';
    el.innerHTML = h;
    Array.prototype.forEach.call(el.querySelectorAll('[data-goto]'), function (a) { a.onclick = function (e) { e.preventDefault(); select(+a.dataset.goto); }; });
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
    return Promise.all([api('/api/incidents'), api('/api/resources'), api('/api/cameras')]).then(function (res) {
      var data = res[0]; resources = res[1]; camData = res[2];
      var newOnes = data.incidents.filter(function (i) { return i.status === 'new'; }).map(function (i) { return i.id; });
      if (seen !== null && newOnes.some(function (id) { return seen.indexOf(id) < 0; })) { if (soundOn) beep(); }
      seen = (seen || []).concat(newOnes);
      incidents = data.incidents;
      if (selected === null && incidents.length) { select(incidents[0].id); }
      else if (selected !== null && !current()) { selected = null; $('detail').dataset.sig = ''; }
      renderKpis(data.metrics); renderList(); renderCams(); renderDetail(false); drawResources(); drawIncidents(); drawLines(); drawBlackspots(); live(true);
    }).catch(function (e) { if (e.message !== 'login') live(false); });
  }
  $('btnReset').onclick = function () {
    if (confirm('Clear ALL incidents and free all ambulances? (demo only)')) post('/api/demo/reset').then(function () { selected = null; seen = null; layers.lines && layers.lines.clearLayers(); $('detail').dataset.sig = ''; refresh(); });
  };
  $('btnCamDemo').onclick = function () {
    var i = current();
    post('/api/demo/camera-event', { near_incident_id: i ? i.id : null }).then(refresh).catch(function (e) { alert(e.message); });
  };
  initMap(); refresh(); setInterval(refresh, 3000);
})();
