/* Bystander crash report. No account, no stored identity; one POST to /api/alerts with reporter=bystander. */
(function () {
  'use strict';
  function $(id) { return document.getElementById(id); }
  var fix = null, photo = null, sent = false;
  // Key strings only. Machine-written Tamil/Hindi: NOT reviewed by a native speaker yet, so have one check them before real use.
  var I18N = {
    en: { intro: 'No app or login needed. This sends the location of this phone to the ambulance control room. If someone is badly hurt, also call 112 / 108.',
          title: 'See a road crash?', call: 'Call 112 now', send: 'Send crash report', received: 'Report received',
          staysafe: 'Stay safe and keep clear of traffic. Do not move an injured person unless there is fire or immediate danger.',
          privacy: 'Your name and number are not collected. Bystander reports are treated as unverified until a second signal agrees. Misuse is rate-limited.',
          gpsWait: 'Getting your location…', gpsOk: 'Location found', gpsBad: 'Location blocked. Allow location for this page and reload, or call 112 and say where you are.' },
    ta: { intro: 'செயலி அல்லது உள்நுழைவு தேவையில்லை. இந்தத் தொலைபேசியின் இருப்பிடம் ஆம்புலன்ஸ் கட்டுப்பாட்டு அறைக்கு அனுப்பப்படும். யாராவது கடுமையாகக் காயமடைந்திருந்தால் 112 / 108 ஐயும் அழைக்கவும்.',
          title: 'சாலை விபத்தைப் பார்த்தீர்களா?', call: 'இப்போதே 112 அழைக்கவும்', send: 'விபத்துத் தகவலை அனுப்பு', received: 'தகவல் பெறப்பட்டது',
          staysafe: 'பாதுகாப்பாக இருங்கள்; வாகனப் போக்குவரத்திலிருந்து விலகி நிற்கவும். தீ அல்லது உடனடி ஆபத்து இல்லாவிட்டால் காயமடைந்தவரை நகர்த்த வேண்டாம்.',
          privacy: 'உங்கள் பெயர் மற்றும் எண் சேகரிக்கப்படுவதில்லை. பார்வையாளர் தகவல்கள் மற்றொரு சமிக்ஞை உறுதிசெய்யும் வரை சரிபார்க்கப்படாதவையாகக் கருதப்படும்.',
          gpsWait: 'உங்கள் இருப்பிடத்தைப் பெறுகிறது…', gpsOk: 'இருப்பிடம் கிடைத்தது', gpsBad: 'இருப்பிடம் தடுக்கப்பட்டுள்ளது. இந்தப் பக்கத்துக்கு அனுமதி அளித்து மீண்டும் ஏற்றவும், அல்லது 112 ஐ அழைத்து இடத்தைக் கூறவும்.' },
    hi: { intro: 'ऐप या लॉगिन की ज़रूरत नहीं। यह इस फ़ोन की लोकेशन एम्बुलेंस कंट्रोल रूम को भेजता है। अगर कोई गंभीर रूप से घायल है, तो 112 / 108 पर भी कॉल करें।',
          title: 'सड़क दुर्घटना देखी?', call: 'अभी 112 पर कॉल करें', send: 'दुर्घटना की सूचना भेजें', received: 'सूचना मिल गई',
          staysafe: 'सुरक्षित रहें और ट्रैफ़िक से दूर रहें। आग या तुरंत ख़तरा न हो तो घायल व्यक्ति को न हिलाएँ।',
          privacy: 'आपका नाम और नंबर नहीं लिया जाता। दूसरे संकेत से पुष्टि होने तक राहगीर की सूचना असत्यापित मानी जाती है।',
          gpsWait: 'आपकी लोकेशन ली जा रही है…', gpsOk: 'लोकेशन मिल गई', gpsBad: 'लोकेशन बंद है। इस पेज को अनुमति दें और फिर से खोलें, या 112 पर कॉल करके जगह बताएँ।' }
  };
  var lang = localStorage.getItem('gh_lang'); if (!I18N[lang]) lang = 'en';
  var gpsFailed = false;
  function t(k) { return I18N[lang][k]; }
  function applyLang() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-i]'), function (e) { e.textContent = t(e.getAttribute('data-i')); });
    Array.prototype.forEach.call(document.querySelectorAll('#langSeg button'), function (b) {
      var on = b.getAttribute('data-lang') === lang; b.classList.toggle('on', on); b.setAttribute('aria-checked', on ? 'true' : 'false'); });
    document.documentElement.lang = lang;
    if (fix) onFix({ coords: { latitude: fix.lat, longitude: fix.lon, accuracy: fix.acc } });
    else if (gpsFailed) onErr(); else $('gpsTxt').textContent = t('gpsWait');
  }
  Array.prototype.forEach.call(document.querySelectorAll('#langSeg button'), function (b) {
    b.onclick = function () { lang = b.getAttribute('data-lang'); localStorage.setItem('gh_lang', lang); applyLang(); };
  });
  function uuid() { return (crypto.randomUUID ? crypto.randomUUID() : 'b-' + Date.now() + '-' + Math.random().toString(16).slice(2)); }

  function onFix(p) {
    fix = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy };
    $('gpsTxt').innerHTML = t('gpsOk') + ' <b>(±' + Math.round(fix.acc) + ' m)</b>';
    $('send').disabled = false;
  }
  function onErr() {
    gpsFailed = true; $('gpsTxt').innerHTML = '<b>' + t('gpsBad') + '</b>';
  }
  if (navigator.geolocation) navigator.geolocation.watchPosition(onFix, onErr, { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 });
  else onErr();
  applyLang();

  // photo: downscale to a small JPEG (server accepts <=150 KB)
  $('photoOn').onchange = function () { if (this.checked) $('photo').click(); else { photo = null; $('photoMsg').textContent = ''; } };
  $('photo').onchange = function () {
    var f = this.files && this.files[0]; if (!f) { $('photoOn').checked = false; return; }
    var img = new Image(), url = URL.createObjectURL(f);
    img.onload = function () {
      var s = Math.min(1, 640 / Math.max(img.width, img.height)), c = document.createElement('canvas');
      c.width = Math.round(img.width * s); c.height = Math.round(img.height * s);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      var q = 0.6, d = c.toDataURL('image/jpeg', q);
      while (d.length > 150000 && q > 0.2) { q -= 0.1; d = c.toDataURL('image/jpeg', q); }
      URL.revokeObjectURL(url);
      if (d.length > 150000) { photo = null; $('photoOn').checked = false; $('photoMsg').textContent = 'Photo too large, sending without it.'; return; }
      photo = d; $('photoMsg').textContent = 'Photo attached (' + Math.round(d.length / 1024) + ' KB).';
    };
    img.src = url;
  };

  var STAT = { new: 'Waiting for the control room to pick this up…', dispatched: 'An ambulance has been dispatched.', on_scene: 'The ambulance is on scene.',
               transporting: 'The patient is on the way to hospital.', closed: 'Case closed. Thank you.', false_alarm: 'The control room closed this report.' };
  function poll(id) {
    function tick() {
      fetch('/api/alerts/' + encodeURIComponent(id) + '/status').then(function (r) { return r.json(); }).then(function (s) {
        if (!s.status) return;
        var t = STAT[s.status] || s.status;
        if (s.ambulance && s.eta_min != null) t += ' ' + s.ambulance + ', ETA ~' + s.eta_min + ' min.';
        $('doneStat').textContent = t;
        if (s.status === 'closed' || s.status === 'false_alarm') clearInterval(timer);
      }).catch(function () {});
    }
    var timer = setInterval(tick, 5000); tick();
  }

  $('send').onclick = function () {
    if (sent || !fix) return;
    sent = true; this.disabled = true; this.textContent = 'Sending…';
    var id = uuid();
    var body = { client_id: id, reporter: 'bystander', lat: fix.lat, lon: fix.lon, accuracy_m: fix.acc,
                 severity: $('people').value, confidence: 'reported', note: $('note').value.slice(0, 200) };
    if (photo) body.snapshot = photo;
    fetch('/api/alerts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function () { $('formCard').style.display = 'none'; $('done').style.display = ''; poll(id); })
      .catch(function () {
        sent = false; var b = $('send'); b.disabled = false; b.textContent = t('send');
        $('photoMsg').innerHTML = '<b style="color:var(--red)">Could not send.</b> Check the signal and try again, or call 112.';
      });
  };
})();
