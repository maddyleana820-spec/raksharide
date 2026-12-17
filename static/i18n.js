/* RakshaRide language toggle: English / Tamil for the rider's safety screen.
 * Exact-string lookup, English is the fallback, so a missing translation never blanks the screen.
 * The choice is kept in localStorage. Tamil text should be proof-read by a native speaker before real use. */
(function (root) {
  'use strict';
  var TA = {
    'PHONE DROPPED': 'போன் கீழே விழுந்தது',
    'UNUSUAL MOTION': 'வழக்கத்திற்கு மாறான அசைவு',
    'CRASH DETECTED': 'விபத்து கண்டறியப்பட்டது',
    'HELP REQUESTED': 'உதவி கோரப்பட்டது',
    'IMPACT ON BIKE': 'பைக்கில் மோதல்',
    'BIKE IS DOWN': 'பைக் கீழே விழுந்துள்ளது',
    'SAFETY TIMER': 'பாதுகாப்பு டைமர்',
    'ALERT SENT': 'எச்சரிக்கை அனுப்பப்பட்டது',
    'Emergency alert goes to the ambulance line and your contacts when this reaches zero.': 'இது பூஜ்யமானால் ஆம்புலன்ஸ் எண்ணுக்கும் உங்கள் தொடர்புகளுக்கும் அவசர எச்சரிக்கை செல்லும்.',
    'The control room, the ambulance line and your contacts have been alerted (simulated in this demo). Hold the button if you are fine.': 'கட்டுப்பாட்டு அறை, ஆம்புலன்ஸ் எண் மற்றும் உங்கள் தொடர்புகளுக்கு எச்சரிக்கை அனுப்பப்பட்டது (இந்த டெமோவில் உருவகம்). நீங்கள் நலமாக இருந்தால் பொத்தானை அழுத்திப் பிடிக்கவும்.',
    'Hold 3 seconds to cancel': 'ரத்து செய்ய 3 வினாடி அழுத்திப் பிடிக்கவும்',
    'Keep holding...': 'தொடர்ந்து பிடிக்கவும்...',
    'Cancelling...': 'ரத்து செய்யப்படுகிறது...',
    'Cancelled. No alert was sent.': 'ரத்து செய்யப்பட்டது. எச்சரிக்கை அனுப்பப்படவில்லை.',
    'Cancelled from the handlebar button. No alert was sent.': 'ஹேண்டில்பார் பொத்தானிலிருந்து ரத்து செய்யப்பட்டது. எச்சரிக்கை அனுப்பப்படவில்லை.',
    'The control room was told you are OK.': 'நீங்கள் நலமாக இருப்பதாக கட்டுப்பாட்டு அறைக்குத் தெரிவிக்கப்பட்டது.',
    'You are riding normally again - timer stopped automatically.': 'நீங்கள் மீண்டும் சாதாரணமாக ஓட்டுகிறீர்கள் - டைமர் தானாக நிறுத்தப்பட்டது.',
    'Timer ended.': 'டைமர் முடிந்தது.',
    'Hold the button for three seconds to cancel the alert.': 'எச்சரிக்கையை ரத்து செய்ய பொத்தானை மூன்று வினாடி அழுத்திப் பிடிக்கவும்.',
    'Close': 'மூடு'
  };
  var KEY = 'rr_lang';
  function lang() { try { return localStorage.getItem(KEY) === 'ta' ? 'ta' : 'en'; } catch (e) { return 'en'; } }
  function t(s) { return lang() === 'ta' && TA[s] ? TA[s] : s; }
  function set(l) { try { localStorage.setItem(KEY, l === 'ta' ? 'ta' : 'en'); } catch (e) { /* private mode */ } paint(); }
  function paint() {
    var b = document.getElementById('langBtn'); if (b) b.textContent = lang() === 'ta' ? 'English' : 'தமிழ்';
    var h = document.getElementById('sfHoldTxt'); if (h && !h.dataset.busy) h.textContent = t('Hold 3 seconds to cancel');
    var c = document.getElementById('sfClose'); if (c) c.textContent = t('Close');
    document.documentElement.setAttribute('data-lang', lang());
  }
  root.GHI18n = { t: t, lang: lang, set: set, paint: paint, table: TA, speechLang: function () { return lang() === 'ta' ? 'ta-IN' : 'en-IN'; } };
  document.addEventListener('DOMContentLoaded', function () {
    var b = document.getElementById('langBtn');
    if (b) b.onclick = function () { set(lang() === 'ta' ? 'en' : 'ta'); };
    paint();
  });
})(window);
