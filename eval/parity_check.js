// node eval/parity_check.js  (run eval/export_parity.py first)
const fs = require('fs');
const path = require('path');
const { CrashDetector } = require('../static/detector.js');
const data = JSON.parse(fs.readFileSync(path.join(__dirname, 'parity.json'), 'utf8'));
let bad = 0;
for (const tr of data) {
  const det = new CrashDetector();
  let ev = null;
  for (const [t, a, v] of tr.samples) { ev = det.push(t, a, v); if (ev) break; }
  const exp = tr.expected;
  const same = (!ev && !exp) || (ev && exp &&
    ev.t === exp.t && ev.peak_g === exp.peak_g && ev.confidence === exp.confidence &&
    ev.severity === exp.severity && ev.speed_before === exp.speed_before &&
    ev.speed_after === exp.speed_after && ev.still_std === exp.still_std);
  if (!same) { bad++; console.log('MISMATCH', tr.kind, JSON.stringify(ev), JSON.stringify(exp)); }
}
console.log(`${data.length - bad}/${data.length} traces identical between Python and JS`);
process.exit(bad ? 1 : 0);
