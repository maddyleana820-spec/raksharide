// Records the 90-second walkthrough of the REAL app (nothing is mocked in the video).
//   node demo/record_demo.js [OUT_DIR]        needs: pip install -r requirements.txt, playwright (npm i playwright), ffmpeg
// It starts the Flask app on a throw-away database, seeds one rider through the public API, then drives two
// browser frames (rider phone + control room) while captions explain each step. The countdown is shortened to 15 s
// for the film - the app allows that only for simulated alerts; real alerts always get 90 s.
const { spawn, execFileSync } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path');
let chromium; try { ({ chromium } = require('playwright')); } catch (e) { ({ chromium } = require('/opt/node22/lib/node_modules/playwright')); }

const ROOT = path.resolve(__dirname, '..');
const OUT = path.resolve(process.argv[2] || path.join(ROOT, 'demo', 'out'));
const PORT = process.env.DEMO_PORT || '5093', TOTAL_S = 90;
const PH = 'http://localhost:' + PORT, CR = PH;      // one origin: the session holds the rider and the dispatcher keys side by side
const sleep = ms => new Promise(r => setTimeout(r, ms));
fs.mkdirSync(OUT, { recursive: true });
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'rr-demo-'));

(async () => {
  const srv = spawn(process.env.PYTHON || 'python3', ['app.py'], { cwd: ROOT, stdio: 'ignore',
    env: Object.assign({}, process.env, { PORT, GH_DB: path.join(tmp, 'demo.db'), GH_PIN: '1234', GH_SECRET: 'demo-secret', GH_FLEET_KEY: 'fleet-demo-key' }) });
  try {
    for (let i = 0; i < 60; i++) { try { if ((await fetch(PH + '/')).ok) break; } catch (e) { /* wait */ } await sleep(250); }
    const b = await chromium.launch();
    const ctx = await b.newContext({ viewport: { width: 1600, height: 900 }, recordVideo: { dir: OUT, size: { width: 1600, height: 900 } },
      permissions: ['geolocation'], geolocation: { latitude: 11.3240, longitude: 76.8842, accuracy: 12 } });
    const page = await ctx.newPage();
    const errs = []; page.on('pageerror', e => errs.push(e.message));

    // ---- seed (off camera, through the public API in a separate context)
    const seed = await b.newContext(); const sp = await seed.newPage();
    await sp.goto(PH + '/account/signup'); await sp.fill('#email', 'asha@example.com'); await sp.fill('#password', 'correct-horse-9'); await sp.check('input[name=consent]');
    await sp.click('button[type=submit]'); await sp.waitForURL('**/onboarding');
    const put = (u, d) => sp.request.put(PH + u, { data: d });
    await put('/api/me/basic', { name: 'Asha K', phone: '9876543210', dob: '2003-04-02', gender: 'female', city: 'Coonoor' });
    await put('/api/me/licence', { type: 'DL', number: 'TN37 20210001234', valid_until: '2045-01-01', confirm_18: true });
    await put('/api/me/vehicle', { reg_no: 'TN37AB1234', kind: 'motorcycle', make_model: 'Honda Shine' });
    await put('/api/me/personal', { c1_name: 'Meena', c1_phone: '9123456780', c1_rel: 'mother', c2_name: 'Ravi', c2_phone: '9000000002' });
    await put('/api/me/medical', { blood_group: 'O+', allergies: 'penicillin', conditions: 'asthma', consent: true });
    await put('/api/me/insurance', { status: 'skipped' });
    await sp.request.post(PH + '/api/me/vehicle/virtual', { data: {} });
    const cookies = await seed.cookies(); await ctx.addCookies(cookies);

    const t0 = Date.now(); const at = s => sleep(Math.max(0, s * 1000 - (Date.now() - t0)));
    await page.goto(PH + '/static/demo_stage.html');
    await page.evaluate(([a, c]) => { document.getElementById('fph').src = a; document.getElementById('fcr').src = c; }, [PH + '/rider', CR + '/login']);
    await page.evaluate(() => card('RakshaRide', 'Automatic crash alert for two-wheeler riders', 'Team TECH SOLVERZZ - Road Safety Innovation Challenge 2027 - Theme 3'));
    await sleep(1500);
    const fph = () => page.frames().find(f => /\/(rider|ok\/)/.test(f.url()));
    const fcr = () => page.frames().find(f => /\/(login|dispatch|incident\/)/.test(f.url()));
    // control-room login (hidden behind the title card)
    let c = fcr(); await c.evaluate(() => fetch('/login', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: 'pin=1234' }));
    await c.evaluate(() => { location.href = '/dispatch'; }); await c.waitForURL('**/dispatch');
    await at(5); await page.evaluate(() => hideCard());

    // ---- 1. rider app + language
    await page.evaluate(() => cap('1. A rider who finished onboarding', 'Licence, medical details and two emergency contacts are saved. Monitoring is on.'));
    await at(9);
    await page.evaluate(() => cap('2. Tamil / English switch', 'The safety screen can be shown in Tamil. Tap the language chip.'));
    await fph().click('#langBtn'); await at(13);

    // ---- 3. false alarm: hold 3 s to cancel
    await page.evaluate(() => cap('3. Phone dropped - 90 s timer starts (shortened to 15 s in this film)', 'The server owns the clock. A hold-to-cancel stops a false alarm.'));
    await fph().evaluate(() => GHSafety.trigger('phone_drop', { lat: 11.3240, lon: 76.8842, simulated: true, countdown_s: 15 }));
    await at(15.5);
    await fph().waitForSelector('#safetyOv.show', { timeout: 8000 });
    const hb = await fph().locator('#sfHold').boundingBox();
    // pointer events inside an iframe use page coordinates
    const hx = hb.x + hb.width / 2, hy = hb.y + hb.height / 2;      // boundingBox of an element inside a frame is already in page coordinates
    await page.mouse.move(hx, hy); await page.mouse.down();
    await page.evaluate(() => cap('Rider is fine: holds the button for 3 seconds', 'A tap is not enough, so a bump in the pocket cannot cancel a real alert.'));
    await sleep(3400); await page.mouse.up();
    await page.evaluate(() => cap('Cancelled - no alert was sent', 'The server stopped the clock only after a full 3-second hold.'));
    await at(24);

    // ---- 4. real alarm: nobody answers
    await page.evaluate(() => cap('4. Crash - nobody answers', 'Countdown reaches zero on the server, with the phone screen irrelevant.'));
    await fph().evaluate(() => GHSafety.trigger('crash', { lat: 11.3240, lon: 76.8842, peak_g: 8.2, speed_kmh: 52, simulated: true, countdown_s: 15 }));
    await at(41);
    await page.evaluate(() => cap('5. Alert reaches the control room', 'Blood group, allergies, location and contacts arrive with it - no phone call needed.'));
    await at(46);

    // ---- 6. dispatch
    await page.evaluate(() => cap('6. Ranked ambulances and hospitals', 'The dispatcher confirms with one click. Hospital gets a pre-alert.'));
    c = fcr();
    await c.waitForSelector('#btnDispatch', { timeout: 15000 }).catch(() => {});
    await at(53);
    if (await c.locator('#btnDispatch').count()) await c.click('#btnDispatch');
    await at(60);
    await page.evaluate(() => cap('7. Contact check-in link', 'The emergency contact gets a private link in the alert message.'));
    // open the contact's link on the phone pane
    const link = await c.evaluate(async () => { const r = await (await fetch('/api/incidents')).json(); const list = r.incidents || r; const n = (list[0].notifications || []).find(x => /\/ok\//.test(x.body)); return n ? n.body.match(/https?:\/\/\S+\/ok\/\S+/)[0] : null; });
    if (link) { const tok = link.split('/ok/')[1]; await page.evaluate(u => { document.getElementById('fph').src = u; }, PH + '/ok/' + tok); }
    await at(66);
    const f2 = fph();
    if (f2) await f2.click('button[value=cannot_reach]');
    await at(70);
    await page.evaluate(() => cap('8. Control room sees the answer', 'Contact says: cannot reach the rider. Dispatch is already on the way.'));
    await at(76);

    // ---- 9. report
    await page.evaluate(() => cap('9. Printable incident report', 'Every step with its time: alert, call, dispatch, contact answer.'));
    if (c.url()) { const m = await c.evaluate(async () => { const r = await (await fetch('/api/incidents')).json(); return (r.incidents || r)[0].id; }); await page.evaluate(([u]) => { document.getElementById('fcr').src = u; }, [CR + '/incident/' + m + '/report']); }
    await at(84);
    await page.evaluate(() => card('Honest limits', 'SMS and calls are simulated in this build - no phone company is connected.', 'Hardware tracker firmware compiled but not run on a board. Countdown shortened to 15 s for the film only.'));
    await at(TOTAL_S);
    const vid = page.video();
    await ctx.close(); await b.close();
    const webm = await vid.path();
    const mp4 = path.join(OUT, 'RakshaRide_demo_90s.mp4');
    execFileSync('ffmpeg', ['-y', '-i', webm, '-t', String(TOTAL_S), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '23', '-preset', 'medium', '-movflags', '+faststart', '-an', mp4], { stdio: 'ignore' });
    console.log('wrote', mp4, errs.length ? 'page errors: ' + errs.join(' | ') : 'no page errors');
  } finally { srv.kill(); }
})().catch(e => { console.error(e); process.exit(1); });
