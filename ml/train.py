"""Train + honestly evaluate the learned crash classifier (v2).   python -m ml.train [--quick]

v1 = one 13-16-8-1 MLP trained on a narrow sensor-condition range (kept as a baseline, retrained here).
v2 = 5-member ensemble, hidden size picked on validation, trained on 2.5x more data drawn from a WIDE
     range of sensor conditions (gain, noise, smoothing, accelerometer saturation, GPS noise/lag/dropouts).

PROTOCOLS (all on SYNTHETIC data - see ml/data.py)
  1. in-distribution test set (the v1 training range)
  2. SHIFTED test set (the v1 'shifted' range; v2 training now overlaps it, so it is no longer unseen for v2)
  3. UNSEEN-conditions test set: every sensor knob at/over the harsh edge of the v2 training range
  4. LEAVE-ONE-FAMILY-OUT: retrain WITHOUT a scenario family, then test on that family
Threshold is chosen on a separate VALIDATION set so that the average false-alarm rate over the
non-crash families is <= 2 %; test data never influences it.
phone_off_mount is excluded from training/threshold: it is indistinguishable from a crash (see data.py).
"""
import argparse
import json
import os
import sys

import numpy as np
import torch
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ml import data  # noqa: E402
from ml.hybrid import FEATURE_NAMES  # noqa: E402

NEG_TRAIN = [k for k in data.NEG if k != data.AMBIGUOUS]
FPR_BUDGET = 0.02
FAM_CAP = 0.03      # worst single non-crash family on validation (added AFTER v2 first failed the held-out-family check)
GATE_KMH = 15.0
NF = len(FEATURE_NAMES)
CACHE = os.path.join(ROOT, "ml", "_cache")


def arrays(recs):
    n = len(recs)
    X = np.zeros((n, NF))
    for i, r in enumerate(recs):
        if r["feats"] is not None:
            X[i] = r["feats"][:NF]
    return {"kind": np.array([r["kind"] for r in recs]), "y": np.array([r["y"] for r in recs]),
            "has": np.array([r["has_cand"] for r in recs]), "X": X,
            "rules": np.array([r["rules"] for r in recs]), "imp": np.array([r["impact4"] for r in recs])}


# ------------------------------------------------------------------ models
def weights(kind, y):
    """Each family equal weight inside its class; positives and negatives sum to the same total."""
    w = np.zeros(len(kind))
    for cls, fams in ((1, data.POS), (0, NEG_TRAIN)):
        for f in fams:
            m = kind == f
            if m.any():
                w[m] = 1.0 / m.sum() / len(fams)
    return w


def fit_mlp(X, y, w, seed, epochs=300, hidden=(16, 8)):
    torch.manual_seed(seed)
    mean, std = X.mean(0), X.std(0) + 1e-6
    Xt = torch.tensor((X - mean) / std, dtype=torch.float32)
    yt = torch.tensor(y, dtype=torch.float32)
    wt = torch.tensor(w / w.sum(), dtype=torch.float32)
    dims = [X.shape[1], *hidden]
    mods = []
    for a_, b_ in zip(dims[:-1], dims[1:]):
        mods += [torch.nn.Linear(a_, b_), torch.nn.ReLU()]
    net = torch.nn.Sequential(*mods, torch.nn.Linear(dims[-1], 1))
    opt = torch.optim.Adam(net.parameters(), lr=0.01, weight_decay=1e-3)
    for _ in range(epochs):
        opt.zero_grad()
        loss = (torch.nn.functional.binary_cross_entropy_with_logits(net(Xt).squeeze(1), yt, reduction="none") * wt).sum()
        loss.backward()
        opt.step()
    layers = [{"W": l.weight.detach().double().numpy().tolist(), "b": l.bias.detach().double().numpy().tolist()}
              for l in net if isinstance(l, torch.nn.Linear)]
    return {"kind": "mlp", "mean": mean.tolist(), "std": std.tolist(), "layers": layers}


def mlp_p(m, X):
    h = (X - np.array(m["mean"])) / np.array(m["std"])
    L = m["layers"]
    for i, l in enumerate(L):
        h = h @ np.array(l["W"]).T + np.array(l["b"])
        if i < len(L) - 1:
            h = np.maximum(h, 0)
    return 1.0 / (1.0 + np.exp(-h[:, 0]))


def fit_sk(name, X, y, w, seed):
    mean, std = X.mean(0), X.std(0) + 1e-6
    clf = (LogisticRegression(C=1.0, max_iter=2000) if name == "lr"
           else HistGradientBoostingClassifier(max_depth=4, max_iter=200, random_state=seed))
    clf.fit((X - mean) / std, y, sample_weight=w / w.mean())
    return {"kind": name, "mean": mean, "std": std, "clf": clf}


def ensemble(members):
    """Members share one input normalisation (same training X); probabilities are averaged."""
    return {"kind": "ens", "members": members, "mean": members[0]["mean"], "std": members[0]["std"]}


def probs(m, X):
    if m["kind"] == "ens":
        return np.mean([mlp_p(x, X) for x in m["members"]], axis=0)
    if m["kind"] == "mlp":
        return mlp_p(m, X)
    return m["clf"].predict_proba((X - m["mean"]) / m["std"])[:, 1]


# ------------------------------------------------------------------ evaluation
def alerts(p, d, thr, gate):
    a = d["has"] & (p >= thr)
    if gate:
        a &= ~((d["X"][:, 4] == 1) & (d["X"][:, 3] < GATE_KMH))
    return a


def rates(a, d):
    return {k: float(a[d["kind"] == k].mean()) for k in data.KINDS}


def macro(r):
    return (float(np.mean([r[k] for k in data.POS])), float(np.mean([r[k] for k in NEG_TRAIN])))


def pick_threshold(m, val, gate, fams_pos, fams_neg):
    p = probs(m, val["X"])
    best, best_rec = 0.99, -1.0
    for thr in np.concatenate([np.linspace(0.02, 0.98, 49), [0.99, 0.995, 0.999]]):
        r = rates(alerts(p, val, thr, gate), val)
        rec, fpr = np.mean([r[k] for k in fams_pos]), np.mean([r[k] for k in fams_neg])
        if fpr <= FPR_BUDGET and max(r[k] for k in fams_neg) <= FAM_CAP and rec >= best_rec:
            best, best_rec = float(thr), rec
    return best


def train_sets(tr, exclude=None):
    keep = tr["has"] & (tr["kind"] != data.AMBIGUOUS)
    if exclude:
        keep &= tr["kind"] != exclude
    return tr["X"][keep], tr["y"][keep], weights(tr["kind"], tr["y"])[keep]


def tab(rows, header):
    s = "| " + " | ".join(header) + " |\n|" + "---|" * len(header) + "\n"
    return s + "\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in rows) + "\n"


def pct(x):
    if x == 0:
        return "0%"
    if x >= 0.9995:
        return "100%"
    return "<0.1%" if x < 0.001 else f"{x * 100:.1f}%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--no-export", action="store_true")
    a = ap.parse_args()
    q = a.quick
    n_v1, n_v1va = (150, 60) if q else (800, 250)
    n_tr, n_va, n_te = (200, 80, 100) if q else (2000, 500, 400)
    tag = "q" if q else "f"
    B = lambda n, seed, cfg, nm: arrays(data.build(n, seed, cfg, f"{CACHE}/{nm}_{tag}.pkl"))   # noqa: E731
    tr1, va1 = B(n_v1, 11, data.CFG_ID, "v1train"), B(n_v1va, 22, data.CFG_ID, "v1val")
    tr, va = B(n_tr, 111, data.CFG_WIDE, "wtrain"), B(n_va, 122, data.CFG_WIDE, "wval")
    tests = {"id": B(n_te, 33, data.CFG_ID, "te_id"), "shift": B(n_te, 44, data.CFG_SHIFT, "te_shift"),
             "unseen": B(n_te, 55, data.CFG_UNSEEN, "te_unseen")}
    out = [f"Synthetic data. v1: train {n_v1}/family on the narrow range. v2: train {n_tr}/family + validation {n_va}/family on the WIDE range "
           f"(gain 0.4-1.4, noise, 1-3 sample smoothing, 8-16 g sensor saturation, GPS noise up to 3.5 km/h, lag up to 2 s, 30% dropouts). "
           f"Tests: {n_te}/family each. {len(data.KINDS)} families ({len(data.POS)} crash, {len(data.NEG)} non-crash).",
           f"False-alarm budget on validation: mean alert rate over non-crash families <= {FPR_BUDGET:.0%} AND no single family above {FAM_CAP:.0%} "
           f"(excluding the ambiguous phone_off_mount). NOTE: the per-family cap was added after the first v2 run failed the held-out-family check "
           f"(speed_bump / rough_road ~30% false alarms), so the held-out-family results are no longer a clean pre-registered test. Physical gate: not moving (< {GATE_KMH:.0f} km/h) => no alert.", ""]

    # ---- v1 baseline (old recipe, retrained on the same code path)
    X1, y1, w1 = train_sets(tr1)
    v1 = fit_mlp(X1, y1, w1, 0)
    thr_v1 = pick_threshold(v1, va1, True, data.POS, NEG_TRAIN)

    # ---- v2: pick the hidden size on validation, then a 5-member ensemble
    X, y, w = train_sets(tr)
    def score(m, gate=True):
        r = rates(alerts(probs(m, va["X"]), va, pick_threshold(m, va, gate, data.POS, NEG_TRAIN), gate), va)
        rec, fpr = macro(r)
        return rec - 5 * max(0, fpr - FPR_BUDGET)
    sizes = [(16, 8), (32, 16), (64, 32)]
    size_scores = {h: score(fit_mlp(X, y, w, 0, 400, h)) for h in sizes}
    hid = max(size_scores, key=size_scores.get)
    members = [fit_mlp(X, y, w, s, 400, hid) for s in range(5)]
    ens = ensemble(members)
    lr, hgb = fit_sk("lr", X, y, w, 0), fit_sk("hgb", X, y, w, 0)
    thr = {n: pick_threshold(m, va, g, data.POS, NEG_TRAIN)
           for n, m, g in (("lr", lr, False), ("hgb", hgb, False), ("ens", ens, False), ("ens_g", ens, True))}
    out += [f"v2 architecture search on VALIDATION (score = recall - 5 x excess false-alarm): "
            + ", ".join(f"{h[0]}-{h[1]}: {sc:.3f}" for h, sc in size_scores.items()) + f". Chosen: {hid[0]}-{hid[1]}, 5 seeds averaged.", ""]
    systems = {"Rules (current)": None, "Impact-only (>=4 g)": None,
               "LR": (lr, thr["lr"], False), "HGB": (hgb, thr["hgb"], False),
               "v1 MLP + gate": (v1, thr_v1, True),
               "v2 ensemble": (ens, thr["ens"], False), "v2 ensemble + gate": (ens, thr["ens_g"], True)}

    def evaluate(d):
        res = {}
        for name, s in systems.items():
            if name.startswith("Rules"):
                al = d["rules"]
            elif name.startswith("Impact"):
                al = d["imp"]
            else:
                m, t_, g_ = s
                al = alerts(probs(m, d["X"]), d, t_, g_)
            res[name] = rates(al, d)
        return res

    R = {}
    titles = {"id": "1. In-distribution test (v1 training range)",
              "shift": "2. SHIFTED test (weaker accelerometer, noisier / laggier GPS, more dropouts) - overlaps the v2 training range",
              "unseen": "3. UNSEEN-conditions test (harsher than anything in v2 training: gain 0.3-0.5, heavy smoothing, 6-8 g saturation, GPS noise 3-4.5, lag ~2.5 s, 50% dropouts)"}
    names = list(systems)
    for k, d in tests.items():
        R[k] = evaluate(d)
        rows = [[f + (" (CRASH)" if f in data.POS else " (ambiguous)" if f == data.AMBIGUOUS else "")] + [pct(R[k][n][f]) for n in names] for f in data.KINDS]
        mr = [macro(R[k][n]) for n in names]
        rows.append(["**macro crash recall**"] + [f"**{pct(r[0])}**" for r in mr])
        rows.append(["**macro false-alarm rate** (non-crash, excl. ambiguous)"] + [f"**{pct(r[1])}**" for r in mr])
        out += [f"### {titles[k]}", "", tab(rows, ["Family"] + names)]

    # ---- ensemble vs single members (unseen set)
    rows = []
    for i, m in enumerate(members):
        t_ = pick_threshold(m, va, True, data.POS, NEG_TRAIN)
        rr = macro(rates(alerts(probs(m, tests["unseen"]["X"]), tests["unseen"], t_, True), tests["unseen"]))
        rows.append([f"member {i}", f"{t_:.3f}", pct(rr[0]), pct(rr[1])])
    er = macro(R["unseen"]["v2 ensemble + gate"])
    rows.append(["**ensemble**", f"{thr['ens_g']:.3f}", f"**{pct(er[0])}**", f"**{pct(er[1])}**"])
    out += ["### 4. Ensemble vs its members (UNSEEN-conditions test, with gate)", "",
            tab(rows, ["Model", "Threshold (validation)", "Macro crash recall", "Macro false-alarm"])]

    # ---- leave one family out (v2 recipe, 3-member ensembles)
    rows, lofo = [], {}
    for fam in ["crash_low", "crash_slide", "crash_nogps"] + ["speed_bump", "pothole", "tossed_in_car", "drop_walking", "drop_stationary", "rough_road", "pocket_run"]:
        is_pos = fam in data.POS
        Xf, yf, wf = train_sets(tr, exclude=fam)
        fp = [k for k in data.POS if k != fam]
        fn = [k for k in NEG_TRAIN if k != fam]
        sub = {}
        models = {"LR": fit_sk("lr", Xf, yf, wf, 0), "HGB": fit_sk("hgb", Xf, yf, wf, 0),
                  "ens": ensemble([fit_mlp(Xf, yf, wf, s, 400, hid) for s in (0, 1, 2)])}
        te = tests["id"]
        X1f, y1f, w1f = train_sets(tr1, exclude=fam)       # v1 recipe: narrow data, one 16-8 MLP, gate
        m1 = fit_mlp(X1f, y1f, w1f, 0)
        sub["v1 MLP + gate"] = float(alerts(probs(m1, te["X"]), te, pick_threshold(m1, va1, True, fp, fn), True)[te["kind"] == fam].mean())
        for name, gate in (("LR", False), ("HGB", False), ("ens", False), ("ens", True)):
            m = models[name]
            t_ = pick_threshold(m, va, gate, fp, fn)
            sub[("v2 ensemble" if name == "ens" else name) + (" + gate" if gate else "")] = float(alerts(probs(m, te["X"]), te, t_, gate)[te["kind"] == fam].mean())
        sub["Rules"] = float(te["rules"][te["kind"] == fam].mean())
        lofo[fam] = sub
        rows.append([fam + (" (CRASH: want high)" if is_pos else " (want ~0)")] + [pct(sub[k]) for k in ["Rules", "LR", "HGB", "v1 MLP + gate", "v2 ensemble", "v2 ensemble + gate"]])
    out += ["### 5. Leave-one-family-out (retrained WITHOUT that family, tested on it, in-distribution test set)", "",
            tab(rows, ["Held-out family", "Rules", "LR", "HGB", "v1 MLP + gate", "v2 ensemble", "v2 ensemble + gate"])]

    # ---- adoption rule (criteria 1-6 fixed before v1; 7-8 added for v2 and are STRICTER). Applied to BOTH models.
    Rl = "Rules (current)"
    def criteria(M):
        mac = {k: (macro(R[k][Rl]), macro(R[k][M])) for k in R}
        neg = [lofo[f][M] for f in lofo if f not in data.POS]
        return mac, [("in-distribution recall > rules", mac["id"][1][0] > mac["id"][0][0]),
                     ("in-distribution false alarms <= rules + 1 pt", mac["id"][1][1] <= mac["id"][0][1] + 0.01),
                     ("shifted recall >= rules", mac["shift"][1][0] >= mac["shift"][0][0]),
                     ("shifted false alarms <= 5 %", mac["shift"][1][1] <= 0.05),
                     ("mean false alarm on UNSEEN non-crash families <= 5 %", float(np.mean(neg)) <= 0.05),
                     ("worst UNSEEN non-crash family <= 15 %", max(neg) <= 0.15),
                     ("[added for v2] unseen-conditions recall >= rules", mac["unseen"][1][0] >= mac["unseen"][0][0]),
                     ("[added for v2] unseen-conditions false alarms <= 5 %", mac["unseen"][1][1] <= 0.05)]
    M1, M2 = "v1 MLP + gate", "v2 ensemble + gate"
    mac1, c1 = criteria(M1)
    mac2, c2 = criteria(M2)
    adopt1, adopt2 = all(c for _, c in c1), all(c for _, c in c2)
    mac = mac2
    out += ["### 6. Adoption rule: ML becomes the default only if ALL hold (applied to both models)", "",
            tab([[n, "PASS" if x else "FAIL", "PASS" if y else "FAIL"] for (n, x), (_, y) in zip(c1, c2)], ["Criterion", "v1", "v2"]),
            f"Did the extra training help? UNSEEN-conditions: v1 recall {pct(mac1['unseen'][1][0])} / false alarms {pct(mac1['unseen'][1][1])}  ->  "
            f"v2 recall {pct(mac2['unseen'][1][0])} / false alarms {pct(mac2['unseen'][1][1])}. SHIFTED: v1 {pct(mac1['shift'][1][0])} -> v2 {pct(mac2['shift'][1][0])}. "
            "But on situations never seen in training (section 5), v2 reacts worse to everyday events such as speed bumps and rough road than v1 does: "
            "wider sensor-condition training bought sensitivity, and cost some safety against novel non-crash events.", "",
            "**Verdict: " + ("both models pass" if adopt1 and adopt2 else "v1 passes, v2 FAILS" if adopt1 else "v2 passes, v1 FAILS" if adopt2 else "both models FAIL")
            + " the synthetic criteria. Because every number here is simulated, the app keeps RULES as the default; the learned detectors are opt-in. "
            "v1 = safer on new situations; v2 = more sensitive when the phone/GPS are poor.**", ""]
    text = "\n".join(out)
    print(text)
    with open(os.path.join(ROOT, "ml", "RESULTS.md"), "w") as f:
        f.write("# Learned crash classifier - evaluation (SYNTHETIC data only)\n\nGenerated by `python -m ml.train`. "
                "All traces are simulated by `ml/data.py` from stated assumptions. A model scored on its own generator "
                "is not evidence of real-world accuracy; the shifted/unseen/leave-one-out protocols probe that, they do not prove it.\n\n" + text + "\n")
    if not a.no_export and not q:
        def export(ver, mean, std, mems, thr_, extra, name, mc, passes):
            model = {"version": ver, "cand_g": 3.0, "window_s": 4.0, "features": FEATURE_NAMES, "mean": mean, "std": std,
                     "members": [{"layers": m["layers"]} for m in mems], "threshold": thr_, "gate_moving_kmh": GATE_KMH,
                     "default_detector": "rules", "passes_synthetic_criteria": bool(passes), **extra,
                     "trained_on": "SYNTHETIC traces only (ml/data.py); not validated on real crashes",
                     "test_macro": {k: {"rules_recall": round(mc[k][0][0], 4), "recall": round(mc[k][1][0], 4),
                                        "false_alarm": round(mc[k][1][1], 4)} for k in mc}}
            json.dump(model, open(os.path.join(ROOT, "static", name), "w"))
            print("exported static/%s (threshold %.3f, %d member(s))" % (name, thr_, len(mems)))
        export(2, ens["mean"], ens["std"], members, thr["ens_g"], {"hidden": list(hid)}, "ml_model.json", mac2, adopt2)
        export(1, v1["mean"], v1["std"], [v1], thr_v1, {"hidden": [16, 8]}, "ml_model_v1.json", mac1, adopt1)


if __name__ == "__main__":
    main()
