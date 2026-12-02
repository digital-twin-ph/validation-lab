"""Check 58: Two-by-two's strata and matched pairs against statsmodels, scipy, and Greenland and Robins' formula.

Two-by-two 0.9.0 stratifies by a third column and reads matched pairs (Fieldwork experiment 237, steps 2 and 3). Here
each stratum's four cells are counted again from the fixture's rows, and the figures across them recomputed:

- The Mantel-Haenszel odds ratio and its interval (Robins, Breslow and Greenland), the Mantel-Haenszel risk ratio, the
  Mantel-Haenszel chi-square uncorrected and corrected, and Breslow-Day's test with and without Tarone's correction:
  statsmodels' `StratifiedTable`.
- **The Mantel-Haenszel risk ratio's interval**, which statsmodels does not compute: written here from Greenland and
  Robins (1985), the variance of the log ratio as

      sum_i (n1_i n0_i m1_i - a_i c_i N_i) / N_i^2
      ---------------------------------------------------
      (sum_i a_i n0_i / N_i) (sum_i c_i n1_i / N_i)

  with n1 = a + b, n0 = c + d, m1 = a + c and N the stratum's total. Written from the paper, not from Fieldwork's code,
  so it catches a slip in Fieldwork's arithmetic; a misreading of the paper both sides share it cannot catch.
- The matched odds ratio's exact interval: scipy's beta distribution on the case-only pairs among the discordant ones
  (Clopper and Pearson), turned into an odds; McNemar's tests and the exact p: statsmodels' `mcnemar`; the mid-P p:
  scipy's binomial distribution.

Criteria, fixed before running:

1. **The cells**: each stratum's, and the pairs', counted here equal Fieldwork's exactly. The figures across strata are
   recomputed over the strata with someone in each group; Breslow-Day over those that also hold a case and a non-case.
2. **Each estimate, bound, statistic and p** within 1e-9 relative.
3. **The risk ratio's interval** within 1e-9 relative of the formula written here.
4. **A third opinion, where R and epiR are installed:** epiR's `epi.2by2`, by other authors, for the Mantel-Haenszel risk
   ratio and its interval, within 1e-6 relative. Not run in the browser, where there is no R; the result says which.

What this cannot establish: a misreading of Greenland and Robins shared by both sides; that the strata named are the
right ones to adjust for, which is the practitioner's judgement.

Design record: fieldwork/docs/experiments/237-tests-inside-two-by-two.md
"""
import json
import math
import pathlib
import platform
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import scipy
import statsmodels
from scipy.stats import beta, binom, norm
from statsmodels.stats.contingency_tables import StratifiedTable, mcnemar

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "two-by-two-strata-001.json"
RESULT = HERE.parent / "results" / "check-58-two-by-two-strata.json"
REL = 1e-9


def near(a, b):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= REL * max(1.0, abs(b))


def greenland_robins(tables, level):
    """The Mantel-Haenszel risk ratio and its interval, from Greenland and Robins (1985)."""
    num = den = var_num = 0.0
    for a, b, c, d in tables:
        n1, n0, m1, n = a + b, c + d, a + c, a + b + c + d
        if n == 0:
            continue
        num += a * n0 / n
        den += c * n1 / n
        var_num += (n1 * n0 * m1 - a * c * n) / n ** 2
    rr = num / den
    se = math.sqrt(var_num / (num * den))
    z = norm.ppf(1 - (1 - level) / 2)
    return rr, rr * math.exp(-z * se), rr * math.exp(z * se)


def epir(tables):
    """epiR's Mantel-Haenszel risk ratio and interval for these strata, or None where R or epiR is not installed."""
    import shutil
    import subprocess
    if sys.platform == "emscripten" or not shutil.which("Rscript"):
        return None
    try:
        out = subprocess.run(["Rscript", str(HERE / "epir_mh.R")], input="\n".join(",".join(str(v) for v in t) for t in tables),
                             capture_output=True, text=True, timeout=120)
        est, lo, hi, version = out.stdout.split()[:4]
        return {"value": float(est), "lower": float(lo), "upper": float(hi), "epiR": version}
    except Exception:
        return None


def stratum_cells(rows, case):
    """Each stratum's a, b, c, d, counted here from the rows: one per row in a line list, the row's value otherwise."""
    d = case["declared"]
    cells = defaultdict(lambda: [0, 0, 0, 0])
    for row in rows:
        k = row["key"]
        s = str(k.get(d["stratumColumn"], "")).strip()
        e, o = k.get(d["exposureColumn"]), k.get(d["outcomeColumn"])
        if not s or e not in (d["exposed"], d["unexposed"]) or o not in (d["caseValue"], d["nonCaseValue"]):
            continue
        i = (0 if e == d["exposed"] else 2) + (0 if o == d["caseValue"] else 1)
        cells[s][i] += 1 if d.get("rowsAreSubjects") else row["value"]
    return {s: tuple(v) for s, v in cells.items()}


def pairs_of(rows, d):
    sets = defaultdict(list)
    for row in rows:
        s = str(row["key"].get(d["matchColumn"], "")).strip()
        if s:
            sets[s].append(row["key"])
    both = case_only = control_only = neither = 0
    for members in sets.values():
        e = [str(m.get(d["exposureColumn"], "")).strip() for m in members]
        o = [str(m.get(d["outcomeColumn"], "")).strip() for m in members]
        if any(not v for v in e + o) or any(v not in (d["exposed"], d["unexposed"]) for v in e) \
                or any(v not in (d["caseValue"], d["nonCaseValue"]) for v in o):
            continue
        if o.count(d["caseValue"]) != 1 or len(o) != 2:
            continue
        ce = e[o.index(d["caseValue"])] == d["exposed"]
        ke = e[o.index(d["nonCaseValue"])] == d["exposed"]
        both += ce and ke
        case_only += ce and not ke
        control_only += ke and not ce
        neither += not ce and not ke
    return {"both": both, "caseOnly": case_only, "controlOnly": control_only, "neither": neither}


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    divergences, cases = [], []
    for case in fixture["output"]["cases"]:
        rows = fixture["input"][case["name"]]
        out, level = case["fieldwork"], case["declared"]["level"] / 100
        got, want = {}, {}
        if case["kind"] == "strata":
            cells = stratum_cells(rows, case)
            same_cells = {s["value"]: tuple(s["cells"]) for s in out["strata"]} == cells
            if not same_cells:
                divergences.append({"case": case["name"], "what": "strata cells", "fieldwork": out["strata"], "counted": cells})
            # WHICH STRATA EACH FIGURE READS. The Mantel-Haenszel figures, every stratum with someone in each group: one
            # where everyone is a case still counts in the risk ratio (Copilot's review of PR #16, which this check
            # first missed by setting such strata aside too). Breslow-Day, only those also holding a case and a
            # non-case. statsmodels sets neither aside and returns no number where a stratum has one subject.
            groups = [t for t in cells.values() if t[0] + t[1] and t[2] + t[3]]
            holding = [t for t in groups if t[0] + t[2] and t[1] + t[3]]
            t = StratifiedTable([np.array([[a, b], [c, d]], dtype=float) for a, b, c, d in groups])
            th = StratifiedTable([np.array([[a, b], [c, d]], dtype=float) for a, b, c, d in holding])
            lo, hi = t.oddsratio_pooled_confint(alpha=1 - level)
            rr, rr_lo, rr_hi = greenland_robins(groups, level)
            third = epir(groups)
            if third is not None:
                fw = next(e for e in out["estimates"] if e["name"] == "risk ratio, Mantel-Haenszel")
                ok3 = all(abs(x - y) <= 1e-6 * abs(y) for x, y in zip([fw["value"], fw["lower"], fw["upper"]], [third["value"], third["lower"], third["upper"]]))
                third["agrees"] = ok3
                if not ok3:
                    divergences.append({"case": case["name"], "what": "risk ratio, Mantel-Haenszel, against epiR", "fieldwork": [fw["value"], fw["lower"], fw["upper"]], "epiR": third})
            case_third = third
            u, k = t.test_null_odds(correction=False), t.test_null_odds(correction=True)
            bd, bdt = th.test_equal_odds(adjust=False), th.test_equal_odds(adjust=True)
            want = {"odds ratio, Mantel-Haenszel": [t.oddsratio_pooled, lo, hi],
                    "risk ratio, Mantel-Haenszel": [rr, rr_lo, rr_hi],
                    "statsmodels risk ratio": [t.riskratio_pooled],
                    "chi-square, Mantel-Haenszel, across strata": [u.statistic, u.pvalue],
                    "chi-square, Mantel-Haenszel, across strata, corrected": [k.statistic, k.pvalue],
                    # BRESLOW-DAY COMPARES STRATA: with fewer than two holding a comparison there is nothing to compare,
                    # and no value is expected (statsmodels returns 0 with no p value there).
                    "Breslow-Day, odds ratios alike across strata": [bd.statistic, bd.pvalue] if len(holding) > 1 else [None, None],
                    "Breslow-Day-Tarone, odds ratios alike across strata": [bdt.statistic, bdt.pvalue] if len(holding) > 1 else [None, None]}
            got = {**{e["name"]: [e["value"], e["lower"], e["upper"]] for e in out["estimates"]},
                   "statsmodels risk ratio": [next(e["value"] for e in out["estimates"] if e["name"] == "risk ratio, Mantel-Haenszel")],
                   **{t_["name"]: [t_["statistic"], t_["twoTailed"]] for t_ in out["tests"]}}
        else:
            case_third = None
            pairs = pairs_of(rows, case["declared"])
            if pairs != out["pairs"]:
                divergences.append({"case": case["name"], "what": "pairs", "fieldwork": out["pairs"], "counted": pairs})
            b, c = pairs["caseOnly"], pairs["controlOnly"]
            n = b + c
            table = [[pairs["both"], b], [c, pairs["neither"]]]
            u, k, e = mcnemar(table, exact=False, correction=False), mcnemar(table, exact=False, correction=True), mcnemar(table, exact=True)
            plo, phi = beta.ppf(0.025, b, n - b + 1), beta.ppf(0.975, b + 1, n - b)
            mid = 2 * min(binom.cdf(b - 1, n, 0.5) + 0.5 * binom.pmf(b, n, 0.5), binom.sf(b, n, 0.5) + 0.5 * binom.pmf(b, n, 0.5))
            want = {"odds ratio, matched pairs": [b / c, plo / (1 - plo), phi / (1 - phi)],
                    "McNemar, uncorrected": [u.statistic, u.pvalue], "McNemar, corrected": [k.statistic, k.pvalue],
                    "exact, matched pairs": [None, e.pvalue], "mid-P exact, matched pairs": [None, mid]}
            got = {**{x["name"]: [x["value"], x["lower"], x["upper"]] for x in out["estimates"]},
                   **{x["name"]: [x["statistic"], x["twoTailed"]] for x in out["tests"]}}
        figures = []
        for name, values in want.items():
            mine = got.get(name)
            ok = mine is not None and len(mine) == len(values) and all(near(m, float(v) if v is not None else None) for m, v in zip(mine, values))
            figures.append({"name": name, "fieldwork": mine, "independent": [None if v is None else float(v) for v in values], "agrees": ok})
            if not ok:
                divergences.append({"case": case["name"], "what": name, "fieldwork": mine, "independent": figures[-1]["independent"]})
        cases.append({"name": case["name"], "kind": case["kind"], "figures": figures,
                      **({"epiR": case_third if case_third is not None else "not available"} if case["kind"] == "strata" else {})})
    return {
        "check": "58-two-by-two-strata",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "scipy": scipy.__version__, "statsmodels": statsmodels.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"cells": "each stratum's cells and the pairs, counted here, equal exactly",
                      "figures": f"each estimate, bound, statistic and p within {REL} relative of statsmodels and scipy",
                      "riskRatioInterval": f"within {REL} relative of Greenland and Robins (1985), written here"},
        "cases": cases,
        "divergences": divergences,
        "notEstablished": [
            "A misreading of Greenland and Robins shared by Fieldwork and the formula written here.",
            "That the strata named are the right ones to adjust for: the practitioner's judgement.",
        ],
        "agrees": not divergences,
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        print(f"  {c['name']:40} {sum(f['agrees'] for f in c['figures'])}/{len(c['figures'])}")
    for d in report["divergences"][:10]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
