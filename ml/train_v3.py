"""Model v3: richer features (22) + harder scenario families (20).   python -m ml.train_v3 [--quick]

Compared on identical data (the 20-family set, three test conditions):
  Rules                  the deployed rule detector
  v1 / v2 (as exported)  the frozen static/ml_model_v1.json / ml_model.json; they use the first 13 features and have
                         NEVER seen the 5 new families (so those are a fair 'unseen family' test for them)
  v2-recipe retrained    13 features, wide training, retrained on the 20-family data: isolates the effect of the FEATURES
  v3                     22 features, wide training, 7-member ensemble, 3 hidden-size options: the new model
All learned models use the physical gate (< 15 km/h => no alert). SYNTHETIC data only: see ml/RESULTS_v3.md.
"""
import argparse
import json
import os
import sys

import numpy as np
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ml import data  # noqa: E402
from ml.hybrid import FEATURE_NAMES_V3  # noqa: E402
from ml.train import ensemble, fit_mlp, fit_sk, mlp_p, probs, tab, pct  # noqa: E402

POS, NEG = data.POS3, data.NEG3
NEG_TRAIN = [k for k in NEG if k != data.AMBIGUOUS]
KINDS = data.KINDS3
FPR_BUDGET, FAM_CAP, GATE_KMH = 0.02, 0.03, 15.0
CACHE = os.path.join(ROOT, "ml", "_cache")
NF3 = len(FEATURE_NAMES_V3)


def arrays(recs):
    X = np.zeros((len(recs), NF3))
    for i, r in enumerate(recs):
        if r["feats"] is not None:
            X[i] = r["feats"]
    return {"kind": np.array([r["kind"] for r in recs]), "y": np.array([r["y"] for r in recs]),
            "has": np.array([r["has_cand"] for r in recs]), "X": X,
            "rules": np.array([r["rules"] for r in recs]), "imp": np.array([r["impact4"] for r in recs])}


def weights(kind):
    w = np.zeros(len(kind))
    for fams in (POS, NEG_TRAIN):
        for f in fams:
            m = kind == f
            if m.any():
                w[m] = 1.0 / m.sum() / len(fams)
    return w


def sub_model(m, nf):
    """View of a model that only looks at the first nf features."""
    return {**m, "nf": nf}


def P(m, d):
    X = d["X"][:, :m.get("nf", NF3)]
    if m["kind"] == "ens":
        return np.mean([mlp_p(x, X) for x in m["members"]], axis=0)
    return probs(m, X)


def alerts(m, d, thr, gate=True):
    a = d["has"] & (P(m, d) >= thr)
    if gate:
        a &= ~((d["X"][:, 4] == 1) & (d["X"][:, 3] < GATE_KMH))
    return a


def rates(a, d):
    return {k: float(a[d["kind"] == k].mean()) for k in KINDS}


def macro(r, neg=None):
    return float(np.mean([r[k] for k in POS])), float(np.mean([r[k] for k in (neg or NEG_TRAIN)]))


def pick_threshold(m, val, fp, fn, gate=True):
    p = P(m, val)
    best, best_rec = 0.99, -1.0
    for thr in np.concatenate([np.linspace(0.02, 0.98, 49), [0.99, 0.995, 0.999]]):
        a = val["has"] & (p >= thr)
        if gate:
            a &= ~((val["X"][:, 4] == 1) & (val["X"][:, 3] < GATE_KMH))
        r = rates(a, val)
        rec, fpr = np.mean([r[k] for k in fp]), np.mean([r[k] for k in fn])
        if fpr <= FPR_BUDGET and max(r[k] for k in fn) <= FAM_CAP and rec >= best_rec:
            best, best_rec = float(thr), rec
    return best


def train_set(tr, nf, exclude=None):
    keep = tr["has"] & (tr["kind"] != data.AMBIGUOUS)
    if exclude:
        keep &= tr["kind"] != exclude
    return tr["X"][keep][:, :nf], tr["y"][keep], weights(tr["kind"])[keep]


def load_exported(fname, nf):
    j = json.load(open(os.path.join(ROOT, "static", fname)))
    members = [{"mean": np.array(j["mean"]), "std": np.array(j["std"]), "layers": m["layers"]} for m in j["members"]]
    m = ensemble(members) if len(members) > 1 else {**members[0], "kind": "mlp"}
    m["nf"] = nf
    return m, j["threshold"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--no-export", action="store_true")
    a = ap.parse_args()
    q = a.quick
    n_tr, n_va, n_te = (150, 60, 80) if q else (2000, 500, 400)
    tag = "q" if q else "f"
    B = lambda n, seed, cfg, nm: arrays(data.build(n, seed, cfg, f"{CACHE}/{nm}_{tag}.pkl", kinds=KINDS))   # noqa: E731
    tr, va = B(n_tr, 211, data.CFG_WIDE, "v3train"), B(n_va, 222, data.CFG_WIDE, "v3val")
    tests = {"id": B(n_te, 233, data.CFG_ID, "v3te_id"), "shift": B(n_te, 244, data.CFG_SHIFT, "v3te_shift"),
             "unseen": B(n_te, 255, data.CFG_UNSEEN, "v3te_unseen")}
    out = [f"Synthetic data, {len(KINDS)} families ({len(POS)} crash, {len(NEG)} non-crash; 5 of them new in v3). Train {n_tr}/family, validation {n_va}, tests {n_te} each, WIDE training conditions. "
           f"Threshold rule on validation: mean false-alarm over non-crash families <= {FPR_BUDGET:.0%} and no family above {FAM_CAP:.0%}. Physical gate on for every learned model.", ""]

    # ---- models
    m_v1, thr_v1 = load_exported("ml_model_v1.json", 13)
    m_v2, thr_v2 = load_exported("ml_model.json", 13)
    X13, y13, w13 = train_set(tr, 13)
    X22, y22, w22 = train_set(tr, NF3)

    def val_score(m):
        r = rates(alerts(m, va, pick_threshold(m, va, POS, NEG_TRAIN)), va)
        rec, fpr = macro(r)
        return rec - 5 * max(0, fpr - FPR_BUDGET)

    def build_ens(X, y, w, nf, seeds, sizes):
        sc = {h: val_score(sub_model(fit_mlp(X, y, w, 0, 400, h), nf)) for h in sizes}
        h = max(sc, key=sc.get)
        return sub_model(ensemble([fit_mlp(X, y, w, s, 400, h) for s in range(seeds)]), nf), h, sc
    m_v2r, h2, sc2 = build_ens(X13, y13, w13, 13, 5, [(32, 16), (64, 32)])
    m_v3, h3, sc3 = build_ens(X22, y22, w22, NF3, 7, [(32, 16), (64, 32), (64, 32, 16)])
    hgb = sub_model(fit_sk("hgb", X22, y22, w22, 0), NF3)
    thr = {"v2r": pick_threshold(m_v2r, va, POS, NEG_TRAIN), "v3": pick_threshold(m_v3, va, POS, NEG_TRAIN),
           "v3_nogate": pick_threshold(m_v3, va, POS, NEG_TRAIN, gate=False), "hgb": pick_threshold(hgb, va, POS, NEG_TRAIN)}
    out += ["v2-recipe retrained (13 features) hidden-size search on validation: " + ", ".join(f"{h[0]}-{h[1]}: {v:.3f}" for h, v in sc2.items()) + f" -> {h2}.",
            "v3 (22 features) hidden-size search: " + ", ".join(f"{'-'.join(map(str, h))}: {v:.3f}" for h, v in sc3.items()) + f" -> {'-'.join(map(str, h3))}, 7 seeds averaged.", ""]
    systems = {"Rules": None, "v1 (exported)": (m_v1, thr_v1, True), "v2 (exported)": (m_v2, thr_v2, True),
               "v2-recipe retrained (13 f)": (m_v2r, thr["v2r"], True), "HGB (22 f)": (hgb, thr["hgb"], True),
               "v3 (22 f) no gate": (m_v3, thr["v3_nogate"], False), "v3 (22 f)": (m_v3, thr["v3"], True)}
    names = list(systems)

    def evaluate(d):
        res = {}
        for n, s in systems.items():
            res[n] = rates(d["rules"] if s is None else alerts(s[0], d, s[1], s[2]), d)
        return res
    R = {}
    titles = {"id": "1. In-distribution test", "shift": "2. SHIFTED test (weak sensor, noisy GPS)",
              "unseen": "3. UNSEEN-conditions test (harsher than any training range)"}
    for k, d in tests.items():
        R[k] = evaluate(d)
        rows = [[f + (" (CRASH)" if f in POS else " (ambiguous)" if f == data.AMBIGUOUS else "") + (" *new*" if f in data.NEW_KINDS else "")]
                + [pct(R[k][n][f]) for n in names] for f in KINDS]
        mr = [macro(R[k][n]) for n in names]
        rows.append(["**macro crash recall**"] + [f"**{pct(r[0])}**" for r in mr])
        rows.append(["**macro false-alarm** (non-crash, excl. ambiguous)"] + [f"**{pct(r[1])}**" for r in mr])
        out += [f"### {titles[k]}", "", tab(rows, ["Family"] + names)]

    # ---- what the new features contribute: permutation importance on validation (weighted log-loss increase)
    pv = va["has"] & (va["kind"] != data.AMBIGUOUS)
    Xv, yv, wv = va["X"][pv], va["y"][pv], weights(va["kind"])[pv]
    wv = wv / wv.sum()
    def wloss(X):
        p = np.clip(np.mean([mlp_p(x, X) for x in m_v3["members"]], axis=0), 1e-6, 1 - 1e-6)
        return float(-(wv * (yv * np.log(p) + (1 - yv) * np.log(1 - p))).sum())
    base_loss, rng = wloss(Xv), np.random.default_rng(0)
    imp = []
    for j, nme in enumerate(FEATURE_NAMES_V3):
        deltas = []
        for _ in range(3):
            Xp = Xv.copy()
            Xp[:, j] = rng.permutation(Xp[:, j])
            deltas.append(wloss(Xp) - base_loss)
        imp.append((float(np.mean(deltas)), nme, j >= 13))
    imp.sort(reverse=True)
    out += ["### 4. Which features matter (validation, permutation importance = rise in weighted log-loss when the feature is shuffled)", "",
            tab([[nme + (" *new*" if new else ""), f"{d:.3f}"] for d, nme, new in imp[:12]], ["Feature", "Loss increase"])]

    # ---- leave one family out: v2 recipe vs v3, tested on the in-distribution test set
    rows, lofo = [], {}
    fams = ["crash_low", "crash_slide", "crash_rollover", "speed_bump", "speed_bump_series", "curb_hit", "railway_crossing",
            "emergency_stop_jolt", "drop_walking", "rough_road"]
    te = tests["id"]
    for fam in fams:
        fp, fn = [k for k in POS if k != fam], [k for k in NEG_TRAIN if k != fam]
        res = {"Rules": float(te["rules"][te["kind"] == fam].mean())}
        for nm, nf, hid in (("v2-recipe (13 f)", 13, h2), ("v3 (22 f)", NF3, h3)):
            Xf, yf, wf = train_set(tr, nf, exclude=fam)
            m = sub_model(ensemble([fit_mlp(Xf, yf, wf, s, 400, hid) for s in (0, 1, 2)]), nf)
            res[nm] = float(alerts(m, te, pick_threshold(m, va, fp, fn))[te["kind"] == fam].mean())
        lofo[fam] = res
        rows.append([fam + (" (CRASH: want high)" if fam in POS else " (want ~0)")] + [pct(res[k]) for k in ("Rules", "v2-recipe (13 f)", "v3 (22 f)")])
    out += ["### 5. Leave-one-family-out (retrained WITHOUT that family; 3-member ensembles; in-distribution test)", "",
            tab(rows, ["Held-out family", "Rules", "v2 recipe (13 f)", "v3 (22 f)"])]

    # ---- adoption rule (same 8 criteria as v2)
    def criteria(M, lofo_key=None):
        mac = {k: (macro(R[k]["Rules"]), macro(R[k][M])) for k in R}
        c = [("in-distribution recall > rules", mac["id"][1][0] > mac["id"][0][0]),
             ("in-distribution false alarms <= rules + 1 pt", mac["id"][1][1] <= mac["id"][0][1] + 0.01),
             ("shifted recall >= rules", mac["shift"][1][0] >= mac["shift"][0][0]),
             ("shifted false alarms <= 5 %", mac["shift"][1][1] <= 0.05)]
        if lofo_key:
            neg = [lofo[f][lofo_key] for f in lofo if f not in POS]
            c += [("mean false alarm on UNSEEN non-crash families <= 5 %", float(np.mean(neg)) <= 0.05),
                  ("worst UNSEEN non-crash family <= 15 %", max(neg) <= 0.15)]
        c += [("unseen-conditions recall >= rules", mac["unseen"][1][0] >= mac["unseen"][0][0]),
              ("unseen-conditions false alarms <= 5 %", mac["unseen"][1][1] <= 0.05)]
        return mac, c
    mac3, c3 = criteria("v3 (22 f)", "v3 (22 f)")
    mac2, c2 = criteria("v2-recipe retrained (13 f)", "v2-recipe (13 f)")
    ok3, ok2 = all(c for _, c in c3), all(c for _, c in c2)
    out += ["### 6. Adoption rule (same 8 criteria as v2; applied to the 20-family data)", "",
            tab([[n, "PASS" if x else "FAIL", "PASS" if y else "FAIL"] for (n, x), (_, y) in zip(c2, c3)], ["Criterion", "v2 recipe (13 f)", "v3 (22 f)"]),
            "UNSEEN-conditions macro recall: v1 " + pct(macro(R["unseen"]["v1 (exported)"])[0]) + ", v2 " + pct(macro(R["unseen"]["v2 (exported)"])[0]) +
            ", v2-recipe retrained " + pct(mac2["unseen"][1][0]) + ", **v3 " + pct(mac3["unseen"][1][0]) + "**.", "",
            "**Verdict: " + ("v3 passes every synthetic criterion" if ok3 else "v3 FAILS at least one criterion") + "; v2 recipe " + ("passes" if ok2 else "fails") +
            ". Rules remain the app default regardless: all of this is simulated.**", ""]
    text = "\n".join(out)
    print(text)
    with open(os.path.join(ROOT, "ml", "RESULTS_v3.md"), "w") as f:
        f.write("# Learned crash classifier v3 - evaluation (SYNTHETIC data only)\n\nGenerated by `python -m ml.train_v3`. Simulated traces from stated assumptions (ml/data.py); "
                "not evidence of real-world accuracy.\n\n" + text + "\n")
    if not a.no_export and not q:
        model = {"version": 3, "cand_g": 3.0, "window_s": 4.0, "features": FEATURE_NAMES_V3, "mean": m_v3["mean"], "std": m_v3["std"],
                 "members": [{"layers": x["layers"]} for x in m_v3["members"]], "hidden": list(h3), "threshold": thr["v3"], "gate_moving_kmh": GATE_KMH,
                 "default_detector": "rules", "passes_synthetic_criteria": bool(ok3),
                 "trained_on": "SYNTHETIC traces only (ml/data.py); not validated on real crashes",
                 "test_macro": {k: {"rules_recall": round(mac3[k][0][0], 4), "recall": round(mac3[k][1][0], 4), "false_alarm": round(mac3[k][1][1], 4)} for k in mac3}}
        json.dump(model, open(os.path.join(ROOT, "static", "ml_model_v3.json"), "w"))
        print("exported static/ml_model_v3.json (threshold %.3f, %d members, hidden %s)" % (thr["v3"], len(m_v3["members"]), h3))


if __name__ == "__main__":
    main()
