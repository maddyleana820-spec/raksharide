// stdin: JSON [{kind, t:[...], a:[...]}...]  ->  stdout: JSON {kind: [triggers per trace]}
const { Watcher } = require('../../static/safetywatch.js');
let s = ''; process.stdin.on('data', d => s += d).on('end', () => {
  const out = {};
  for (const tr of JSON.parse(s)) {
    const w = new Watcher(); const fired = [], peaks = [];
    for (let i = 0; i < tr.t.length; i++) { const r = w.push(tr.t[i], tr.a[i]); if (r) { fired.push(r.trigger); peaks.push(r.peak_g); } }
    (out[tr.kind] = out[tr.kind] || []).push(fired);
    (out['peaks:' + tr.kind] = out['peaks:' + tr.kind] || []).push(peaks);
  }
  console.log(JSON.stringify(out));
});
