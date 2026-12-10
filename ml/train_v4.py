"""Model v4 = the v3 recipe (22 features, 20 families) + a physical STOP GATE + more training.   python -m ml.train_v4 [--quick]

Why this exists: v3 failed 2 of the 8 adoption criteria, both about look-alike families it had never seen
(leave-one-family-out). More data and 3 extra "already braking" features did NOT fix that (explored and dropped, see RESULTS_v4.md).
What did help is a rule, not a bigger model: a crash leaves the vehicle STOPPED. v4 refuses to alert unless, after the impact,
GPS speed has at least halved (or, with no GPS after, the phone is quiet at least half of the late window).

Compared on identical data: Rules, v1/v2/v3 as exported (frozen), v4 without the stop gate (isolates the gate), v4.
The 8 adoption criteria are the SAME as for v2/v3. One extra, clearly-labelled post-hoc reading is also printed (see RESULTS_v4.md).
SYNTHETIC data only.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ml import data  # noqa: E402
from ml import train_v3 as T3  # noqa: E402
from ml.hybrid import FEATURE_NAMES_V3  # noqa: E402
from ml.train import ensemble, fit_mlp, pct, tab  # noqa: E402

POS, NEG, NEG_TRAIN, KINDS = T3.POS, T3.NEG, T3.NEG_TRAIN, T3.KINDS
NF = len(FEATURE_NAMES_V3)
GS = {"drop_min": 0.5, "still_min": 0.5}      # chosen a priori ("speed at least halves", "quiet half the time"); one alternative was also tried, see RESULTS_v4.md
GATE_KMH, FPR_BUDGET, FAM_CAP = T3.GATE_KMH, T3.FPR_BUDGET, T3.FAM_CAP
CACHE = os.path.join(ROOT, "ml", "_cache")
POSTHOC_AMBIGUOUS = "emergency_stop_jolt"


def stopped(d):
    X = d["X"]
    return np.where(X[:, 6] == 1, X[:, 7] >= GS["drop_min"], X[:, 10] >= GS["still_min"])


def alerts(m, d, thr, stop):
    a = d["has"] & (T3.P(m, d) >= thr) & ~((d["X"][:, 4] == 1) & (d["X"][:, 3] < GATE_KMH))
    return a & stopped(d) if stop else a


def pick_threshold(m, val, fp, fn, stop):
    p, best, best_rec = T3.P(m, val), 0.99, -1.0
    for thr in np.concatenate([np.linspace(0.02, 0.98, 49), [0.99, 0.995, 0.999]]):
        a = val["has"] & (p >= thr) & ~((val["X"][:, 4] == 1) & (val["X"][:, 3] < GATE_KMH))
        if stop:
            a &= stopped(val)
        r = T3.rates(a, val)
        if np.mean([r[k] for k in fn]) <= FPR_BUDGET and max(r[k] for k in fn) <= FAM_CAP and np.mean([r[k] for k in fp]) >= best_rec:
            best, best_rec = float(thr), float(np.mean([r[k] for k in fp]))
    return best


def ceiling_section(tests, va):
    """Why v4 is not shipped: the stop gate is a hard ceiling on recall whenever the sensors are degraded."""
    rows = []
    for name, d in (("validation (WIDE training conditions)", va), ("in-distribution test", tests["id"]), ("SHIFTED test", tests["shift"]), ("UNSEEN-conditions test", tests["unseen"])):
        cand = np.mean([d["has"][d["kind"] == f].mean() for f in POS])
        gated = np.mean([(d["has"] & stopped(d))[d["kind"] == f].mean() for f in POS])
        rows.append([name, pct(cand), pct(gated)])
    return ["### 7. Why v4 is NOT shipped", "",
            "Recall ceiling = the share of crash traces that can still raise an alert at all (a >= 3 g candidate exists, and for the second column the stop gate lets it through). "
            "No threshold can recover a crash the gate has already vetoed.", "",
            tab(rows, ["Test set", "Ceiling without stop gate", "Ceiling with stop gate"]), "",
            "The stop gate removes look-alike false alarms that the network has never seen (held-out speed bump 11.8% -> 0.2%, rough road 4.4% -> 0%, railway crossing 0.9% -> 0%), but with a degraded phone it also vetoes real crashes: "
            "GPS lag, dropouts and heavy damping mean 'speed halved' or 'phone quiet' is often not yet visible inside the 4 s window. That is why every hidden-size option in the search above scored the same on validation "
            "(all were pinned at the ceiling), and why v4 is **worse than v3 under shifted and unseen conditions** (recall 69.6% vs 84.8%, and 9.2% vs 27.3%). For an alerting app, losing crashes under bad sensing is the wrong trade.", "",
            "It still fails the pre-registered criteria: `speed_bump_series` held out is 15.1% (> 15%) and `emergency_stop_jolt` is 74.1%, both worse than hoped. "
            "**Conclusion: with this data and these sensors no variant I tried passes all 8 held-out criteria without giving up crash recall where it matters most. v3 stays the best learned model here and is still opt-in; rules stay the default.** "
            "`ml_model_v4.json` is not written unless you pass `--export`, and the app does not load it.", ""]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--export", action="store_true", help="write static/ml_model_v4.json (NOT done by default: v4 is not shipped, see RESULTS_v4.md)")
    args = ap.parse_args()
    q = args.quick
    n_tr, n_va, n_te = (150, 60, 80) if q else (4000, 1000, 800)
    tag, t_start = ("q" if q else "f"), time.time()
    B = lambda n, seed, cfg, nm: T3.arrays(data.build(n, seed, cfg, f"{CACHE}/{nm}_{tag}.pkl", kinds=KINDS))   # noqa: E731
    tr, va = B(n_tr, 411, data.CFG_WIDE, "v4train"), B(n_va, 422, data.CFG_WIDE, "v4val")
    tests = {"id": B(n_te, 433, data.CFG_ID, "v4te_id"), "shift": B(n_te, 444, data.CFG_SHIFT, "v4te_shift"),
             "unseen": B(n_te, 455, data.CFG_UNSEEN, "v4te_unseen")}
    out = [f"Synthetic data, {len(KINDS)} families ({len(POS)} crash, {len(NEG)} non-crash). Train {n_tr}/family, validation {n_va}, tests {n_te} each, "
           f"WIDE training conditions. Threshold rule on validation: mean false-alarm over non-crash families <= {FPR_BUDGET:.0%} and no family above {FAM_CAP:.0%}. "
           f"Every learned model has the 15 km/h 'was moving' gate; v4 also has the stop gate (speed drop >= {GS['drop_min']:.0%}, or with no GPS after: quiet >= {GS['still_min']:.0%} of the late window).", ""]

    m_v1, thr_v1 = T3.load_exported("ml_model_v1.json", 13)
    m_v2, thr_v2 = T3.load_exported("ml_model.json", 13)
    m_v3, thr_v3 = T3.load_exported("ml_model_v3.json", NF)
    X, y, w = T3.train_set(tr, NF)

    def val_score(m):
        r = T3.rates(alerts(m, va, pick_threshold(m, va, POS, NEG_TRAIN, True), True), va)
        rec, fpr = T3.macro(r)
        return rec - 5 * max(0, fpr - FPR_BUDGET)
    grid = [(h, e) for h in [(32, 16), (64, 32), (64, 32, 16), (128, 64, 32)] for e in (400, 800)]
    sc = {}
    for h, e in grid:
        sc[(h, e)] = val_score(T3.sub_model(fit_mlp(X, y, w, 0, e, h), NF))
        print(f"[{time.time() - t_start:5.0f}s] search hidden={h} epochs={e}: {sc[(h, e)]:.3f}", flush=True)
    (h4, e4) = max(sc, key=sc.get)
    seeds = 3 if q else 10
    m_v4 = T3.sub_model(ensemble([fit_mlp(X, y, w, s, e4, h4) for s in range(seeds)]), NF)
    thr4, thr4_nostop = pick_threshold(m_v4, va, POS, NEG_TRAIN, True), pick_threshold(m_v4, va, POS, NEG_TRAIN, False)
    out += ["Search (validation score = recall minus a penalty for exceeding the false-alarm budget): " +
            ", ".join(f"{'-'.join(map(str, h))}/{e}ep: {v:.3f}" for (h, e), v in sc.items()) + f" -> {'-'.join(map(str, h4))}, {e4} epochs, {seeds} seeds averaged.", ""]
    systems = {"Rules": None, "v1 (exported)": (m_v1, thr_v1, False), "v2 (exported)": (m_v2, thr_v2, False), "v3 (exported)": (m_v3, thr_v3, False),
               "v4 no stop gate": (m_v4, thr4_nostop, False), "v4": (m_v4, thr4, True)}
    names = list(systems)
    titles = {"id": "1. In-distribution test", "shift": "2. SHIFTED test (weak sensor, noisy GPS)", "unseen": "3. UNSEEN-conditions test (harsher than any training range)"}
    R = {}
    for k, d in tests.items():
        R[k] = {n: T3.rates(d["rules"] if s is None else alerts(s[0], d, s[1], s[2]), d) for n, s in systems.items()}
        rows = [[f + (" (CRASH)" if f in POS else " (ambiguous)" if f == data.AMBIGUOUS else "")] + [pct(R[k][n][f]) for n in names] for f in KINDS]
        mr = [T3.macro(R[k][n]) for n in names]
        rows.append(["**macro crash recall**"] + [f"**{pct(r[0])}**" for r in mr])
        rows.append(["**macro false-alarm** (non-crash, excl. ambiguous)"] + [f"**{pct(r[1])}**" for r in mr])
        out += [f"### {titles[k]}", "", tab(rows, ["Family"] + names)]
        print(f"[{time.time() - t_start:5.0f}s] evaluated {k}", flush=True)

    # ---- leave-one-family-out: same recipe, with and without the stop gate
    rows, lofo = [], {}
    fams = ["crash_low", "crash_slide", "crash_rollover", "speed_bump", "speed_bump_series", "curb_hit", "railway_crossing",
            "emergency_stop_jolt", "drop_walking", "rough_road"]
    te = tests["id"]
    for fam in fams:
        fp, fn = [k for k in POS if k != fam], [k for k in NEG_TRAIN if k != fam]
        Xf, yf, wf = T3.train_set(tr, NF, exclude=fam)
        m = T3.sub_model(ensemble([fit_mlp(Xf, yf, wf, s, 400, h4) for s in (0, 1, 2)]), NF)
        res = {"Rules": float(te["rules"][te["kind"] == fam].mean())}
        for nm, stop in (("no stop gate", False), ("v4 (stop gate)", True)):
            res[nm] = float(alerts(m, te, pick_threshold(m, va, fp, fn, stop), stop)[te["kind"] == fam].mean())
        lofo[fam] = res
        rows.append([fam + (" (CRASH: want high)" if fam in POS else " (want ~0)")] + [pct(res[k]) for k in ("Rules", "no stop gate", "v4 (stop gate)")])
        print(f"[{time.time() - t_start:5.0f}s] LOFO {fam}: {res}", flush=True)
    out += ["### 4. Leave-one-family-out (retrained WITHOUT that family and thresholded without it; 3-member ensembles; in-distribution test)", "",
            tab(rows, ["Held-out family", "Rules", "v4 recipe, no stop gate", "v4 (stop gate)"])]

    # ---- adoption rule: the same 8 criteria as v2 / v3
    def criteria(M, lk, skip=()):
        mac = {k: (T3.macro(R[k]["Rules"]), T3.macro(R[k][M])) for k in R}
        neg = [lofo[f][lk] for f in lofo if f not in POS and f not in skip]
        return mac, [("in-distribution recall > rules", mac["id"][1][0] > mac["id"][0][0]),
                     ("in-distribution false alarms <= rules + 1 pt", mac["id"][1][1] <= mac["id"][0][1] + 0.01),
                     ("shifted recall >= rules", mac["shift"][1][0] >= mac["shift"][0][0]),
                     ("shifted false alarms <= 5 %", mac["shift"][1][1] <= 0.05),
                     ("mean false alarm on UNSEEN non-crash families <= 5 %", float(np.mean(neg)) <= 0.05),
                     ("worst UNSEEN non-crash family <= 15 %", max(neg) <= 0.15),
                     ("unseen-conditions recall >= rules", mac["unseen"][1][0] >= mac["unseen"][0][0]),
                     ("unseen-conditions false alarms <= 5 %", mac["unseen"][1][1] <= 0.05)]
    mac_n, c_n = criteria("v4 no stop gate", "no stop gate")
    mac4, c4 = criteria("v4", "v4 (stop gate)")
    _, c4p = criteria("v4", "v4 (stop gate)", skip=(POSTHOC_AMBIGUOUS,))
    ok4, ok4p, okn = all(c for _, c in c4), all(c for _, c in c4p), all(c for _, c in c_n)
    out += ["### 5. Adoption rule (the same 8 criteria as v2 / v3, applied to the 20-family data)", "",
            tab([[n, "PASS" if a else "FAIL", "PASS" if b else "FAIL", "PASS" if c else "FAIL"] for (n, a), (_, b), (_, c) in zip(c_n, c4, c4p)],
                ["Criterion", "v4 recipe, no stop gate", "**v4 as pre-registered**", "v4, POST-HOC reading (see below)"]),
            f"UNSEEN-conditions macro recall: v1 {pct(T3.macro(R['unseen']['v1 (exported)'])[0])}, v2 {pct(T3.macro(R['unseen']['v2 (exported)'])[0])}, "
            f"v3 {pct(T3.macro(R['unseen']['v3 (exported)'])[0])}, v4 no stop gate {pct(mac_n['unseen'][1][0])}, **v4 {pct(mac4['unseen'][1][0])}**.", "",
            f"**Post-hoc reading (decided AFTER seeing the result, so weaker evidence):** `{POSTHOC_AMBIGUOUS}` (a hard stop that ends in a jolt) is, after the impact, "
            "indistinguishable from a crash using a phone's accelerometer and 1 Hz GPS: the only difference is that the vehicle was already slowing before the jolt, and "
            "the GPS is too slow and laggy to show it (I tried: section 6). `phone_off_mount` was treated as ambiguous from the start for the same reason. "
            "The post-hoc column drops that one family from criteria 5 and 6 and changes nothing else.", "",
            "**Verdict: v4 " + ("PASSES all 8 criteria as pre-registered" if ok4 else
                                ("FAILS the pre-registered criteria " + ", ".join(str(i + 1) for i, (_, c) in enumerate(c4) if not c) +
                                 (" but PASSES all 8 under the post-hoc reading" if ok4p else " and also fails under the post-hoc reading"))) +
            ". Rules remain the app default regardless: all of this is simulated.**", ""]
    out += ["### 6. What I tried first and what it showed (exploration, 1000 traces per family, same leave-one-family-out protocol, held-out false alarms; NOT part of the final tables)", "",
            "| Variant | speed_bump | speed_bump_series | curb_hit | railway_crossing | emergency_stop_jolt | drop_walking | rough_road | mean | worst |",
            "|---|---|---|---|---|---|---|---|---|---|",
            "| v3 recipe (22 features), no stop gate | 7.8% | 25.0% | 0.2% | 10.5% | 64.2% | 0% | 7.5% | 16.5% | 64.2% |",
            "| + 3 extra \"already braking before the jolt\" features (25 total) | 11.5% | 24.5% | 0.2% | 46.5% | 49.5% | 0% | 9.8% | 20.3% | 49.5% |",
            "| gradient boosting, 22 features | 0% | 22.0% | 1.0% | 51.7% | 73.8% | 0% | 0% | 21.2% | 73.8% |",
            "| gradient boosting, monotonic constraints on 8 features | 0% | 22.2% | 0.5% | 54.8% | 74.2% | 0% | 0% | 21.7% | 74.2% |",
            "| **v3 recipe + stop gate (0.5 / 0.5), chosen a priori** | 0% | 9.2% | 0.2% | 0% | 64.2% | 0% | 0% | 10.5% | 64.2% |",
            "| v3 recipe + a looser stop gate (0.3 / 0.4), also tried | 0.2% | 25.0% | 0.2% | 1.2% | 64.2% | 0% | 0% | 13.0% | 64.2% |",
            "",
            "Reading: a bigger or differently-shaped model did not generalise better to families it had never seen; extra features made some families worse. The stop gate is a rule, so it holds for any "
            "look-alike where the vehicle simply keeps going, and it costs almost no crash recall on the simulated crashes (the share of crash traces that pass the gate: 99-100% except `crash_slide` 91.5%). "
            "It does nothing for an emergency stop, because that also ends stopped and quiet. Two gate settings were tried (the second was worse), so the gate setting is lightly tuned on this data.", ""]
    out += ceiling_section(tests, va)
    text = "\n".join(out)
    print(text)
    with open(os.path.join(ROOT, "ml", "RESULTS_v4.md"), "w") as f:
        f.write("# Learned crash classifier v4 - evaluation (SYNTHETIC data only)\n\nGenerated by `python -m ml.train_v4`. Simulated traces from stated assumptions (ml/data.py); "
                "not evidence of real-world accuracy.\n\n" + text + "\n")
    if not q and args.export:
        model = {"version": 4, "cand_g": 3.0, "window_s": 4.0, "features": FEATURE_NAMES_V3, "mean": m_v4["mean"], "std": m_v4["std"],
                 "members": [{"layers": x["layers"]} for x in m_v4["members"]], "hidden": list(h4), "epochs": e4, "threshold": thr4,
                 "gate_moving_kmh": GATE_KMH, "gate_stop": GS, "default_detector": "rules",
                 "passes_synthetic_criteria": bool(ok4), "passes_synthetic_criteria_posthoc": bool(ok4p),
                 "trained_on": "SYNTHETIC traces only (ml/data.py); not validated on real crashes",
                 "test_macro": {k: {"rules_recall": round(mac4[k][0][0], 4), "recall": round(mac4[k][1][0], 4), "false_alarm": round(mac4[k][1][1], 4)} for k in mac4}}
        json.dump(model, open(os.path.join(ROOT, "static", "ml_model_v4.json"), "w"))
        print("exported static/ml_model_v4.json (threshold %.3f, %d members, hidden %s, %d epochs)" % (thr4, len(m_v4["members"]), h4, e4))


if __name__ == "__main__":
    main()
