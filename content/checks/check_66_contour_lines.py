"""Check 66: Contour lines against scikit-image's marching squares.

Contour lines traces each level of a raster by marching squares over the cell centres. The rules Fieldwork states,
read here as the specification:

- A cell's centre is at (x0 + (column + 0.5) * rx, y0 + (row + 0.5) * ry).
- A square of four neighbouring centres is crossed where its corners lie on both sides of the level. A corner at or
  above the level is above it.
- Each crossing is placed on the square's edge by linear interpolation between the two centres.
- A saddle, two opposite corners above, is settled by the mean of the four: at or above the level, the two corners
  above are joined through the middle.
- A square with a corner of no value is not crossed.
- Pieces sharing an edge are joined into lines; a line that returns to its start is closed.

How each part is recomputed, by other authors where one exists:

- **Where each line crosses each edge, and which crossings are joined in a square that is not a saddle**:
  scikit-image's `measure.find_contours`, run on the whole grid with a mask of the cells with a value. Its pieces are
  read square by square, so how it joins them into lines is not relied on.
- **A saddle**: scikit-image's rule is fixed for a whole grid (`fully_connected`), not settled square by square, so
  each saddle square is run on its own, as a grid of four cells, with `fully_connected="high"` where the mean of its
  corners is at or above the level, `"low"` where it is below. That choice is the stated rule, applied here.
- **The lines**: the pieces are joined here, by the edges they share, and the lines and closed lines counted.

Criteria, fixed before running: the same pieces, each end within 1e-9 of a cell, in every square of every level;
the same number of lines and of closed lines at each level.

What this cannot establish: that a level's line is where the ground is at that height. A line is interpolated
between cell centres; between them the ground may rise and fall. And a value exactly at a level: scikit-image counts
a corner as above only when it is greater, Fieldwork when it is greater or equal, so a grid holding values exactly at
a level is reported for what it shows, not held to agree.

Design record: fieldwork/docs/experiments/250-contour-lines-from-a-dem.md.
"""
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import numpy as np
import skimage
from skimage import measure

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "contours-001.json"
RESULT = HERE.parent / "results" / "check-66-contour-lines.json"
TOL = 1e-9
ROUND = 7


def key(p):
    return (round(p[0], ROUND) + 0.0, round(p[1], ROUND) + 0.0)


def square_of(a, b):
    """The square a piece lies in: the one containing its midpoint, in (row, column) of its top-left centre."""
    return (int(np.floor((a[0] + b[0]) / 2)), int(np.floor((a[1] + b[1]) / 2)))


def pieces_of(lines):
    """Each pair of consecutive positions in a line, ends in order so a piece reads the same both ways."""
    out = set()
    for line in lines:
        for a, b in zip(line, line[1:]):
            ka, kb = key(a), key(b)
            if ka != kb:
                out.add((min(ka, kb), max(ka, kb)))
    return out


def saddles(z, level):
    found = []
    for r in range(z.shape[0] - 1):
        for c in range(z.shape[1] - 1):
            q = z[r:r + 2, c:c + 2]
            if np.isnan(q).any():
                continue
            up = q >= level
            if up[0, 0] == up[1, 1] and up[0, 1] == up[1, 0] and up[0, 0] != up[0, 1]:
                found.append((r, c))
    return found


def reference_pieces(z, level):
    mask = ~np.isnan(z)
    filled = np.where(mask, z, 0.0)
    whole = measure.find_contours(filled, level, mask=mask) if mask.any() else []
    at_saddle = set(saddles(z, level))
    pieces = {p for p in pieces_of([c.tolist() for c in whole]) if square_of(*p) not in at_saddle}
    for r, c in at_saddle:
        q = z[r:r + 2, c:c + 2]
        rule = "high" if q.mean() >= level else "low"
        for line in measure.find_contours(q, level, fully_connected=rule):
            pieces |= pieces_of([[[a + r, b + c] for a, b in line.tolist()]])
    return pieces, len(at_saddle)


def lines_of(pieces):
    """Joined here by shared ends: the number of lines, and of closed lines (a chain whose every end is shared)."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    degree = {}
    for a, b in pieces:
        parent[find(a)] = find(b)
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    groups = {}
    for p in degree:
        groups.setdefault(find(p), []).append(p)
    closed = sum(1 for g in groups.values() if all(degree[p] == 2 for p in g))
    return len(groups), closed


def to_index(grid, xy):
    (x0, y0), (rx, ry) = grid["origin"], grid["resolution"]
    return [(xy[1] - y0) / ry - 0.5, (xy[0] - x0) / rx - 0.5]


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    cases = []
    for grid, out in zip(fixture["input"]["grids"], fixture["output"]["grids"], strict=True):
        z = np.array([np.nan if v is None else v for v in grid["values"]], dtype=float).reshape(grid["height"], grid["width"])
        exact = any(np.any(z == lv) for lv in grid["levels"])
        figures = []
        for level, got in zip(grid["levels"], out["levels"], strict=True):
            ref, n_saddles = reference_pieces(z, level)
            lines = [[to_index(grid, p) for p in ln["coordinates"]] for ln in got["lines"]]
            mine = pieces_of(lines)
            missing, extra = sorted(ref - mine), sorted(mine - ref)
            ref_lines, ref_closed = lines_of(ref)
            fw_closed = sum(1 for ln in got["lines"] if ln["closed"])
            figures.append({"level": level, "pieces": {"fieldwork": len(mine), "reference": len(ref)},
                            "notInFieldwork": missing[:5], "notInReference": extra[:5],
                            "lines": {"fieldwork": len(got["lines"]), "reference": ref_lines},
                            "closed": {"fieldwork": fw_closed, "reference": ref_closed}, "saddles": n_saddles,
                            "agrees": not missing and not extra and len(got["lines"]) == ref_lines and fw_closed == ref_closed})
        cases.append({"name": grid["name"], "valuesAtALevel": bool(exact), "figures": figures,
                      "agrees": all(f["agrees"] for f in figures)})
    held = [c for c in cases if not c["valuesAtALevel"]]
    return {
        "check": "66-contour-lines",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "scikit-image": skimage.__version__, "numpy": np.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"pieces": f"the same pieces in every square, each end within {TOL} of a cell (rounded to {ROUND} places)",
                      "lines": "the same number of lines and of closed lines at each level",
                      "valuesAtALevel": "a grid holding a value exactly at a level is reported, not held to agree: scikit-image counts a corner above only when greater"},
        "cases": cases,
        "notEstablished": [
            "That a line is where the ground is at that height: it is interpolated between cell centres.",
            "The saddle rule against a second implementation that settles saddles square by square: scikit-image fixes the rule for a grid, "
            "so each saddle square is run here on its own with the rule the mean asks for. That choice applies Fieldwork's stated rule.",
            "How a value exactly at a level is counted: scikit-image and Fieldwork differ by design, and that grid is reported, not held to agree.",
            "How the lines are drawn: simplified and smoothed lines are not checked; the experiment measured how far they stray.",
        ],
        "agrees": all(c["agrees"] for c in held),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        good = sum(f["agrees"] for f in c["figures"])
        print(f"  {c['name'][:64]:64} {good}/{len(c['figures'])}{'  (values at a level: reported)' if c['valuesAtALevel'] else ''}")
        for f in c["figures"]:
            if not f["agrees"]:
                print("    ", {k: f[k] for k in ("level", "pieces", "lines", "closed", "saddles", "notInFieldwork", "notInReference")})
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
