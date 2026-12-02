"""Check 57: Rate with a denominator against pandas.

Rate sums a numerator and a denominator within each group and reports the numerator over the denominator, times a
multiplier: dengue cases per 100,000 people in each of Rio de Janeiro's 92 municipalities in 2024, as the Brazil
example's "Where was incidence highest?" computes it. No interval is reported, so the reference is the arithmetic
itself, done by a separate implementation: a pandas group-by over the step's input rows.

The rules Fieldwork states, read here as the specification:

- No rate where the denominator is zero, or below the stated minimum.
- A proportion whose numerator exceeds its denominator is refused, not reported.
- The overall rate is the summed numerator over the summed denominator, every group's counts included.

Criteria, fixed before running:

1. **Each group's numerator and denominator** equal exactly.
2. **Each rate** within 1e-12 relative of pandas.
3. **The same groups without a rate**, and the overall rate within 1e-12 relative.

What this cannot establish: that the two columns describe the same place and time, which the step states as periods
and does not check; and that the denominator is the population at risk.

Design record: fieldwork/docs/experiments/230 (periods carried to Rate).
"""
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import pandas as pd

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "rate-rio-001.json"
RESULT = HERE.parent / "results" / "check-57-rate.json"
REL = 1e-12


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    declared, out = fixture["declaredParameters"], fixture["output"]
    frame = pd.DataFrame(fixture["input"]["records"])
    numerator, denominator, group = declared["numeratorField"], declared["denominatorField"], declared.get("groupBy")
    frame[numerator] = pd.to_numeric(frame[numerator])
    frame[denominator] = pd.to_numeric(frame[denominator])
    frame["_group"] = frame[group].astype(str) if group else "all"
    sums = frame.groupby("_group")[[numerator, denominator]].sum()
    divergences = []
    for row in out["rows"]:
        n, d = sums.loc[row["group"], numerator], sums.loc[row["group"], denominator]
        expect = None if d == 0 or d < declared["minimumDenominator"] else n / d * declared["multiplier"]
        same = row["numerator"] == n and row["denominator"] == d and (
            (row["rate"] is None and expect is None)
            or (row["rate"] is not None and expect is not None and abs(row["rate"] - expect) <= REL * abs(expect)))
        if not same:
            divergences.append({"group": row["group"], "fieldwork": [row["numerator"], row["denominator"], row["rate"]],
                                "pandas": [float(n), float(d), expect]})
    if sorted(r["group"] for r in out["rows"]) != sorted(sums.index):
        divergences.append({"what": "groups", "fieldwork": len(out["rows"]), "pandas": len(sums)})
    overall = sums[numerator].sum() / sums[denominator].sum() * declared["multiplier"]
    if abs(out["overall"] - overall) > REL * abs(overall):
        divergences.append({"what": "overall", "fieldwork": out["overall"], "pandas": float(overall)})
    return {
        "check": "57-rate",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "pandas": pd.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"counts": "each group's numerator and denominator equal", "rates": f"within {REL} relative of pandas",
                      "withheld": "no rate where the denominator is zero or below the minimum"},
        "groups": len(out["rows"]), "withheld": sum(r["rate"] is None for r in out["rows"]), "overall": float(overall),
        "divergences": divergences,
        "notEstablished": ["That the two columns describe the same place and time: stated as periods, not checked.",
                           "That the denominator is the population at risk."],
        "agrees": not divergences,
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES", f"{report['groups']} groups, {report['withheld']} withheld, overall {report['overall']:.4f}")
    for d in report["divergences"][:10]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
