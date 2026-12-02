"""Check 55: Two-by-two's tests and its conditional odds ratio against scipy and statsmodels.

Two-by-two 0.9.0 reports, under its estimates, the tests a field epidemiologist reads beside a two-by-two, and 0.10.0
the conditional maximum-likelihood odds ratio with its Fisher and mid-P exact intervals (Fieldwork experiment 237).
Their arithmetic is the Fieldwork kernel's, synthesized from another program's public code. Here each is recomputed
from the four cells alone by separate implementations by separate authors:

- Pearson's chi-square and Yates' corrected chi-square: `scipy.stats.chi2_contingency`, `correction=False` and `True`.
- The Mantel-Haenszel chi-square of one table: `statsmodels` `StratifiedTable([table]).test_null_odds(correction=False)`.
- Fisher's exact test: `scipy.stats.fisher_exact`, two-sided, and one-tailed as the smaller of `less` and `greater`.
- The mid-P exact test, one-tailed: from `scipy.stats.hypergeom`, the smaller tail with half the observed table's
  probability, written here.
- The conditional MLE and its Fisher exact interval: `scipy.stats.contingency.odds_ratio(kind='conditional')`.
- The mid-P exact interval: solved here with `scipy.stats.nchypergeom_fisher` and `brentq`, the odds ratios at which
  each mid-P tail equals half of one minus the level.

The tables: Snow's people, as the South London workflow derives them, and small tables chosen for their edges: a
symmetric one, ties in the two-sided ordering, a zero cell, small expected counts, a table with no case. Fieldwork
exports each with what it computed.

Criteria, fixed before running:

1. **Each chi-square and its p** within 1e-9 absolute plus 1e-7 relative of scipy and statsmodels.
2. **Each exact p** within the same.
3. **The conditional MLE and each exact bound** within 1e-6 relative: each is the root of an equation, solved to a
   tolerance by both sides. Where the MLE is infinite, Fieldwork reports no value, says why, and carries the finite
   lower bound; where an upper bound is infinite, it carries none.
4. **No value where there is none**: where no subject is a case, or none is not, Fieldwork reports no test and says why.
5. **Each test names its method** as Fieldwork declares it, and its label's source is `results-panel`, never
   `original-program`.

What this cannot establish: that the labels are that program's own; that a reader reads a p value as intended; and,
for the two-sided Fisher test, more than these tables: the kernel counts a table as probable as the observed one within
a factor of 1.000001, scipy within 1 + 1e-7, and a table falling between the two would part them.

Design record: fieldwork/docs/experiments/237-tests-inside-two-by-two.md
"""
import json
import math
import pathlib
import platform
import sys
from datetime import datetime, timezone

import numpy as np
import scipy
import statsmodels
from scipy.optimize import brentq
from scipy.stats import chi2_contingency, fisher_exact, hypergeom, nchypergeom_fisher
from scipy.stats.contingency import odds_ratio
from statsmodels.stats.contingency_tables import StratifiedTable

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "two-by-two-tests-001.json"
RESULT = HERE.parent / "results" / "check-55-two-by-two-tests.json"

ABS, REL, ROOT = 1e-9, 1e-7, 1e-6
READ_FROM = "results-panel"
METHODS = {"chi-square, uncorrected": "Pearson chi-square", "chi-square, Mantel-Haenszel": "Mantel-Haenszel chi-square",
           "chi-square, corrected": "Yates corrected chi-square", "mid-P exact": "mid-P exact", "Fisher exact": "Fisher exact"}


def near(a, b, rel=REL):
    if a is None or b is None:
        return a is None and b is None
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= ABS + rel * abs(b)


def mid_p_one_tailed(a, b, c, d):
    """The smaller mid-P tail: P(X < a) + P(X = a) / 2, or P(X > a) + P(X = a) / 2, under the cells' margins."""
    n, row, col = a + b + c + d, a + b, a + c
    dist = hypergeom(n, col, row)
    observed = dist.pmf(a)
    return float(min(dist.cdf(a) - observed / 2, dist.sf(a) + observed / 2))


def mid_p_interval(a, b, c, d, level):
    """The mid-P exact interval for the odds ratio, solved for here: each bound is the odds ratio at which the mid-P
    tail on its side equals (1 - level) / 2. Infinite or zero where the cell on that side makes it so."""
    row, col, n = a + b, a + c, a + b + c + d
    low, high = max(0, row - (n - col)), min(row, col)
    alpha = (1 - level) / 2

    def upper_tail(psi):  # P(X > a) + P(X = a) / 2, increasing in psi
        dist = nchypergeom_fisher(n, col, row, psi)
        return dist.sf(a) + dist.pmf(a) / 2

    def lower_tail(psi):  # P(X < a) + P(X = a) / 2, decreasing in psi
        dist = nchypergeom_fisher(n, col, row, psi)
        return dist.cdf(a) - dist.pmf(a) / 2

    lower = 0.0 if a == low else brentq(lambda t: upper_tail(math.exp(t)) - alpha, -50, 50, xtol=1e-12)
    upper = math.inf if a == high else brentq(lambda t: lower_tail(math.exp(t)) - alpha, -50, 50, xtol=1e-12)
    return (math.exp(lower) if lower else 0.0), (math.exp(upper) if upper != math.inf else math.inf)


def recompute(a, b, c, d, level):
    table = np.array([[a, b], [c, d]])
    out = {}
    empty = (a + c == 0) or (b + d == 0)
    if empty:
        return out, True
    pearson = chi2_contingency(table, correction=False)
    yates = chi2_contingency(table, correction=True)
    mh = StratifiedTable([table.astype(float)]).test_null_odds(correction=False)
    out["chi-square, uncorrected"] = {"statistic": float(pearson.statistic), "twoTailed": float(pearson.pvalue), "oneTailed": None}
    out["chi-square, Mantel-Haenszel"] = {"statistic": float(mh.statistic), "twoTailed": float(mh.pvalue), "oneTailed": None}
    out["chi-square, corrected"] = {"statistic": float(yates.statistic), "twoTailed": float(yates.pvalue), "oneTailed": None}
    two = fisher_exact(table, alternative="two-sided").pvalue
    one = min(fisher_exact(table, alternative="less").pvalue, fisher_exact(table, alternative="greater").pvalue)
    out["Fisher exact"] = {"statistic": None, "oneTailed": float(one), "twoTailed": float(two)}
    out["mid-P exact"] = {"statistic": None, "oneTailed": mid_p_one_tailed(a, b, c, d), "twoTailed": None}
    conditional = odds_ratio(table, kind="conditional")
    ci = conditional.confidence_interval(confidence_level=level)
    out["conditional"] = {"value": float(conditional.statistic), "fisher": [float(ci.low), float(ci.high)],
                          "midP": list(mid_p_interval(a, b, c, d, level))}
    return out, False


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    divergences, label_problems, tables = [], [], []
    for case in fixture["output"]["tables"]:
        a, b, c, d = (case["cells"][k] for k in ("exposedCases", "exposedNonCases", "unexposedCases", "unexposedNonCases"))
        level = case["level"] / 100
        expected, empty = recompute(a, b, c, d, level)
        rows = []
        for test in case["tests"]:
            name = test["name"]
            if test["conventionalLabelSource"] != READ_FROM:
                label_problems.append({"table": case["name"], "test": name, "source": test["conventionalLabelSource"]})
            if test["method"] != METHODS[name]:
                divergences.append({"table": case["name"], "what": f"{name} method", "fieldwork": test["method"], "expected": METHODS[name]})
            if empty:
                agrees = test["unavailable"] is not None and test["statistic"] is None
                rows.append({"name": name, "fieldwork": test["unavailable"], "independent": "no value", "agrees": agrees})
            else:
                want = expected[name]
                agrees = all(near(test[k], want[k]) for k in ("statistic", "oneTailed", "twoTailed"))
                rows.append({"name": name, "fieldwork": {k: test[k] for k in ("statistic", "oneTailed", "twoTailed")},
                             "independent": want, "agrees": agrees})
            if not rows[-1]["agrees"]:
                divergences.append({"table": case["name"], "what": name, "fieldwork": rows[-1]["fieldwork"], "independent": rows[-1]["independent"]})
        conditional = []
        for estimate in case.get("conditional", []):
            if empty:
                ok = estimate["value"] is None
                conditional.append({"method": estimate["method"], "agrees": ok})
            else:
                want = expected["conditional"]
                bounds = want["fisher"] if estimate["method"] == "Fisher exact" else want["midP"]
                got = [estimate["value"], estimate["lower"], estimate["upper"]]
                if math.isinf(want["value"]):
                    # INFINITE: no value to print, the finite lower bound carried, no upper bound.
                    ok = got[0] is None and got[2] is None and near(got[1], bounds[0], ROOT) and bool(estimate["unavailable"])
                else:
                    ok = (estimate["value"] is not None and near(got[0], want["value"], ROOT) and near(got[1], bounds[0], ROOT)
                          and (near(got[2], bounds[1], ROOT) if got[2] is not None else math.isinf(bounds[1])))
                conditional.append({"method": estimate["method"], "fieldwork": got, "independent": [want["value"], *bounds], "agrees": ok})
            if not conditional[-1]["agrees"]:
                divergences.append({"table": case["name"], "what": f"conditional MLE, {estimate['method']}", **{k: v for k, v in conditional[-1].items() if k != "agrees"}})
        tables.append({"name": case["name"], "cells": [a, b, c, d], "tests": rows, "conditional": conditional})
    return {
        "check": "55-two-by-two-tests",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "scipy": scipy.__version__, "statsmodels": statsmodels.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"tests": f"within {ABS} plus {REL} relative of scipy and statsmodels",
                      "conditional": f"within {ROOT} relative of scipy (Fisher) and of a root solved here (mid-P)",
                      "empty": "no value, and a reason, where no subject is a case or none is not",
                      "labels": f"source {READ_FROM!r}, never 'original-program'"},
        "tables": tables,
        "divergences": divergences,
        "labelProblems": label_problems,
        "notEstablished": [
            "That the labels are that program's own: they were read from another program's published results panel.",
            "That a reader reads a p value as intended.",
            "The two-sided Fisher test beyond these tables: the kernel counts a table as probable as the observed one "
            "within a factor of 1.000001, scipy within 1 + 1e-7, and a table between the two would part them.",
        ],
        "agrees": bool(not divergences and not label_problems),
    }


def plain(value):
    """JSON has no infinity: an infinite bound or estimate is written as the word, so the record stays valid JSON."""
    if isinstance(value, float) and math.isinf(value):
        return "infinite" if value > 0 else "-infinite"
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(plain(report), indent=1, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for t in report["tables"]:
        print(f"  {t['name']:28} {t['cells']}  tests {sum(r['agrees'] for r in t['tests'])}/{len(t['tests'])}"
              f"  conditional {sum(r['agrees'] for r in t['conditional'])}/{len(t['conditional'])}")
    for d in report["divergences"]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
