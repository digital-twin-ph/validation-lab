"""Check 63: Spatial autocorrelation against PySAL (libpysal for the neighbours, esda for Moran's I).

Spatial autocorrelation asks whether neighbouring areas are more alike than chance would make them: Moran's I over the
layer, and each area's local Moran with a label for the areas that sit among neighbours like themselves.

The rules Fieldwork states, read here as the specification:

- Parts with one id are one area; an area with no value is left out.
- Neighbours share a vertex, coordinates compared exactly (queen contiguity). An area that shares none is joined to its
  nearest by centroid, both ways. Weights are row standardised.
- Global I = n/S0 * sum(z * Wz) / sum(z^2), with E[I] = -1/(n-1). Local I_i = (n-1) z_i lag_i / sum(z^2), z standardised
  by the population standard deviation; quadrant 1 HH, 2 LH, 3 LL, 4 HL.
- By rate, each area's rate standardised first as Assuncao and Reis (1999).
- p-values from 999 shuffles: the smaller tail count plus 1, over the shuffles plus 1. Global by permuting all values,
  local by conditional randomisation.

How each figure is recomputed, by other authors:

- **Neighbours**: libpysal `Queen.from_dataframe` on the layer dissolved by id; islands joined by
  `KNN.from_dataframe(k=1)` and `attach_islands`.
- **I, E[I], each local I and quadrant**: esda `Moran`, `Moran_Local`, `Moran_Rate` and `Moran_Local_Rate`
  (`adjusted=True`, esda's `assuncao_rate`).
- **Global p**: esda's own, from 99,999 permutations. Fieldwork's shuffles are a different random stream (mulberry32
  with the declared seed), so its p is a 999-draw estimate of the same quantity.
- **Local p**: exact, wherever the draws can be listed (C(n-1, k) up to 200,000): every set of k values from the other
  n-1 areas, counted here, a draw within 1e-9 of the observed counting as at or above it, as esda's rule says. Where
  they cannot be listed, esda's own p from 99,999 permutations.

**Amended after the first run, 2026-12-08, and recorded as such.** The first run took esda's local p as the reference
throughout; six of 83 fell outside the criterion, all on whole-number values. Counted by hand, area a0 of the grid has
22 of 560 draws at or above its observed lag, 18 of them exact ties; Fieldwork gave 0.008 (ties lost below by rounding)
and esda 0.039. Rounding split ties in both implementations, in different directions. Fieldwork was repaired (Spatial
autocorrelation 0.1.1: a tie within 1e-9 counts at or above) and the reference made exact. esda's p is still recorded
beside each, and where it differs from the exact p beyond the criterion that is listed as a finding about esda, not a
failure of this check.

Criteria, fixed before running:

1. The same areas left out, the same islands, and the same neighbours area by area, exactly.
2. I, E[I], each local I: within 1e-12 relative (1e-12 absolute near 0). Each quadrant exactly.
3. Each p within 4 standard errors of a 999-draw estimate of the reference p, plus 2/1000 for the discreteness of p:
   |p_fw - p_ref| <= 4 * sqrt(p_ref (1 - p_ref) / 999) + 0.002.

What this cannot establish: that queen contiguity is the right notion of neighbour for a layer, that rate adjustment
suits its populations, or that a labelled cluster means anything. Agreement means two implementations give the same
figures on these made-up layers; where both share a definition's weakness, they agree on it.

Design record: fieldwork/docs/experiments/247 (clustered beyond chance over areas).
"""
import json
import math
import pathlib
import platform
import sys
from datetime import datetime, timezone

import itertools

import numpy as np
import geopandas as gpd
import esda
import libpysal
from esda.smoothing import assuncao_rate
from libpysal.weights import KNN, Queen, attach_islands
from shapely.geometry import shape
from shapely.ops import unary_union

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "spatial-autocorrelation-001.json"
RESULT = HERE.parent / "results" / "check-63-spatial-autocorrelation.json"
REL, ABS = 1e-12, 1e-12
PERMUTATIONS = 99_999
SEED = 63
EXACT_LIMIT = 200_000
TIE = 1e-9


def reaches(s, observed):
    return s >= observed - TIE * max(abs(observed), abs(s))


def exact_local_p(z, i, k, observed_sum):
    """The share of all k-subsets of the other areas whose local statistic is at least as extreme as the observed one,
    on the smaller tail: those at or above it, or those at or below it, A TIE COUNTED IN EITHER TAIL. Fieldwork's rule
    (CHANGELOG 0.222.0) is that a draw matching the observed value counts as at least as extreme. esda folds instead to
    min(at or above, all less at or above), which counts a tie only on the upper tail; and where an area's value is
    the layer's mean every draw ties, so that folding gives the smallest p there is to an area that is evidence of
    nothing (the review of PR #10, 2026-12-09). Here that area's p is 1. None where there are too many subsets to list."""
    others = [z[j] for j in range(len(z)) if j != i]
    if math.comb(len(others), k) > EXACT_LIMIT:
        return None
    total = up = down = 0
    target = z[i] * observed_sum
    for c in itertools.combinations(others, k):
        total += 1
        s = z[i] * sum(c)
        if reaches(s, target):
            up += 1
        if reaches(target, s):
            down += 1
    return min(up, down) / total


def close(a, b) -> bool:
    return abs(a - b) <= max(ABS, REL * abs(b))


def p_close(p_fw: float, p_ref: float, shuffles: int) -> bool:
    return abs(p_fw - p_ref) <= 4 * math.sqrt(p_ref * (1 - p_ref) / shuffles) + 0.002


def number(x):
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(x) else None
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def reference_case(case):
    o = case["options"]
    by_id = {}
    for f in case["features"]:
        by_id.setdefault(f["id"], []).append(f)
    kept, excluded = [], []
    for fid, parts in by_id.items():
        props = parts[0]["properties"]
        if o["measure"] == "rate":
            e, b = number(props.get(o["eventsField"])), number(props.get(o["populationField"]))
            if e is None or b is None or not b > 0 or e < 0:
                excluded.append(fid)
                continue
            kept.append((fid, unary_union([shape(p["geometry"]) for p in parts]), e, b))
        elif o["measure"] == "value":
            y = number(props.get(o["valueField"]))
            if y is None:
                excluded.append(fid)
                continue
            kept.append((fid, unary_union([shape(p["geometry"]) for p in parts]), y, None))
        else:
            raise ValueError(f"a measure this check does not know: {o['measure']!r}")
    ids = [k[0] for k in kept]
    gdf = gpd.GeoDataFrame({"id": ids}, geometry=[k[1] for k in kept], index=ids)
    w = Queen.from_dataframe(gdf, use_index=True, silence_warnings=True)
    islands = sorted(w.islands)
    if islands:
        w = attach_islands(w, KNN.from_dataframe(gdf, k=1, use_index=True, silence_warnings=True))
    neighbours = {i: sorted(w.neighbors[i]) for i in ids}
    w.transform = "r"
    np.random.seed(SEED)
    if o["measure"] == "rate":
        e = np.array([k[2] for k in kept]); b = np.array([k[3] for k in kept])
        g = esda.Moran_Rate(e, b, w, adjusted=True, transformation="r", permutations=PERMUTATIONS)
        loc = esda.Moran_Local_Rate(e, b, w, adjusted=True, transformation="r", permutations=PERMUTATIONS,
                                    seed=SEED, n_jobs=1)
    else:
        y = np.array([k[2] for k in kept])
        g = esda.Moran(y, w, transformation="r", permutations=PERMUTATIONS)
        loc = esda.Moran_Local(y, w, transformation="r", permutations=PERMUTATIONS, seed=SEED, n_jobs=1)
    y_used = (assuncao_rate(np.array([k[2] for k in kept]), np.array([k[3] for k in kept]))
              if o["measure"] == "rate" else np.array([k[2] for k in kept]))
    z = (y_used - y_used.mean()) / y_used.std()
    index = {fid: n for n, fid in enumerate(ids)}
    exact = {fid: exact_local_p(list(z), index[fid], len(neighbours[fid]), sum(z[index[j]] for j in neighbours[fid]))
             for fid in ids}
    return {"ids": ids, "excluded": sorted(excluded), "islands": islands, "neighbours": neighbours, "exact": exact,
            "links": int(sum(len(v) for v in neighbours.values())),
            "global": {"i": float(g.I), "expected": float(g.EI), "p": float(g.p_sim)},
            "local": {i: {"localI": float(loc.Is[k]), "quadrant": int(loc.q[k]), "p": float(loc.p_sim[k])}
                      for k, i in enumerate(ids)}}


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    shuffles = fixture["declaredParameters"]["shuffles"]
    inputs, outputs = fixture["input"]["cases"], fixture["output"]["cases"]
    cases, esda_findings = [], []
    if [c["name"] for c in inputs] != [c["name"] for c in outputs]:
        cases.append({"name": "the cases", "figures": [{"what": "case names", "fieldwork": [c["name"] for c in outputs],
                      "reference": [c["name"] for c in inputs], "agrees": False}], "agrees": False})
        inputs = outputs = []
    for case, out in zip(inputs, outputs, strict=True):
        ref = reference_case(case)
        figures = []

        def add(what, a, b, agrees):
            figures.append({"what": what, "fieldwork": a, "reference": b, "agrees": bool(agrees)})

        left = sorted(e["name"] for e in out["excluded"])
        add("areas left out", left, ref["excluded"], left == ref["excluded"])
        add("islands", sorted(out["islands"]), ref["islands"], sorted(out["islands"]) == ref["islands"])
        add("neighbour links", out["links"], ref["links"], out["links"] == ref["links"])
        add("areas with neighbour lists", sorted(out["neighbours"]), sorted(ref["ids"]),
            sorted(out["neighbours"]) == sorted(ref["ids"]))
        for i in ref["ids"]:
            a = out["neighbours"].get(i)
            add(f"{i}: neighbours", a, ref["neighbours"][i], a == ref["neighbours"][i])
        add("global I", out["global"]["i"], ref["global"]["i"], close(out["global"]["i"], ref["global"]["i"]))
        add("E[I]", out["global"]["expected"], ref["global"]["expected"],
            close(out["global"]["expected"], ref["global"]["expected"]))
        add("global p (999 shuffles against esda's 99,999)", out["global"]["p"], ref["global"]["p"],
            p_close(out["global"]["p"], ref["global"]["p"], shuffles))
        local = {a["id"]: a for a in out["local"]}
        tested = sorted(a["id"] for a in out["local"])
        add("areas tested", tested, sorted(ref["ids"]), tested == sorted(ref["ids"]))
        for i in ref["ids"]:
            a, r = local.get(i), ref["local"][i]
            if a is None:
                add(f"{i}: tested", None, True, False)
                continue
            add(f"{i}: local I", a["localI"], r["localI"], close(a["localI"], r["localI"]))
            add(f"{i}: quadrant", a["quadrant"], r["quadrant"], a["quadrant"] == r["quadrant"])
            q = ref["exact"][i]
            reference = q if q is not None else r["p"]
            figures.append({"what": f"{i}: local p" + (" (exact)" if q is not None else " (esda, 99,999)"),
                            "fieldwork": a["p"], "reference": reference, "esda": r["p"],
                            "agrees": bool(p_close(a["p"], reference, shuffles))})
            if q is not None and not p_close(r["p"], q, PERMUTATIONS):
                esda_findings.append({"case": case["name"], "area": i, "exact": q, "esda": r["p"], "fieldwork": a["p"]})
        cases.append({"name": case["name"], "figures": figures, "agrees": all(f["agrees"] for f in figures)})
    return {
        "check": "63-spatial-autocorrelation",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "esda": esda.__version__,
                        "libpysal": libpysal.__version__, "geopandas": gpd.__version__, "numpy": np.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"],
                    "operation": fixture["operation"]},
        "criterion": {"neighbours": "the same areas left out, islands and neighbour lists, exactly",
                      "statistics": f"I, E[I] and each local I within {REL} relative ({ABS} absolute near 0); each quadrant exactly",
                      "p": f"|p_fw - p_ref| <= 4 sqrt(p_ref (1 - p_ref) / {shuffles}) + 0.002; local p_ref exact where at most "
                             f"{EXACT_LIMIT} draws, else esda with {PERMUTATIONS} permutations; global p_ref esda's"},
        "cases": cases,
        "esdaFindings": {"note": "Areas where esda's own local p, from 99,999 permutations, is further from the exact p than "
                                 "its permutations allow: ties split by rounding in esda. Recorded, not counted against "
                                 "Fieldwork.", "areas": esda_findings},
        "notEstablished": [
            "That the method is right. Agreement means Fieldwork and PySAL give the same figures on these layers; where "
            "both share a definition's weakness, they agree on it.",
            "Each p-value exactly: the two use different random streams, so agreement is within what the shuffles allow, "
            "and with this many comparisons one may fall outside by chance alone.",
            "A real layer. These are made-up squares; a published boundary file, simplified, may not share vertices "
            "where areas meet, and queen contiguity would then find islands that are not.",
            "Islands joined by centroid on shapes other than squares: libpysal's centroid is the area-weighted one.",
            "That queen contiguity, row standardisation or rate adjustment suit any particular layer, or that a "
            "labelled cluster means anything.",
        ],
        "agrees": all(c["agrees"] for c in cases),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        bad = [f for f in c["figures"] if not f["agrees"]]
        print(f"  {c['name']:75} {len(c['figures']) - len(bad)}/{len(c['figures'])}")
        for f in bad[:12]:
            print("    DIVERGES", f)
    for f in report["esdaFindings"]["areas"]:
        print("  esda differs from exact:", f)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
