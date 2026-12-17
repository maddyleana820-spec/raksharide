/* RakshaRide dead-zone watch (logged-in riders).
 *
 * "I am about to ride a stretch with no signal." The SERVER keeps the clock: if nothing (this phone, the tracker, a fleet app) is
 * heard from the rider for longer than the stretch should take, the contact is nudged and then the control room is told the last
 * known position. This page only starts/ends the watch and shows its state. It is a missing-rider timer, NOT a crash detector.
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var app = $('app');
  if (!app || !app.dataset.account || !$('zoneCard')) return;
  var cur = null, fetchedAt = 0, timer = null;

  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, j: j }; }); });
  }
  function mmss(s) { s = Math.max(0, Math.round(s)); var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60); return h ? h + ' h ' + m + ' min' : m + ' min ' + (s % 60) + ' s'; }
  function limitFor(km, spd, buf) { return Math.round(km / spd * 3600 + buf * 60); }

  function calc() {
    var km = parseFloat($('zKm').value), spd = parseFloat($('zSpd').value);
    $('zCalc').textContent = (km >= 1 && km <= 300 && spd >= 10 && spd <= 80)
      ? 'Alert if nothing is heard for ' + mmss(limitFor(km, spd, 20)) + ' (stretch at your speed + 20 min buffer).' : '';
  }

  function paint() {
    var w = cur, on = w && w.status !== 'ended';
    $('zoneIdle').style.display = on ? 'none' : '';
    $('zoneOn').style.display = on ? '' : 'none';
    if (!w) { $('zNote').textContent = ''; return; }
    var el = (Date.now() - fetchedAt) / 1000, box = $('zState');
    box.className = 'engstate';
    if (w.status === 'active') {
      box.classList.add('ok');
      box.textContent = 'WATCHING · alert in ' + mmss(w.remaining_s - el) + ' if silent';
      $('zNote').textContent = 'Stretch ' + w.stretch_km + ' km. Any sign of life from this phone or your tracker restarts the clock.' + (w.simulated ? ' (DEMO clock)' : '');
    } else if (w.status === 'overdue') {
      box.classList.add('wait');
      box.textContent = 'OVERDUE · control room alerted in ' + mmss((w.grace_left_s || 0) - el);
      $('zNote').textContent = 'Nothing heard for ' + mmss(w.silent_s + el) + '. Your first contact has been messaged. Opening this page proves you are OK.';
    } else if (w.status === 'escalated') {
      box.classList.add('cut');
      box.textContent = 'CONTROL ROOM ALERTED';
      $('zNote').textContent = 'A welfare check was opened with your last known position. If you can see this, tap the button: it tells them you are OK.';
    } else { box.textContent = 'Watch ended'; $('zNote').textContent = ''; }
  }

  function load() {
    return fetch('/api/zone', { credentials: 'same-origin' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (!j) return;
      cur = j.watch; fetchedAt = Date.now();
      if (cur && cur.status === 'ended' && cur.end_reason === 'regained_after_alert') $('zErr').textContent = 'The control room was told you are back online. Call your contact to say you are OK.';
      paint();
    }).catch(function () { $('zNote').textContent = 'Offline: the watch keeps running on the server.'; });
  }

  function start(demo) {
    var km = parseFloat($('zKm').value), spd = parseFloat($('zSpd').value), body = { stretch_km: km, speed_kmh: spd, buffer_min: 20 };
    if (demo) { body.simulated = true; body.demo_limit_s = 20; body.demo_grace_s = 10; }
    $('zErr').textContent = '';
    post('/api/zone/start', body).then(function (r) {
      if (!r.ok) { $('zErr').textContent = (r.j && r.j.error) || 'Could not start the watch'; return; }
      cur = r.j; fetchedAt = Date.now(); paint();
    });
  }
  $('zKm').addEventListener('input', calc); $('zSpd').addEventListener('input', calc); calc();
  $('zStart').addEventListener('click', function () { start(false); });
  $('zDemo').addEventListener('click', function () { start(true); });
  $('zEnd').addEventListener('click', function () {
    post('/api/zone/end', {}).then(function () { cur = null; $('zErr').textContent = ''; paint(); load(); });
  });
  load(); paint();
  timer = setInterval(paint, 1000);
  setInterval(function () { if (!document.hidden) load(); }, 10000);
})();
