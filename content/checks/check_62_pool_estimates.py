"""Check 62: Pool estimates across studies against statsmodels and scipy.

Pool estimates across studies pools each study's events out of its total on the logit scale with a random effect:
the between-study variance by Paule-Mandel or DerSimonian-Laird, the pooled interval by Hartung-Knapp or the normal
distribution, a prediction interval from three studies, I², Cochran's Q and its p, and, where a column groups the
studies, Cochran's Q between the groups.

The rules Fieldwork states, read here as the specification:

- Each study is log(e / (n - e)) with variance 1/e + 1/(n - e). A study with no events or all events has 0.5 added
  to its events and its non-events first.
- A study whose events exceed its total, or whose total is 0, is left out. A group of one study is not pooled.
- I² is max(0, (Q - df) / Q). The prediction interval uses t on k - 2 and the variance tau² + se², from three studies.
- The modified Hartung-Knapp scales the variance of the pooled logit by Q* / (k - 1), Q* being Q at the estimated tau²,
  floored at 1 so the interval is never narrower than the normal one (Knapp and Hartung 2003), and uses t on k - 1.
- Between groups: the groups' pooled logits, weighted by 1 / se², their Q on G - 1 degrees of freedom.

How each figure is recomputed, from the rows alone:

- **DerSimonian-Laird**, the pooled logit, its standard error and the Hartung-Knapp interval: statsmodels
  `combine_effects`, by other authors (`method_re="chi2"`). statsmodels gives the Hartung-Knapp scale unfloored
  (`scale_hksj_re`); the floor at 1 is applied here to its scale and standard error.
- **Paule-Mandel**: scipy's `brentq` finds the exact root of Q(tau²) = k - 1. statsmodels' `iterated` method is the
  same estimator but stops early, about 1e-6 away, so it is printed beside it and not used as the reference.
- **The prediction interval, I², Q's p and Q between groups**: written here from the formulas above, with scipy's t
  and chi-square.

Criteria, fixed before running: every figure within 1e-9 relative (1e-12 absolute near 0); the same studies left out
and corrected; the same groups pooled.

What this cannot establish: that the studies measure the same thing in comparable people, which is the reviewer's
judgement; and that the logit model is the right one. The binomial-normal model, which needs no 0.5, is the next step.

Design record: fieldwork/docs/experiments/245 (a review that pools HIV drug resistance).
"""
import json
import math
import pathlib
import platform
import sys
from datetime import datetime, timezone

import numpy as np
import scipy
from scipy import optimize, stats
import statsmodels
from statsmodels.stats.meta_analysis import combine_effects

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "pool-estimates-001.json"
RESULT = HERE.parent / "results" / "check-62-pool-estimates.json"
REL, ABS = 1e-9, 1e-12


def expit(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(ABS, REL * abs(b))


def logits(studies):
    y, v, corrected = [], [], []
    for s in studies:
        e, n = s["events"], s["total"]
        c = 0.5 if e == 0 or e == n else 0.0
        y.append(math.log((e + c) / (n - e + c)))
        v.append(1 / (e + c) + 1 / (n - e + c))
        corrected.append(c > 0)
    return np.array(y), np.array(v), corrected


def q_at(y, v, tau2):
    w = 1 / (v + tau2)
    mu = (w * y).sum() / w.sum()
    return float((w * (y - mu) ** 2).sum()), float(mu), float(w.sum()), w


def paule_mandel(y, v):
    k = len(y)
    if q_at(y, v, 0.0)[0] <= k - 1:
        return 0.0
    hi = 1.0
    while q_at(y, v, hi)[0] > k - 1:
        hi *= 2
    return optimize.brentq(lambda t: q_at(y, v, t)[0] - (k - 1), 0.0, hi, xtol=1e-15, rtol=1e-15, maxiter=500)


def reference_group(studies, options, level):
    y, v, corrected = logits(studies)
    k = len(y)
    alpha = 1 - level / 100
    q0, _, _, _ = q_at(y, v, 0.0)
    sm = combine_effects(y, v, method_re="chi2", use_t=True, alpha=alpha)
    sm_iterated = combine_effects(y, v, method_re="iterated", use_t=True, alpha=alpha)
    if options["estimator"] == "dersimonian-laird":
        tau2 = float(sm.tau2)
    elif options["estimator"] == "paule-mandel":
        tau2 = paule_mandel(y, v)
    else:
        raise ValueError(f"No reference for the estimator {options['estimator']!r}.")
    qstar, mu, sw, w = q_at(y, v, tau2)
    se = 1 / math.sqrt(sw)
    if options["estimator"] == "dersimonian-laird":
        # statsmodels' own figures, by other authors, wherever it gives them.
        frame = sm.summary_frame(alpha=alpha)
        assert close(float(frame.loc["random effect", "eff"]), mu)
        if options["hartungKnapp"]:
            # The MODIFIED Hartung-Knapp: statsmodels' own scale and standard error, the scale floored at 1 here, which
            # statsmodels does not do. Where its scale is 1 or more, its `random effect wls` row is the same interval.
            scale = max(1.0, float(sm.scale_hksj_re))
            t = stats.t.ppf(1 - alpha / 2, k - 1)
            half = t * float(sm.sd_eff_w_re) * math.sqrt(scale)
            lower, upper = mu - half, mu + half
            if float(sm.scale_hksj_re) >= 1:
                assert close(lower, float(frame.loc["random effect wls", "ci_low"]))
        else:
            normal = combine_effects(y, v, method_re="chi2", use_t=False, alpha=alpha).summary_frame(alpha=alpha)
            lower, upper = float(normal.loc["random effect", "ci_low"]), float(normal.loc["random effect", "ci_upp"])
    elif options["hartungKnapp"]:
        se_hk = se * math.sqrt(max(1.0, qstar / (k - 1)))
        t = stats.t.ppf(1 - alpha / 2, k - 1)
        lower, upper = mu - t * se_hk, mu + t * se_hk
    else:
        z = stats.norm.ppf(1 - alpha / 2)
        lower, upper = mu - z * se, mu + z * se
    if k >= 3:
        t2 = stats.t.ppf(1 - alpha / 2, k - 2)
        half = t2 * math.sqrt(tau2 + se * se)
        prediction = (expit(mu - half), expit(mu + half))
    else:
        prediction = (None, None)
    z = stats.norm.ppf(1 - alpha / 2)
    return {
        "proportion": expit(mu), "lower": expit(lower), "upper": expit(upper),
        "predictionLower": prediction[0], "predictionUpper": prediction[1],
        "tau2": tau2, "q": q0, "i2": max(0.0, (q0 - (k - 1)) / q0) if q0 > 0 else 0.0,
        "qp": float(stats.chi2.sf(q0, k - 1)), "logit": mu, "seRandom": se,
        "statsmodelsIteratedTau2": float(sm_iterated.tau2),
        "studies": [{"study": s["study"], "proportion": s["events"] / s["total"],
                     "lower": expit(y[i] - z * math.sqrt(v[i])), "upper": expit(y[i] + z * math.sqrt(v[i])),
                     "weight": float(w[i] / sw), "corrected": corrected[i]} for i, s in enumerate(studies)],
    }


def reference_case(case, level):
    o = case["options"]
    groups, excluded = {}, []
    for i, r in enumerate(case["records"]):
        study = str(r.get(o["studyField"]) or "").strip() or f"row {i + 1}"
        e, n = r.get(o["eventsField"]), r.get(o["totalField"])
        whole = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and float(x).is_integer() and x >= 0
        if not whole(e) or not whole(n) or n == 0 or e > n:
            excluded.append(study)
            continue
        g = (str(r.get(o["groupBy"]) or "").strip() or "(none)") if o.get("groupBy") else "all"
        groups.setdefault(g, []).append({"study": study, "events": int(e), "total": int(n)})
    pooled = {g: reference_group(s, o, level) for g, s in groups.items() if len(s) >= 2}
    unpooled = sorted((g, len(s)) for g, s in groups.items() if len(s) < 2)
    between = None
    if len(pooled) >= 2:
        mu = np.array([p["logit"] for p in pooled.values()])
        w = np.array([1 / p["seRandom"] ** 2 for p in pooled.values()])
        mean = (w * mu).sum() / w.sum()
        q = float((w * (mu - mean) ** 2).sum())
        between = {"q": q, "df": len(pooled) - 1, "p": float(stats.chi2.sf(q, len(pooled) - 1))}
    return {"groups": pooled, "excluded": sorted(excluded), "between": between, "unpooled": unpooled}


FIGURES = ["proportion", "lower", "upper", "predictionLower", "predictionUpper", "tau2", "q", "i2", "qp"]


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    level = fixture["declaredParameters"]["level"]
    cases = []
    inputs, outputs = fixture["input"]["cases"], fixture["output"]["cases"]
    # The same cases, in the same order: a case missing from the output is a divergence, not a shorter check.
    same_cases = [c["name"] for c in inputs] == [c["name"] for c in outputs]
    if not same_cases:
        cases.append({"name": "the cases", "figures": [{"what": "case names", "fieldwork": [c["name"] for c in outputs],
                      "reference": [c["name"] for c in inputs], "agrees": False}],
                      "statsmodelsIteratedTau2": {}, "agrees": False})
    for case, out in zip(inputs, outputs) if same_cases else []:
        ref = reference_case(case, level)
        figures = []
        unpooled = sorted((u["group"], u["studies"]) for u in out.get("unpooled", []))
        figures.append({"what": "groups not pooled, with their studies", "fieldwork": unpooled, "reference": ref["unpooled"],
                        "agrees": unpooled == ref["unpooled"]})
        if sorted(g["label"] for g in out["groups"]) != sorted(ref["groups"]):
            figures.append({"what": "groups pooled", "fieldwork": sorted(g["label"] for g in out["groups"]),
                            "reference": sorted(ref["groups"]), "agrees": False})
        if sorted(e["study"] for e in out["excluded"]) != ref["excluded"]:
            figures.append({"what": "studies left out", "fieldwork": sorted(e["study"] for e in out["excluded"]),
                            "reference": ref["excluded"], "agrees": False})
        for g in out["groups"]:
            r = ref["groups"].get(g["label"])
            if r is None:
                continue
            for name in FIGURES:
                figures.append({"what": f"{g['label']}: {name}", "fieldwork": g.get(name), "reference": r[name],
                                "agrees": close(g.get(name), r[name])})
            labels = ([s["study"] for s in g["studies"]], [s["study"] for s in r["studies"]])
            figures.append({"what": f"{g['label']}: the studies pooled", "fieldwork": labels[0], "reference": labels[1],
                            "agrees": labels[0] == labels[1]})
            if labels[0] != labels[1]:
                continue
            for fs, rs in zip(g["studies"], r["studies"], strict=True):
                for name in ["proportion", "lower", "upper", "weight"]:
                    figures.append({"what": f"{g['label']}: {fs['study']} {name}", "fieldwork": fs[name],
                                    "reference": rs[name], "agrees": close(fs[name], rs[name])})
                figures.append({"what": f"{g['label']}: {fs['study']} corrected", "fieldwork": fs["corrected"],
                                "reference": rs["corrected"], "agrees": fs["corrected"] == rs["corrected"]})
        if ref["between"] or out.get("between"):
            for name in ["q", "df", "p"]:
                a, b = (out.get("between") or {}).get(name), (ref["between"] or {}).get(name)
                figures.append({"what": f"between groups: {name}", "fieldwork": a, "reference": b, "agrees": close(a, b)})
        cases.append({"name": case["name"], "figures": figures,
                      "statsmodelsIteratedTau2": {g: r["statsmodelsIteratedTau2"] for g, r in ref["groups"].items()},
                      "agrees": all(f["agrees"] for f in figures)})
    return {
        "check": "62-pool-estimates",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "statsmodels": statsmodels.__version__,
                        "scipy": scipy.__version__, "numpy": np.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"figures": f"within {REL} relative ({ABS} absolute near 0) of statsmodels and scipy",
                      "studies": "the same studies left out and corrected, the same groups pooled"},
        "cases": cases,
        "notEstablished": ["That the method is right. Agreement means Fieldwork and statsmodels give the same numbers on these "
                           "cases; where both share a method's flaw, they agree on it, as they did on the unfloored Hartung-Knapp.",
                           "That the interval covers the true proportion at its stated rate. Coverage is a property of the method, "
                           "measured by simulation, which this check does not run; with few or sparse studies the logit model is "
                           "known to be biased (Lin and Chu 2020).",
                           "That the studies measure the same thing in comparable people: the reviewer's judgement.",
                           "That the logit model is the right one. The binomial-normal model, which needs no 0.5, is the next step.",
                           "Paule-Mandel against a second implementation's exact root: statsmodels' iterated estimate stops early, "
                           "so the reference is scipy's root of the estimating equation, written here.",
                           "The floor of the modified Hartung-Knapp against a second implementation: statsmodels does not floor "
                           "the scale, so max(1, scale) is applied here to statsmodels' own figures."],
        "agrees": all(c["agrees"] for c in cases),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        bad = [f for f in c["figures"] if not f["agrees"]]
        print(f"  {c['name']:60} {len(c['figures']) - len(bad)}/{len(c['figures'])}")
        for g, tau2 in c.get("statsmodelsIteratedTau2", {}).items():
            print(f"      {g}: statsmodels iterated tau² {tau2:.10g}")
        for f in bad[:10]:
            print("    DIVERGES", f)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
