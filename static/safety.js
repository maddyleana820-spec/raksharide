/* RakshaRide safety timer (logged-in riders).
 *
 * The 90 s clock lives on the SERVER. This page only shows it, so a broken screen, a closed tab or a dead phone changes nothing:
 * the deadline passes and the server raises the alert. Cancelling needs a 3 s HOLD, here or on the handlebar button.
 */
(function (root) {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var app = $('app');
  if (!app || !app.dataset.account) { root.GHSafety = null; return; }
  var HOLD_MS = parseInt(app.dataset.hold || '3000', 10);
  var C = 628.3;
  var sess = null, skew = 0, tick = null, poll = null, audio = null, lastBeepSec = null, spoke = false;
  var holdStart = null, holdRaf = null, cancelling = false, lastPos = 0, vehTimer = null;
  var virt = { on: false, kmh: 0, timer: null };

  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', body: JSON.stringify(body || {}) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, status: r.status, j: j }; }); });
  }
  function beep(f, ms) {
    try {
      if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)();
      var o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = f; g.gain.value = 0.2; o.connect(g); g.connect(audio.destination); o.start(); o.stop(audio.currentTime + ms / 1000);
    } catch (e) { /* no audio */ }
  }
  function speak(t) { try { if (window.speechSynthesis) { var u = new SpeechSynthesisUtterance(t); u.rate = 0.95; if (root.GHI18n) u.lang = root.GHI18n.speechLang(); speechSynthesis.cancel(); speechSynthesis.speak(u); } } catch (e) { /* optional */ } }
  function secondsLeft() { return Math.max(0, sess.deadline_at - (Date.now() / 1000 + skew)); }

  function T(x) { return root.GHI18n ? root.GHI18n.t(x) : x; }
  var TITLES = { phone_drop: 'PHONE DROPPED', unusual: 'UNUSUAL MOTION', crash: 'CRASH DETECTED', manual: 'HELP REQUESTED', device_impact: 'IMPACT ON BIKE', device_fall: 'BIKE IS DOWN' };

  function show(s) {
    sess = s; skew = s.server_now - Date.now() / 1000; spoke = false; lastBeepSec = null; cancelling = false;
    $('sfTitle').textContent = T(TITLES[s.trigger] || 'SAFETY TIMER');
    $('sfSim').style.display = s.simulated ? 'block' : 'none';
    $('sfMsg').textContent = T('Emergency alert goes to the ambulance line and your contacts when this reaches zero.');
    $('sfHold').style.display = 'block'; $('sfDone').style.display = 'none'; $('sfHoldTxt').textContent = T('Hold 3 seconds to cancel'); $('sfFill').style.width = '0';
    $('safetyOv').classList.add('show');
    if (navigator.vibrate) navigator.vibrate([400, 200, 400, 200, 400]);
    clearInterval(tick); tick = setInterval(render, 200); render();
    clearInterval(poll); poll = setInterval(refresh, 2000);
  }
  function render() {
    if (!sess) return;
    var left = secondsLeft(), whole = Math.ceil(left);
    $('sfCount').textContent = whole;
    $('sfFg').style.strokeDashoffset = C * (1 - left / Math.max(1, sess.total_s));
    if (whole !== lastBeepSec && left > 0) {
      lastBeepSec = whole; beep(whole <= 10 ? 1200 : 880, 120);
      if (navigator.vibrate && whole <= 10) navigator.vibrate(120);
      if (!spoke) { spoke = true; speak(T('Hold the button for three seconds to cancel the alert.')); }
    }
  }
  function close(msg) {
    clearInterval(tick); clearInterval(poll); tick = poll = null; sess = null; stopHold();
    $('safetyOv').classList.remove('show');
    if (msg) { var n = $('sfNote'); n.textContent = msg; n.style.display = 'block'; setTimeout(function () { n.style.display = 'none'; }, 12000); }
    vehicle();
  }
  function done(title, msg) {
    clearInterval(tick); tick = null; stopHold();
    $('sfTitle').textContent = title; $('sfMsg').textContent = msg; $('sfHold').style.display = 'none'; $('sfDone').style.display = 'block';
    $('sfCount').textContent = '!'; $('sfFg').style.strokeDashoffset = 0;
  }

  // ---------------------------------------------------------- server state
  function refresh() {
    return fetch('/api/safety/active', { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
      var s = j.session;
      if (!s) { if (sess) close(T('Timer ended.')); return; }
      if (!sess) { if (s.status === 'counting') show(s); return; }
      if (s.id !== sess.id) return;
      sess.deadline_at = s.deadline_at;
      if (s.status === 'cancelled') close(s.cancelled_by === 'tracker' ? T('Cancelled from the handlebar button. No alert was sent.') : T('Cancelled. No alert was sent.'));
      else if (s.status === 'resolved' || s.status === 'auto_resolved') close(T('You are riding normally again - timer stopped automatically.'));
      else if (s.status === 'escalated') {
        done(T('ALERT SENT'), T('The control room, the ambulance line and your contacts have been alerted (simulated in this demo). Hold the button if you are fine.'));
        $('sfHold').style.display = 'block'; $('sfHold').dataset.after = '1';
      }
    }).catch(function () { /* offline: the server keeps counting */ });
  }
  function trigger(kind, info) {
    info = info || {};
    if (sess) return Promise.resolve(sess);
    var body = { trigger: kind, lat: info.lat, lon: info.lon, accuracy_m: info.acc, peak_g: info.peak_g, speed_kmh: info.speed_kmh, simulated: !!info.simulated };
    if (info.simulated && info.countdown_s) body.countdown_s = info.countdown_s;
    return post('/api/safety/trigger', body).then(function (r) { if (r.ok) { show(r.j); return r.j; } return null; }).catch(function () { return null; });
  }

  // ---------------------------------------------------------- hold-to-cancel
  function stopHold() { holdStart = null; if (holdRaf) cancelAnimationFrame(holdRaf); holdRaf = null; var f = $('sfFill'); if (f) f.style.width = '0'; }
  function holdLoop() {
    if (holdStart === null) return;
    var held = performance.now() - holdStart, pct = Math.min(1, held / HOLD_MS);
    $('sfFill').style.width = (pct * 100) + '%';
    $('sfHoldTxt').textContent = pct < 1 ? T('Keep holding...') + ' ' + Math.ceil((HOLD_MS - held) / 1000) : T('Cancelling...');
    if (held >= HOLD_MS && !cancelling && sess) {
      cancelling = true; var id = sess.id;
      post('/api/safety/' + id + '/cancel', { held_ms: Math.round(held) }).then(function (r) {
        if (r.ok) close(r.j.status === 'escalated' ? T('The control room was told you are OK.') : T('Cancelled. No alert was sent.'));
        else { cancelling = false; $('sfMsg').textContent = r.j.error || 'Could not cancel - keep holding or use the handlebar button.'; stopHold(); }
      }).catch(function () { cancelling = false; stopHold(); $('sfMsg').textContent = 'No network: the handlebar button still works.'; });
      return;
    }
    holdRaf = requestAnimationFrame(holdLoop);
  }
  function startHold(e) { if (e && e.preventDefault) e.preventDefault(); if (holdStart !== null || !sess) return; holdStart = performance.now(); holdLoop(); }
  function endHold() { if (holdStart === null || cancelling) return; stopHold(); $('sfHoldTxt').textContent = T('Hold 3 seconds to cancel'); }
  (function wire() {
    var b = $('sfHold');
    b.addEventListener('pointerdown', startHold);
    ['pointerup', 'pointercancel', 'pointerleave'].forEach(function (ev) { b.addEventListener(ev, endHold); });
    b.addEventListener('contextmenu', function (e) { e.preventDefault(); });
    b.addEventListener('keydown', function (e) { if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) startHold(e); });
    b.addEventListener('keyup', function (e) { if (e.key === ' ' || e.key === 'Enter') endHold(); });
    $('sfClose').addEventListener('click', function () { close(); });
  })();

  // ---------------------------------------------------------- phone position (so the tracker's OLED can point you to a dropped phone)
  function reportPosition(fix) {
    if (!fix || fix.lat == null) return;
    var now = Date.now(); if (now - lastPos < 8000) return; lastPos = now;
    post('/api/phone/position', { lat: fix.lat, lon: fix.lon, acc: fix.acc }).catch(function () { /* best effort */ });
  }

  // ---------------------------------------------------------- vehicle card
  function vehicle() {
    return fetch('/api/me/vehicle/status', { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
      var v = j.vehicle, el = $('vehBody'); if (!el) return;
      if (!v) { el.textContent = 'No vehicle on file.'; return; }
      virtPaint(v);
      var ign = { ok: 'Normal', cut_requested: 'CUT REQUESTED - waiting for the bike to stop', cut: 'CUT (engine off)', restore_requested: 'Restoring...' }[v.ignition] || v.ignition;
      var rows = [['Vehicle', esc(v.reg_no)],
        ['Tracker', v.virtual ? 'virtual bike (demo)' : v.tracker_id ? (v.tracker_online ? 'online' : 'offline') : 'not registered'],
        ['Engine cut-off', v.cut_enabled ? 'enabled' : 'off'], ['Ignition', esc(ign)]];
      if (v.bike) rows.push(['Bike position', v.bike.lat.toFixed(4) + ', ' + v.bike.lon.toFixed(4) + (v.bike.age_s != null ? ' (' + v.bike.age_s + ' s ago)' : '')]);
      if (v.phone_to_bike_m != null) rows.push(['Phone to bike', v.phone_to_bike_m + ' m']);
      el.innerHTML = '<dl class="vstat">' + rows.map(function (r) { return '<dt>' + r[0] + '</dt><dd>' + r[1] + '</dd>'; }).join('') + '</dl>' +
        (v.ignition !== 'ok' ? '<button class="btn gold block" id="btnRestore" style="margin-top:10px">Restore ignition</button>' : '');
      var rb = $('btnRestore');
      if (rb) rb.onclick = function () { rb.disabled = true; post('/api/me/vehicle/ignition/restore').then(function () { setTimeout(vehicle, 1200); }); };
    }).catch(function () { /* offline */ });
  }
  // ---------------------------------------------------------- virtual bike (demo stand-in for the tracker)
  function virtTick() {
    if (!virt.on || document.hidden) return;                    // no readings while hidden: stale readings never count as "stopped"
    post('/api/me/vehicle/virtual/tick', { kmh: virt.kmh }).then(function (r) { if (r.ok) engine(r.j.ignition); }).catch(function () { /* offline */ });
  }
  function engine(ign) {
    var e = $('engState'); if (!e) return;
    var t = { ok: 'ENGINE RUNNING', cut_requested: 'CUT REQUESTED - waiting for the bike to stop', cut: 'ENGINE CUT OFF', restore_requested: 'RESTORING ENGINE...' }[ign] || 'ENGINE';
    e.textContent = t; e.className = 'engstate ' + (ign === 'cut' ? 'cut' : ign === 'ok' ? 'ok' : 'wait');
  }
  function virtPaint(v) {
    var box = $('virtBox'); if (!box) return;
    box.style.display = '';
    var canVirt = !v.tracker_id || v.virtual;
    $('virtOff').style.display = (!v.virtual && canVirt) ? '' : 'none';
    $('virtOn').style.display = v.virtual ? '' : 'none';
    $('engState').style.display = (v.tracker_id) ? '' : 'none';
    engine(v.ignition);
    if (v.virtual && !virt.on) { virt.on = true; clearInterval(virt.timer); virt.timer = setInterval(virtTick, 1000); virtTick(); }
    if (!v.virtual && virt.on) { virt.on = false; clearInterval(virt.timer); }
    if (v.tracker_id && !v.virtual) box.style.display = '';
    if (!canVirt) $('virtOff').style.display = 'none';
  }
  (function virtWire() {
    var on = $('btnVirtOn'); if (!on) return;
    on.onclick = function () { on.disabled = true; post('/api/me/vehicle/virtual', {}).then(function () { return vehicle(); }).then(function () { on.disabled = false; }); };
    Array.prototype.forEach.call(document.querySelectorAll('#virtSeg button'), function (b) {
      b.onclick = function () {
        virt.kmh = parseFloat(b.dataset.kmh);
        Array.prototype.forEach.call(document.querySelectorAll('#virtSeg button'), function (x) { x.classList.toggle('on', x === b); });
        virtTick();
      };
    });
  })();
  vehicle(); vehTimer = setInterval(function () { if (!document.hidden) vehicle(); }, 6000);
  refresh();                                           // resume a timer that is already running (page reloaded, second device)

  root.GHSafety = { trigger: trigger, refresh: refresh, reportPosition: reportPosition, vehicle: vehicle, active: function () { return !!sess; } };
})(window);
