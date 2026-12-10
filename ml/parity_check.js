// node ml/parity_check.js   (run `python -m ml.parity_export` first)
const fs = require('fs'), path = require('path');
const { HybridDetector } = require('../static/mldetector.js');
const models = {};
for (const f of ['ml_model.json', 'ml_model_v1.json', 'ml_model_v3.json']) models[f] = JSON.parse(fs.readFileSync(path.join(__dirname, '../static/' + f), 'utf8'));
const data = JSON.parse(fs.readFileSync(path.join(__dirname, '_cache/parity.json'), 'utf8'));
let bad = 0, nCand = 0, nAlert = 0, maxDp = 0;
for (const tr of data) {
  const det = new HybridDetector(models[tr.model]); let ev = null;
  for (const [t, a, v] of tr.samples) { const r = det.push(t, a, v); if (r && !ev) ev = r; }
  let ok = det.candidates.length === tr.candidates.length;
  for (let i = 0; ok && i < tr.candidates.length; i++) {
    const c = det.candidates[i], e = tr.candidates[i];
    nCand++;
    ok = c.alert === e.alert && Math.abs(c.t0 - e.t0) < 1e-9 && c.features.every((f, j) => Math.abs(f - e.features[j]) < 1e-9);
    if (c.prob !== null && e.prob !== null) { maxDp = Math.max(maxDp, Math.abs(c.prob - e.prob)); ok = ok && Math.abs(c.prob - e.prob) < 1e-9; }
  }
  const same = (!ev && !tr.expected_event) || (ev && tr.expected_event && JSON.stringify(ev) === JSON.stringify(tr.expected_event));
  if (ev) nAlert++;
  if (!ok || !same) { bad++; console.log('MISMATCH', tr.kind, JSON.stringify(ev), JSON.stringify(tr.expected_event)); }
}
console.log(`${data.length - bad}/${data.length} traces identical Python vs JS (${nCand} candidates, ${nAlert} alerts, max |dp| = ${maxDp.toExponential(1)})`);
process.exit(bad ? 1 : 0);
