/* Rider onboarding: six short steps, each saved on its own. Only insurance can be skipped. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var ORDER = ['basic', 'licence', 'vehicle', 'personal', 'medical', 'insurance'];
  var licType = 'DL';
  var me = null, insChoice = null, planChoice = null;

  function api(method, url, body) {
    return fetch(url, { method: method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
      .then(function (r) {
        if (r.status === 401) { location.href = '/account/login?next=/onboarding'; throw new Error('login'); }
        return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || ('Error ' + r.status)); return j; });
      });
  }
  function say(step, msg) { var e = $('e-' + step); if (e) e.textContent = msg || ''; }
  function v(id) { return ($(id).value || '').trim(); }

  function isDone(step) {
    if (!me) return false;
    return { basic: !!me.done_basic, licence: !!me.lic_confirmed_at, vehicle: !!me.vehicle, personal: !!me.done_personal, medical: me.medical_state === 'saved' && !!me.medical_consent_at, insurance: !!me.ins_status }[step];
  }
  function status(step) {
    if (step === 'insurance' && me.ins_status === 'skipped') return 'skipped';
    return isDone(step) ? 'done' : '';
  }

  function paint() {
    var next = me.next_step;
    $('steps').innerHTML = ORDER.map(function (s, i) {
      var st = status(s);
      return '<span class="stp ' + (st || (s === next ? 'now' : '')) + '">' + (i + 1) + '</span>';
    }).join('<i></i>');
    ORDER.forEach(function (s) {
      var el = $('st-' + s), st = status(s);
      el.textContent = st === 'done' ? 'done' : st === 'skipped' ? 'skipped' : '';
      el.className = 'st ' + st;
      $('s-' + s).open = (s === next);
    });
    $('doneCard').style.display = me.onboarding_complete ? '' : 'none';
    $('obTitle').textContent = me.onboarding_complete ? 'You are all set' : 'Set up your profile';
    fill();
    trackerPaint();
  }

  function fill() {
    var r = me, vv = me.vehicle || {};
    $('l-valid').value = r.lic_valid_until || ''; $('l-confirm').checked = !!r.lic_confirmed_at; if (r.lic_type) pickLic(r.lic_type);
    $('l-number').value = ''; $('licNow').textContent = r.lic_number_masked ? 'Saved: ' + r.lic_number_masked + ' (type it again only to change it)' : '';
    $('b-name').value = r.name || ''; $('b-phone').value = r.phone || ''; $('b-dob').value = r.dob || ''; $('b-gender').value = r.gender || ''; $('b-city').value = r.city || '';
    $('v-reg').value = vv.reg_no || ''; $('v-kind').value = vv.kind || 'motorcycle'; $('v-colour').value = vv.colour || ''; $('v-model').value = vv.make_model || ''; $('v-fleet').value = vv.fleet_ref || '';
    $('p-address').value = r.address || '';
    ['c1', 'c2'].forEach(function (c) { $(c + '-name').value = r[c + '_name'] || ''; $(c + '-phone').value = r[c + '_phone'] || ''; $(c + '-rel').value = r[c + '_rel'] || ''; });
    $('m-blood').value = r.blood_group || ''; $('m-donor').value = r.organ_donor || ''; $('m-allergies').value = r.allergies || '';
    $('m-conditions').value = r.conditions || ''; $('m-meds').value = r.medications || ''; $('m-consent').checked = !!r.medical_consent_at;
    $('i-provider').value = r.ins_provider || ''; $('i-policy').value = r.ins_policy_no || ''; $('i-expiry').value = r.ins_expiry || '';
    if (r.ins_status && !insChoice) pickIns(r.ins_status, r.ins_plan);
  }

  var SAVE = {
    basic: function () { return api('PUT', '/api/me/basic', { name: v('b-name'), phone: v('b-phone'), dob: v('b-dob'), gender: v('b-gender'), city: v('b-city') }); },
    licence: function () { return api('PUT', '/api/me/licence', { type: licType, number: v('l-number'), valid_until: v('l-valid'), confirm_18: $('l-confirm').checked }); },
    vehicle: function () { return api('PUT', '/api/me/vehicle', { reg_no: v('v-reg'), kind: v('v-kind'), colour: v('v-colour'), make_model: v('v-model'), fleet_ref: v('v-fleet') }); },
    personal: function () { return api('PUT', '/api/me/personal', { address: v('p-address'), c1_name: v('c1-name'), c1_phone: v('c1-phone'), c1_rel: v('c1-rel'), c2_name: v('c2-name'), c2_phone: v('c2-phone'), c2_rel: v('c2-rel') }); },
    medical: function () { return api('PUT', '/api/me/medical', { blood_group: v('m-blood'), organ_donor: v('m-donor'), allergies: v('m-allergies'), conditions: v('m-conditions'), medications: v('m-meds'), consent: $('m-consent').checked }); },
    insurance: function () {
      if (!insChoice) return Promise.reject(new Error('Choose: I have it, See plans, or Skip.'));
      return api('PUT', '/api/me/insurance', { status: insChoice, provider: v('i-provider'), policy_no: v('i-policy'), expiry: v('i-expiry'), plan: planChoice });
    }
  };
  Array.prototype.forEach.call(document.querySelectorAll('[data-save]'), function (b) {
    b.onclick = function () {
      var s = b.dataset.save; say(s, ''); b.disabled = true;
      SAVE[s]().then(function (j) { me = j; paint(); window.scrollTo({ top: 0, behavior: 'smooth' }); })
        .catch(function (e) { say(s, e.message); }).then(function () { b.disabled = false; });
    };
  });
  function pickLic(t) {
    licType = t;
    Array.prototype.forEach.call(document.querySelectorAll('#licSeg button'), function (b) { b.classList.toggle('on', b.dataset.lic === t); });
    $('l-number').placeholder = t === 'DL' ? 'TN37 20190001234' : 'learner licence number';
  }
  Array.prototype.forEach.call(document.querySelectorAll('#licSeg button'), function (b) { b.onclick = function () { pickLic(b.dataset.lic); }; });

  // ---- insurance: have / see plans / skip
  function pickIns(choice, plan) {
    insChoice = choice; planChoice = plan || planChoice;
    Array.prototype.forEach.call(document.querySelectorAll('#insSeg button'), function (b) { b.classList.toggle('on', b.dataset.ins === choice); });
    $('insHave').style.display = choice === 'have' ? '' : 'none';
    $('insPlans').style.display = choice === 'interested' ? '' : 'none';
    $('s-insurance').querySelector('[data-save]').textContent = choice === 'skipped' ? 'Skip insurance' : choice === 'interested' ? 'Request this plan (demo)' : 'Save';
    if (choice === 'interested') loadPlans();
  }
  Array.prototype.forEach.call(document.querySelectorAll('#insSeg button'), function (b) { b.onclick = function () { pickIns(b.dataset.ins); }; });
  function loadPlans() {
    fetch('/api/insurance/plans').then(function (r) { return r.json(); }).then(function (j) {
      $('planList').innerHTML = '';
      j.plans.forEach(function (p) {
        var d = document.createElement('label'); d.className = 'plan';
        var i = document.createElement('input'); i.type = 'radio'; i.name = 'plan'; i.value = p.id; i.checked = (planChoice === p.id);
        i.onchange = function () { planChoice = p.id; };
        var t = document.createElement('span'); t.innerHTML = '<b></b><small></small>';
        t.firstChild.textContent = p.name; t.lastChild.textContent = p.cover + ' (' + p.note + ')';
        d.appendChild(i); d.appendChild(t); $('planList').appendChild(d);
      });
    });
  }

  // ---- tracker + engine cut-off + data
  function trackerPaint() {
    var vv = me.vehicle;
    $('s-tracker').style.display = vv ? '' : 'none';
    if (!vv) return;
    $('trkInfo').textContent = vv.tracker_registered ? (vv.virtual ? 'Virtual bike (demo): ' : 'Tracker ID: ') + vv.tracker_id : 'No tracker registered yet.';
    $('cutToggle').checked = !!vv.cut_enabled; $('cutToggle').disabled = !vv.tracker_registered;
    $('btnTracker').textContent = vv.tracker_registered ? 'Reset tracker key' : 'Register tracker';
  }
  $('btnTracker').onclick = function () {
    if (me.vehicle && me.vehicle.tracker_registered && !confirm('This replaces the tracker key. The tracker will stop working until you put the new key in it. Continue?')) return;
    api('POST', '/api/me/vehicle/tracker', {}).then(function (j) {
      $('trkKey').innerHTML = ''; var c = document.createElement('code'); c.textContent = 'tracker_id = ' + j.tracker_id + '   tracker_key = ' + j.tracker_key;
      $('trkKey').appendChild(c); $('trkKey').appendChild(document.createElement('br')); $('trkKey').appendChild(document.createTextNode(j.note));
      return api('GET', '/api/me').then(function (m) { me = m; trackerPaint(); });
    }).catch(function (e) { say('tracker', e.message); });
  };
  $('btnVirtual').onclick = function () {
    api('POST', '/api/me/vehicle/virtual', {}).then(function (j) {
      $('trkKey').textContent = j.note; return api('GET', '/api/me').then(function (m) { me = m; trackerPaint(); });
    }).catch(function (e) { say('tracker', e.message); });
  };
  $('cutToggle').onchange = function () {
    api('PUT', '/api/me/vehicle/settings', { cut_enabled: $('cutToggle').checked }).then(function (m) { me = m; trackerPaint(); say('tracker', ''); })
      .catch(function (e) { say('tracker', e.message); $('cutToggle').checked = false; });
  };
  $('btnDelete').onclick = function () {
    if (!confirm('Delete your account, vehicle and tracker data? This cannot be undone.')) return;
    api('POST', '/api/me/delete', { password: $('del-pw').value }).then(function () { location.href = '/'; }).catch(function (e) { say('data', e.message); });
  };

  api('GET', '/api/me').then(function (m) { me = m; paint(); });
})();
