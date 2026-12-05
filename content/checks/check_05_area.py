"""Check 05: Fieldwork Calculate area against GeographicLib's geodesic area on the WGS84 ellipsoid.

**Moved to the ellipsoid, 2026-12-04.** Until 2026-12-02 the widget measured on a sphere of
6,371,008.8 m with edges along parallels and meridians, and this check held it to a closed-form
spherical area. Since then it measures a geodesic polygon area on the WGS84 ellipsoid (Karney's
method, in Fieldwork's kernel), so the reference is pyproj's Geod, which is GeographicLib
(fieldwork/docs/audits/earth-measure-standards.md).

Criterion, stated before running: each case within 1e-9 relative of GeographicLib's area, holes
subtracted. Same method on the same ellipsoid, so agreement should be near machine precision.

Reported, never failed: the old spherical area with parallel-and-meridian edges, to show how far
the move went. What this cannot establish: that a polygon's edges are geodesics on the ground. A
boundary drawn along a parallel is not a geodesic, and the area of the same corners differs.

Independent by construction: nothing here imports Fieldwork code.
Design record: fieldwork/docs/experiments/57-parity-evidence.md
"""
import hashlib
import json
import math
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from .fixtures import load_fixture, verified_asset

import pyproj

RELATIVE_TOLERANCE = 1e-9  # Stated before running: the same method on the same ellipsoid.
ROOT = Path(__file__).resolve().parent.parent
OLD_SPHERE_M = 6371008.8  # the sphere the widget measured on until 2026-12-02, reported for comparison




def ring_area_parallels(ring, radius):
    """Area of a ring whose boundary follows parallels and meridians, on a sphere.

    Written as the sum (lon2 - lon1) * (2 + sin lat1 + sin lat2), which is a different
    expression from the running-triple form the widget's library uses, so agreement is
    evidence about the implementation rather than a transliteration of it.
    """
    total = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(ring, ring[1:]):
        total += math.radians(lon2 - lon1) * (
            2 + math.sin(math.radians(lat1)) + math.sin(math.radians(lat2))
        )
    return abs(total) * radius * radius / 2.0


def polygon_area_parallels(geometry, radius):
    rings = geometry["coordinates"]
    outer = ring_area_parallels(rings[0], radius)
    holes = sum(ring_area_parallels(r, radius) for r in rings[1:])
    return outer - holes


def geodesic_area(geometry, geod):
    """Geodesic-edged polygon area on the WGS84 ellipsoid, holes subtracted, using GeographicLib via pyproj."""
    rings = geometry["coordinates"]
    def one(ring):
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        area, _perimeter = geod.polygon_area_perimeter(lons, lats)
        return abs(area)
    return one(rings[0]) - sum(one(r) for r in rings[1:])


def run(fixture_path: Path) -> dict:
    fixture, digest = load_fixture(fixture_path)
    declared = fixture["declaredParameters"]
    if declared["model"] != "wgs84-ellipsoid":
        raise SystemExit(f"This check covers the WGS84 ellipsoid, not {declared['model']}.")
    radius = OLD_SPHERE_M
    wgs84 = pyproj.Geod(ellps="WGS84")

    geometries = {case["id"]: case["geometry"] for case in fixture["input"]["cases"]}
    cases, agrees = [], True
    for reported in fixture["output"]:
        geometry = geometries[reported["id"]]
        reference = geodesic_area(geometry, wgs84)
        fieldwork = reported["squareMetres"]
        relative = abs(fieldwork - reference) / reference
        case_agrees = relative <= RELATIVE_TOLERANCE
        agrees &= case_agrees
        old_sphere = polygon_area_parallels(geometry, radius)
        cases.append({
            "id": reported["id"],
            "fieldworkSquareMetres": fieldwork,
            "referenceSquareMetres": reference,
            "relativeDifference": relative,
            "agrees": case_agrees,
            "context": {
                "oldSphereParallelEdgesSquareMetres": old_sphere,
                "oldSphereRelativeToFieldwork": (old_sphere - fieldwork) / fieldwork,
            },
        })

    return {
        "check": "05-area",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
            "isPyodide": sys.platform == "emscripten",
            "pyproj": pyproj.__version__,
            "proj": pyproj.proj_version_str,
        },
        "fixture": {
            "id": fixture["fixtureId"],
            "sha256": digest,
            "application": fixture["application"],
            "operation": fixture["operation"],
            "declaredMethod": declared["method"],
        },
        "criterion": f"relative difference at most {RELATIVE_TOLERANCE:g} against GeographicLib's geodesic polygon area on the WGS84 ellipsoid (pyproj Geod)",
        "reported": {
            "oldSphere": f"The area the widget gave until 2026-12-02: a sphere of {OLD_SPHERE_M:,.1f} m, edges along parallels and meridians.",
        },
        "cases": cases,
        "agrees": bool(agrees),
    }


if __name__ == "__main__":
    result = run(ROOT / "fixtures" / "measure-area-001.json")
    out = ROOT / "results" / "check-05-area.json"
    out.write_text(json.dumps(result, indent=1) + "\n")
    print(f"check 05: agrees={result['agrees']} over {len(result['cases'])} cases -> {out.relative_to(ROOT.parent)}")
    for case in result["cases"]:
        c = case["context"]
        print(f"  {case['id']:<24} rel {case['relativeDifference']:.3e}"
              f"  the old sphere {c['oldSphereRelativeToFieldwork']*100:+.4f}%")
