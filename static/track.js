/* Read-only live status for an emergency contact. Polls the same public status endpoint the rider app uses. */
(function () {
  'use strict';
  var id = document.getElementById('trk').getAttribute('data-id');
  function $(x) { return document.getElementById(x); }
  var T = {
    new: ['Alert received', 'The control room has the alert and is assigning an ambulance.'],
    dispatched: ['Ambulance dispatched', 'An ambulance is heading to the location.'],
    on_scene: ['Ambulance on scene', 'The crew is with the patient.'],
    transporting: ['On the way to hospital', 'The patient is being taken to hospital.'],
    closed: ['Case closed', 'The control room has closed this case. Please contact the family member or hospital.'],
    false_alarm: ['Alert cancelled', 'The rider reported they are OK, or it was a false alarm.']
  };
  var timer;
  function tick() {
    fetch('/api/alerts/' + encodeURIComponent(id) + '/status').then(function (r) {
      if (r.status === 404) { $('trTitle').textContent = 'No alert found'; $('trSub').textContent = 'This link is not valid or the alert was cleared.'; clearInterval(timer); return null; }
      return r.json();
    }).then(function (s) {
      if (!s) return;
      var t = T[s.status] || [s.status, ''];
      $('trTitle').textContent = t[0]; $('trSub').textContent = t[1]; $('trStat').textContent = t[0];
      $('trAmb').textContent = s.ambulance || 'not yet assigned';
      $('trEta').textContent = s.eta_min != null ? '~' + s.eta_min + ' min' : '-';
      $('trHosp').textContent = s.hospital || 'not yet chosen';
      if (s.status === 'closed' || s.status === 'false_alarm') clearInterval(timer);
    }).catch(function () { $('trSub').textContent = 'No connection. Retrying…'; });
  }
  tick(); timer = setInterval(tick, 5000);
})();
