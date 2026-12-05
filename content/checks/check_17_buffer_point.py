"""Check 17: Fieldwork Area around a point against theory and pyproj.

**Moved to the WGS84 ellipsoid, 2026-12-04.** Since 2026-12-02 Fieldwork draws a point's circle as
128 points, each the radius along the geodesic on the WGS84 ellipsoid (Karney's method, in its
kernel), where it had buffered with Turf on a sphere. The third criterion below now asks for the
radius on the ellipsoid, through pyproj's Geod, which is GeographicLib; the sphere is reported
beside it. Fieldwork's earth-measure standards audit records the move
(fieldwork/docs/audits/earth-measure-standards.md).

What is checked is the construction against **theory** and against GeographicLib.

A circle buffered with `steps` segments per quadrant is a polygon of `4 x steps` vertices
inscribed in it, and the area of such a polygon has a closed form:

    (n / 2pi) * sin(2pi / n)

which is 0.99359 at 32 vertices and 0.99960 at 128 -- exactly the figures Fieldwork's own
comments record from measurement. So the widget's reported `circleAreaFraction` is checked
against arithmetic that owes nothing to any geometry library.

Three comparisons, criteria fixed before running:

1. **The vertex count**: exactly `4 x steps`.
2. **The reported circle-area fraction** against the closed form, to the four decimals the
   widget reports.
3. **Every vertex at the stated radius** from the centre, along the geodesic on the **WGS84
   ellipsoid**, within a millimetre.

History: on its first run (2026-11) this criterion asked for 1 m on the ellipsoid and got
1.589 m, because Turf buffered on a sphere; it was moved to the sphere then, where the widget was
exact. With the widget on the ellipsoid it moves back, and the sphere's range is now the one
reported beside it.

What this cannot establish: whether the radius is the right radius. A buffered scope is a
decision, not a surveyed boundary -- its edge decides membership and its radius is an
assumption of the question.

Independent by construction: nothing here imports Fieldwork code.
Design record: fieldwork/docs/experiments/98-the-coverage-ratchet.md
"""
import json
import math
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from .fixtures import load_fixture

import pyproj

# The sphere Turf buffered on until 2026-12-02, reported beside the ellipsoid for comparison.
TURF_SPHERE_RADIUS_M = 6371008.8
RADIUS_TOLERANCE_M = 1e-3
FRACTION_TOLERANCE = 5e-5   # The widget reports the fraction to four decimals.
ROOT = Path(__file__).resolve().parent.parent


def inscribed_area_fraction(vertices: int) -> float:
    """Area of a regular n-gon inscribed in a unit circle, as a fraction of the circle."""
    return (vertices / (2 * math.pi)) * math.sin(2 * math.pi / vertices)


def run(fixture_path: Path) -> dict:
    fixture, digest = load_fixture(fixture_path)
    declared = fixture["declaredParameters"]
    radius = declared["radiusMetres"]
    steps = declared["stepsPerQuadrant"]
    centre = fixture["input"]["point"]["coordinates"]
    reported = fixture["output"]

    expected_vertices = 4 * steps
    vertex_count_agrees = reported["vertexCount"] == expected_vertices
    expected_fraction = inscribed_area_fraction(expected_vertices)
    fraction_difference = abs(reported["circleAreaFraction"] - expected_fraction)

    sphere = pyproj.Geod(a=TURF_SPHERE_RADIUS_M, b=TURF_SPHERE_RADIUS_M)
    wgs84 = pyproj.Geod(ellps="WGS84")
    ring = reported["boundary"]["coordinates"][0][:-1]
    spherical = [sphere.inv(centre[0], centre[1], x, y)[2] for x, y in ring]
    ellipsoidal = [wgs84.inv(centre[0], centre[1], x, y)[2] for x, y in ring]
    worst_radius_error = max(abs(d - radius) for d in ellipsoidal)

    agrees = bool(vertex_count_agrees
                  and fraction_difference <= FRACTION_TOLERANCE
                  and worst_radius_error <= RADIUS_TOLERANCE_M)

    return {
        "check": "17-buffer-point",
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
            "declaredCircleRule": declared["circleRule"],
        },
        "criterion": (
            f"exactly {expected_vertices} vertices, the reported circle-area fraction within "
            f"{FRACTION_TOLERANCE:g} of the closed form for an inscribed polygon, and every vertex within "
            f"{RADIUS_TOLERANCE_M:g} m of the stated {radius} m along the geodesic on the WGS84 ellipsoid"
        ),
        "stepsPerQuadrant": steps,
        "vertexCount": reported["vertexCount"],
        "expectedVertexCount": expected_vertices,
        "vertexCountAgrees": vertex_count_agrees,
        "reportedCircleAreaFraction": reported["circleAreaFraction"],
        "closedFormFraction": expected_fraction,
        "fractionDifference": fraction_difference,
        "radiusMetres": radius,
        "sphereRadiusMetres": TURF_SPHERE_RADIUS_M,
        "worstVertexRadiusErrorMetres": worst_radius_error,
        "sphericalRadiusRangeMetres": [min(spherical), max(spherical)],
        "ellipsoidalRadiusRangeMetres": [min(ellipsoidal), max(ellipsoidal)],
        "ellipsoidalExcessAtWorstMetres": max(ellipsoidal) - radius,
        "notEstablished": (
            "That the ellipsoid is the ground: heights are ignored, as WGS84 measures do. Nor whether the "
            "radius is the right radius: a buffered scope is a decision, not a surveyed boundary."
        ),
        "agrees": agrees,
    }


if __name__ == "__main__":
    result = run(ROOT / "fixtures" / "buffer-point-soho-001.json")
    out = ROOT / "results" / "check-17-buffer-point.json"
    out.write_text(json.dumps(result, indent=1) + "\n")
    print(f"check 17: agrees={result['agrees']} -> {out.relative_to(ROOT.parent)}")
    print(f"  {result['vertexCount']} vertices, fraction {result['reportedCircleAreaFraction']} against "
          f"closed form {result['closedFormFraction']:.5f}")
    print(f"  on the sphere  {result['sphericalRadiusRangeMetres'][0]:.4f} to "
          f"{result['sphericalRadiusRangeMetres'][1]:.4f} m (stated {result['radiusMetres']})")
    print(f"  on WGS84       {result['ellipsoidalRadiusRangeMetres'][0]:.4f} to "
          f"{result['ellipsoidalRadiusRangeMetres'][1]:.4f} m -- the worst vertex "
          f"{result['worstVertexRadiusErrorMetres']:.1e} m from the stated radius")
