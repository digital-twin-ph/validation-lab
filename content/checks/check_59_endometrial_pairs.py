"""Check 59: Two-by-two's matched pairs on the endometrial cancer example, against scipy, statsmodels and the book.

The Los Angeles endometrial cancer example (Fieldwork experiment 239) puts 63 cases, each with one control, in
Two-by-two with oestrogen use as the exposure and the matched set named. Breslow and Day worked this very table by hand
(Statistical Methods in Cancer Research, Volume I, IARC 1980, chapter 5, pages 167-168), so the check has three
readings: its own count of the pairs, two libraries, and a published answer.

Criteria, fixed before running:

1. **The pairs**, counted here from the rows: every set holds one case and one control (nothing is set aside, so no
   rule for setting aside is copied), and the four kinds of pair equal Fieldwork's exactly.
2. **The matched odds ratio** within 1e-12 relative of case-only over control-only; **its exact interval** within
   1e-9 relative of the Clopper-Pearson interval on the case-only pairs (scipy), turned into odds. The exact and mid-P
   tests carry no statistic: each must be exported as null (Copilot's review of the lab's PR #2, as check 58 does).
3. **McNemar's chi-squares and p values**, uncorrected and corrected, within 1e-9 relative of statsmodels; the exact
   p within 1e-9 of scipy's binomial test; the mid-P p within 1e-9 of the formula written here.
4. **The book's answer:** 29/3 = 9.67; exact limits 3.0 and 49.6; p = 0.000005. Fieldwork's figures, rounded as the
   book prints them, equal it. The book tests with its equation (5.4), the continuity-corrected standardized value,
   here (|29-3|-1)/sqrt(32) = 4.42 (recomputed; the book prints only the p), and gives its one-tailed normal tail:
   half of Fieldwork's corrected two-tailed McNemar p (9.9e-6), printed to one figure.
5. **Breaks rejected:** the same comparison run on three altered copies of Fieldwork's output (the odds ratio 1% high;
   the discordant pairs swapped; the exact test given a statistic) must disagree. A check that accepts its own breaks fails.

What this cannot establish: that oestrogen use caused the cancers; that one control per case represents the four the
study matched; that the 1:1 subset was drawn without regard to exposure. The pair rule is Fieldwork's declared rule,
and every set here satisfies it, so this data cannot test what Fieldwork does with a set that does not.
"""
import copy
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import scipy
from scipy.stats import beta, binomtest, binom
from statsmodels.stats.contingency_tables import mcnemar
import statsmodels

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "two-by-two-endometrial-001.json"
RESULT = HERE.parent / "results" / "check-59-endometrial-pairs.json"
BOOK = {"odds ratio": 9.67, "lower": 3.0, "upper": 49.6, "p": 0.000005,
        "where": "Breslow NE, Day NE. Statistical Methods in Cancer Research, Volume I. IARC Scientific Publications No. 32, 1980, pages 167-168"}


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-300)


def pairs_of(rows, request):
    sets = {}
    for r in rows:
        k = r["key"]
        sets.setdefault(k[request["matchColumn"]], []).append(k)
    kinds = {"both": 0, "caseOnly": 0, "controlOnly": 0, "neither": 0}
    odd = []
    for name, members in sets.items():
        cases = [m for m in members if m[request["outcomeColumn"]] == request["caseValue"]]
        controls = [m for m in members if m[request["outcomeColumn"]] == request["nonCaseValue"]]
        if len(cases) != 1 or len(controls) != 1 or len(members) != 2:
            odd.append(name)
            continue
        ce = cases[0][request["exposureColumn"]] == request["exposed"]
        ke = controls[0][request["exposureColumn"]] == request["exposed"]
        kinds["both" if ce and ke else "caseOnly" if ce else "controlOnly" if ke else "neither"] += 1
    return kinds, len(sets), odd


def compare(out, kinds, sets, level=0.95):
    """Every criterion but the book's and the breaks, on one copy of Fieldwork's output."""
    divergences = []
    if out["pairs"] != kinds or out["included"] != sets or out["sets"] != sets:
        divergences.append({"what": "pairs", "fieldwork": [out["pairs"], out["included"], out["sets"]], "counted": [kinds, sets]})
    n10, n01 = kinds["caseOnly"], kinds["controlOnly"]
    est = {e["name"]: e for e in out["estimates"]}["odds ratio, matched pairs"]
    a = 1 - level
    lo_p, hi_p = beta.ppf(a / 2, n10, n01 + 1), beta.ppf(1 - a / 2, n10 + 1, n01)
    want = [n10 / n01, lo_p / (1 - lo_p), hi_p / (1 - hi_p)]
    if rel(est["value"], want[0]) > 1e-12 or rel(est["lower"], want[1]) > 1e-9 or rel(est["upper"], want[2]) > 1e-9:
        divergences.append({"what": "odds ratio, matched pairs", "fieldwork": [est["value"], est["lower"], est["upper"]], "scipy": want})
    tests = {t["name"]: t for t in out["tests"]}
    table = [[kinds["both"], n10], [n01, kinds["neither"]]]
    for name, correction in (("McNemar, uncorrected", False), ("McNemar, corrected", True)):
        m = mcnemar(table, exact=False, correction=correction)
        t = tests[name]
        if rel(t["statistic"], m.statistic) > 1e-9 or rel(t["twoTailed"], m.pvalue) > 1e-9:
            divergences.append({"what": name, "fieldwork": [t["statistic"], t["twoTailed"]], "statsmodels": [float(m.statistic), float(m.pvalue)]})
    n = n10 + n01
    exact = binomtest(n10, n, 0.5).pvalue
    small = min(n10, n01)
    mid = min(1.0, 2 * (binom.cdf(small, n, 0.5) - 0.5 * binom.pmf(small, n, 0.5)))
    for name, value in (("exact, matched pairs", exact), ("mid-P exact, matched pairs", mid)):
        if rel(tests[name]["twoTailed"], value) > 1e-9:
            divergences.append({"what": name, "fieldwork": tests[name]["twoTailed"], "reference": value})
        if tests[name]["statistic"] is not None:
            divergences.append({"what": f"{name}: a statistic where none is computed", "fieldwork": tests[name]["statistic"]})
    return divergences, want


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    request, out = fixture["declaredParameters"]["request"], fixture["output"]
    kinds, sets, odd = pairs_of(fixture["input"]["rows"], request)
    divergences, want = compare(out, kinds, sets)
    if odd:
        divergences.append({"what": "sets not one case and one control", "sets": odd})
    # THE BOOK: rounded as Breslow and Day print it.
    est = {e["name"]: e for e in out["estimates"]}["odds ratio, matched pairs"]
    one_tailed = {t["name"]: t for t in out["tests"]}["McNemar, corrected"]["twoTailed"] / 2
    book = {"odds ratio": round(est["value"], 2) == BOOK["odds ratio"], "lower": round(est["lower"], 1) == BOOK["lower"],
            "upper": round(est["upper"], 1) == BOOK["upper"], "p": float(f"{one_tailed:.0e}") == BOOK["p"]}
    if not all(book.values()):
        divergences.append({"what": "the book", "fieldwork": [est["value"], est["lower"], est["upper"], one_tailed], "book": BOOK, "each": book})
    # THE BREAKS: two altered copies of Fieldwork's output, each of which must disagree.
    high = copy.deepcopy(out)
    for e in high["estimates"]:
        e["value"] *= 1.01
    swapped = copy.deepcopy(out)
    swapped["pairs"]["caseOnly"], swapped["pairs"]["controlOnly"] = out["pairs"]["controlOnly"], out["pairs"]["caseOnly"]
    stated = copy.deepcopy(out)
    for t in stated["tests"]:
        if t["name"] == "exact, matched pairs":
            t["statistic"] = 1.0
    breaks = {"odds ratio 1% high": bool(compare(high, kinds, sets)[0]), "discordant pairs swapped": bool(compare(swapped, kinds, sets)[0]),
              "exact test given a statistic": bool(compare(stated, kinds, sets)[0])}
    if not all(breaks.values()):
        divergences.append({"what": "a break was accepted", "breaks": breaks})
    return {
        "check": "59-endometrial-pairs",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "scipy": scipy.__version__, "statsmodels": statsmodels.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"pairs": "counted here, equal exactly", "oddsRatio": "1e-12; its exact interval 1e-9 of Clopper-Pearson (scipy)",
                      "tests": "McNemar 1e-9 of statsmodels; exact 1e-9 of scipy; mid-P 1e-9 of the formula here",
                      "book": "Breslow and Day's printed figures, at their printed precision", "breaks": "both rejected"},
        "pairs": kinds, "sets": sets, "oddsRatio": want, "book": book, "breaksRejected": breaks,
        "divergences": divergences,
        "notEstablished": ["That oestrogen use caused the cancers.",
                           "That one control per case represents the four the study matched, or that the 1:1 subset was drawn without regard to exposure.",
                           "What Fieldwork does with a set that is not one case and one control: every set here is."],
        "agrees": not divergences,
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES", report["pairs"], "odds ratio", [round(x, 4) for x in report["oddsRatio"]],
          "book", report["book"], "breaks", report["breaksRejected"])
    for d in report["divergences"][:10]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
