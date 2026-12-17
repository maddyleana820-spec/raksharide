// Browser test: signup -> onboarding (medical skipped) -> rider app -> simulated phone drop -> hold-to-cancel -> second drop,
// phone "breaks" (page closed) -> server escalates -> control room sees it.   usage: node safety_flow.js BASE [screenshot_dir]
const { chromium } = require('playwright');
const BASE = process.argv[2] || 'http://localhost:5090', SHOTS = process.argv[3] || '';
const ok = (c, m) => { if (!c) { console.log('FAIL:', m); process.exitCode = 1; } else console.log('ok  :', m); };
const shot = async (p, n) => { if (SHOTS) await p.screenshot({ path: SHOTS + '/' + n + '.png' }); };

(async () => {
  const b = await chromium.launch();
  const errs = [];
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: false, deviceScaleFactor: 1,
    permissions: ['geolocation'], geolocation: { latitude: 11.3240, longitude: 76.8842, accuracy: 12 } });
  const p = await ctx.newPage();
  p.on('pageerror', e => errs.push('page ' + e.message));
  p.on('console', x => { if (x.type() === 'error' && !/tile|ERR_|Failed to load resource/.test(x.text())) errs.push('console ' + x.text()); });

  // ---- 1. a logged-out visitor is sent to log in
  await p.goto(BASE + '/rider');
  ok(/\/account\/login/.test(p.url()), 'logged-out /rider redirects to login');

  // ---- 2. sign up
  await p.goto(BASE + '/account/signup');
  await p.fill('#email', 'e2e@example.com'); await p.fill('#password', 'correct-horse-9');
  await p.check('input[name=consent]');
  await p.click('button[type=submit]'); await p.waitForURL('**/onboarding');
  ok(true, 'signed up, landed on onboarding');

  // ---- 3. onboarding: basic, vehicle, contacts; skip medical; skip insurance
  const open = async id => { if (!(await p.getAttribute('#' + id, 'open') !== null)) await p.click('#' + id + ' summary'); };
  await open('s-basic');
  await p.fill('#b-name', 'Asha K'); await p.fill('#b-phone', '9876543210'); await p.fill('#b-dob', '1999-04-02'); await p.selectOption('#b-gender', 'female'); await p.fill('#b-city', 'Coonoor');
  await p.click('[data-save=basic]'); await p.waitForTimeout(500);
  await open('s-licence');
  await p.fill('#l-number', 'TN37 20190001234'); await p.fill('#l-valid', '2045-01-01');
  await p.click('[data-save=licence]'); await p.waitForTimeout(500);
  ok(/18/.test(await p.innerText('#e-licence')), 'licence step refuses without the "I am 18 or older" tick: ' + (await p.innerText('#e-licence')).slice(0, 50));
  await p.check('#l-confirm'); await p.click('[data-save=licence]'); await p.waitForTimeout(500);
  await open('s-vehicle');
  await p.fill('#v-reg', 'TN37AB1234'); await p.fill('#v-model', 'Honda Shine');
  await p.click('[data-save=vehicle]'); await p.waitForTimeout(500);
  await open('s-personal');
  await p.fill('#c1-name', 'Meena'); await p.fill('#c1-phone', '9123456780'); await p.fill('#c1-rel', 'mother');
  await p.fill('#c2-name', 'Ravi'); await p.fill('#c2-phone', '9000000002');
  await p.click('[data-save=personal]'); await p.waitForTimeout(500);
  await open('s-medical');
  ok(await p.locator('[data-skip=medical]').count() === 0, 'there is no Skip button on the medical step');
  await p.click('[data-save=medical]'); await p.waitForTimeout(400);
  ok(/blood group/i.test(await p.innerText('#e-medical')), 'empty medical step is refused: ' + (await p.innerText('#e-medical')).slice(0, 50));
  await p.selectOption('#m-blood', 'O+'); await p.fill('#m-allergies', 'penicillin'); await p.fill('#m-conditions', 'None'); await p.check('#m-consent');
  await p.click('[data-save=medical]'); await p.waitForTimeout(500);
  await open('s-insurance');
  await p.click('[data-ins=skipped]'); await p.click('[data-save=insurance]');
  await p.waitForSelector('#doneCard', { state: 'visible', timeout: 5000 });
  ok(true, 'profile complete: licence + medical filled in, insurance skipped');
  await shot(p, 'e2e_onboarding_done');

  // ---- 4. no hardware: use the virtual bike (switches the engine cut-off on)

  // ---- 5. rider app, signed in
  await p.goto(BASE + '/rider');
  const who = await p.innerText('#whoami'); const hero = await p.innerText('#heroSub');
  ok(/Asha K/.test(who) && /TN37AB1234/.test(who), 'rider app shows the signed-in rider and vehicle');
  ok(/safety timer/i.test(hero) && !/20-second/.test(hero), 'hero text describes the safety timer, not the guest 20 s flow');
  ok((await p.innerText('#vehBody')).includes('TN37AB1234'), 'vehicle card loaded');
  await p.click('#btnVirtOn');
  await p.waitForFunction(() => /ENGINE RUNNING/.test(document.getElementById('engState').textContent), null, { timeout: 8000 });
  ok(true, 'virtual bike on, engine running');
  const engine = () => p.innerText('#engState');
  await shot(p, 'e2e_rider_signed_in');

  // ---- 5b. dead-zone watch: start, see the server clock, end
  ok(/Alert if nothing is heard for 1 h 20 min/.test(await p.innerText('#zCalc')), 'watch form explains the 80 min allowance for 40 km at 40 km/h');
  await p.click('#zStart');
  await p.waitForFunction(() => /alert in/.test(document.getElementById('zState').textContent), null, { timeout: 8000 });
  ok(/alert in 1 h (19|20) min/.test(await p.innerText('#zState')), 'watch is running with the server clock: ' + (await p.innerText('#zState')));
  await shot(p, 'e2e_zone_watch');
  await p.click('#zEnd');
  await p.waitForFunction(() => document.getElementById('zoneIdle').style.display !== 'none', null, { timeout: 8000 });
  ok(true, 'ending the watch returns to the start form');

  // ---- 6. phone dropped (simulated; demo clock 20 s) -> timer overlay
  await p.click('#simDrop');
  await p.waitForSelector('#safetyOv.show', { timeout: 15000 });
  ok(/PHONE DROPPED/.test(await p.innerText('#sfTitle')), 'phone drop started the safety timer');
  await p.waitForFunction(() => /ENGINE CUT OFF/.test(document.getElementById('engState').textContent), null, { timeout: 15000 });
  ok(true, 'bike was stopped: ENGINE CUT OFF while the timer runs');
  const c0 = parseInt(await p.innerText('#sfCount'), 10);
  ok(c0 > 10 && c0 <= 20, 'countdown shows the (demo) clock: ' + c0);
  await shot(p, 'e2e_timer');

  // ---- 7. a 2.5 s hold must NOT cancel, a 3.2 s hold must
  const box = await p.locator('#sfHold').boundingBox(); const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  await p.mouse.move(cx, cy); await p.mouse.down(); await p.waitForTimeout(2500); await p.mouse.up(); await p.waitForTimeout(600);
  ok(await p.locator('#safetyOv.show').count() === 1, 'releasing after 2.5 s does not cancel');
  await p.mouse.move(cx, cy); await p.mouse.down(); await p.waitForTimeout(1500);
  await shot(p, 'e2e_hold_progress');
  await p.waitForTimeout(1900); await p.mouse.up();
  await p.waitForSelector('#safetyOv.show', { state: 'detached', timeout: 4000 }).catch(() => {});
  await p.waitForTimeout(500);
  ok(await p.locator('#safetyOv.show').count() === 0, 'holding 3 s cancels and closes the overlay');
  const st = await (await p.request.get(BASE + '/api/safety/active')).json();
  ok(st.session && st.session.status === 'cancelled' && st.session.cancelled_by === 'phone', 'server records cancelled by phone');
  await p.waitForFunction(() => /ENGINE RUNNING/.test(document.getElementById('engState').textContent), null, { timeout: 10000 });
  ok(true, 'the 3 s hold also restored the engine');

  // ---- 7a. a MOVING bike is never cut; once it stops, it is
  await p.click('#virtSeg button[data-kmh="40"]'); await p.waitForTimeout(2500);
  await p.click('#simDrop'); await p.waitForSelector('#safetyOv.show', { timeout: 15000 });
  await p.waitForTimeout(6000);
  ok(!/CUT OFF/.test(await engine()), 'moving at 40 km/h: engine NOT cut (' + (await engine()) + ')');
  await p.evaluate(() => document.querySelector('#virtSeg button[data-kmh="0"]').click());
  await p.waitForFunction(() => /ENGINE CUT OFF/.test(document.getElementById('engState').textContent), null, { timeout: 12000 });
  ok(true, 'bike stopped: ENGINE CUT OFF');
  const b2 = await p.locator('#sfHold').boundingBox();
  await p.mouse.move(b2.x + b2.width / 2, b2.y + b2.height / 2); await p.mouse.down(); await p.waitForTimeout(3300); await p.mouse.up();
  await p.waitForFunction(() => /ENGINE RUNNING/.test(document.getElementById('engState').textContent), null, { timeout: 10000 });
  ok(true, 'held 3 s: engine restored');
  await shot(p, 'e2e_engine_restored');

  // ---- 7b. no signal when the phone drops: falls back to the on-phone 20 s countdown (queued alert + SMS option)
  await ctx.setOffline(true);
  await p.click('#simDrop');
  await p.waitForSelector('#overlay.show', { timeout: 15000 });
  ok(await p.locator('#safetyOv.show').count() === 0, 'offline drop uses the on-phone countdown, not the server timer');
  await p.click('#btnImOk'); await ctx.setOffline(false);
  await p.waitForTimeout(1500);

  // ---- 8. the phone's screen "breaks": start a timer, then close the page entirely
  await p.waitForTimeout(1500);
  await p.click('#simDrop');
  await p.waitForSelector('#safetyOv.show', { timeout: 15000 });
  await p.close();                                                          // no screen, no tab, nothing left running on the phone
  const rest = await ctx.newPage();                                         // a request context only (cookies kept), not the app
  await rest.waitForTimeout(23000);                                         // > the 20 s demo clock

  // ---- 9. control room sees the alert
  const dctx = await b.newContext({ viewport: { width: 1440, height: 900 } });
  const d = await dctx.newPage();
  d.on('pageerror', e => errs.push('dispatch ' + e.message));
  await d.goto(BASE + '/dispatch'); await d.fill('#pin', '1234'); await d.click('button[type=submit]'); await d.waitForURL('**/dispatch');
  await d.waitForTimeout(2500);
  const list = await d.innerText('#list');
  ok(/SAFETY TIMER/i.test(list), 'control room queue shows the SAFETY TIMER incident');
  await d.click('#list .inc, #list [data-id], #list > *').catch(() => {});
  await d.waitForTimeout(800);
  const det = await d.innerText('#detail');
  ok(/safety timer/i.test(det) && /Phone dropped/.test(det) && /Asha K/.test(det), 'detail shows trigger, rider name');
  ok(/incident #\d+ opened/i.test(det) && /called \(simulated\)/i.test(det), 'timeline shows the escalation and says the calls are simulated');
  ok(/penicillin/.test(det) && /O\+/.test(det), 'medical details (mandatory) are shown to the control room');
  ok(!/TN372019|0001234/.test(det), 'licence number is not shown to the control room');
  await shot(d, 'e2e_dispatch_safety');

  ok(errs.length === 0, 'no JS errors' + (errs.length ? ': ' + errs.join(' | ') : ''));
  await b.close();
  console.log(process.exitCode ? 'E2E FAILED' : 'E2E OK');
})().catch(e => { console.log('E2E CRASH', e.message); process.exit(2); });
