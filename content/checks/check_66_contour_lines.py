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

Tightened after review (lab PR #13, 2026-12-09), every probe the review ran now diverging: the pieces are matched one
for one within 1e-9, not rounded to seven places; each line has two positions or more, no piece of no length, and a
closed flag true exactly where it returns to its start; each level carries the label it was asked for; a level is set
aside only where a cell's value equals it, not its whole grid; and a fixture with nothing held to agree diverges.

What this cannot establish: that a level's line is where the ground is at that height. A line is interpolated
between cell centres; between them the ground may rise and fall. And a value exactly at a level: scikit-image counts
a corner as above only when it is greater, Fieldwork when it is greater or equal, so a level that a cell's value equals
is reported for what it shows, not held to agree.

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
BUCKET = 1e-6


def near(a, b):
    return abs(a[0] - b[0]) <= TOL and abs(a[1] - b[1]) <= TOL


def bucket(p):
    return (int(np.floor(p[0] / BUCKET)), int(np.floor(p[1] / BUCKET)))


def around(p):
    r, c = bucket(p)
    return [(r + i, c + j) for i in (-1, 0, 1) for j in (-1, 0, 1)]


class Ends:
    """Positions within TOL of each other are one end. No rounding: rounding to a number of places puts two positions
    a hair apart on either side of a rounding boundary, and accepts two that differ by up to half a place."""

    def __init__(self):
        self.at, self.where = {}, []

    def id(self, p):
        for b in around(p):
            for k in self.at.get(b, ()):
                if near(self.where[k], p):
                    return k
        k = len(self.where)
        self.where.append(p)
        self.at.setdefault(bucket(p), []).append(k)
        return k


def square_of(a, b):
    """The square a piece lies in: the one containing its midpoint, in (row, column) of its top-left centre."""
    return (int(np.floor((a[0] + b[0]) / 2)), int(np.floor((a[1] + b[1]) / 2)))


def pieces_of(line):
    """Each pair of consecutive positions in a line, in order, every one kept: a piece repeated is a piece too many."""
    return [(a, b) for a, b in zip(line, line[1:])]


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
    pieces = [pc for c in whole for pc in pieces_of(c.tolist()) if not near(*pc) and square_of(*pc) not in at_saddle]
    for r, c in at_saddle:
        q = z[r:r + 2, c:c + 2]
        rule = "high" if q.mean() >= level else "low"
        for line in measure.find_contours(q, level, fully_connected=rule):
            pieces += [pc for pc in pieces_of([[a + r, b + c] for a, b in line.tolist()]) if not near(*pc)]
    return pieces, len(at_saddle)


def match(ref, mine):
    """Each of Fieldwork's pieces matched to one reference piece with both ends within TOL, either way round, each
    reference piece used once. Returns the pieces left on either side and the largest distance between matched ends."""
    index, used, worst = {}, [False] * len(ref), 0.0
    for i, (a, b) in enumerate(ref):
        for p in (a, b):
            index.setdefault(bucket(p), []).append(i)
    extra = []
    for a, b in mine:
        hit = None
        for bk in around(a):
            for i in index.get(bk, ()):
                if used[i]:
                    continue
                ra, rb = ref[i]
                if (near(a, ra) and near(b, rb)) or (near(a, rb) and near(b, ra)):
                    hit = i
                    worst = max(worst, min(max(abs(a[0] - ra[0]), abs(a[1] - ra[1]), abs(b[0] - rb[0]), abs(b[1] - rb[1])),
                                           max(abs(a[0] - rb[0]), abs(a[1] - rb[1]), abs(b[0] - ra[0]), abs(b[1] - ra[1]))))
                    break
            if hit is not None:
                break
        if hit is None:
            extra.append((a, b))
        else:
            used[hit] = True
    missing = [ref[i] for i, u in enumerate(used) if not u]
    return missing, extra, worst


def lines_of(pieces):
    """Joined here by shared ends: the number of lines, and of closed lines (a chain whose every end is shared)."""
    ends, parent, degree = Ends(), {}, {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pieces:
        ka, kb = ends.id(a), ends.id(b)
        parent[find(ka)] = find(kb)
        degree[ka] = degree.get(ka, 0) + 1
        degree[kb] = degree.get(kb, 0) + 1
    groups = {}
    for p in degree:
        groups.setdefault(find(p), []).append(p)
    closed = sum(1 for g in groups.values() if all(degree[p] == 2 for p in g))
    return len(groups), closed


def line_faults(lines, flags):
    """What is wrong with Fieldwork's lines taken one at a time: too few positions, a piece of no length, and a closed
    flag that does not say whether the line returns to its start."""
    faults = []
    for n, (line, closed) in enumerate(zip(lines, flags, strict=True)):
        if len(line) < 2:
            faults.append(f"line {n}: {len(line)} position(s)")
            continue
        if any(near(a, b) for a, b in pieces_of(line)):
            faults.append(f"line {n}: a piece of no length")
        returns = len(line) >= 4 and near(line[0], line[-1])
        if bool(closed) != returns:
            faults.append(f"line {n}: closed is {bool(closed)}, and the line {'returns' if returns else 'does not return'} to its start")
    return faults


def to_index(grid, xy):
    (x0, y0), (rx, ry) = grid["origin"], grid["resolution"]
    return [(xy[1] - y0) / ry - 0.5, (xy[0] - x0) / rx - 0.5]


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    cases = []
    for grid, out in zip(fixture["input"]["grids"], fixture["output"]["grids"], strict=True):
        z = np.array([np.nan if v is None else v for v in grid["values"]], dtype=float).reshape(grid["height"], grid["width"])
        figures = []
        for level, got in zip(grid["levels"], out["levels"], strict=True):
            ref, n_saddles = reference_pieces(z, level)
            lines = [[to_index(grid, p) for p in ln["coordinates"]] for ln in got["lines"]]
            flags = [ln["closed"] for ln in got["lines"]]
            mine = [pc for line in lines for pc in pieces_of(line)]
            faults = line_faults(lines, flags)
            if got.get("level") != level:
                faults.append(f"labelled level {got.get('level')!r}, asked for {level!r}")
            missing, extra, worst = match(ref, [pc for pc in mine if not near(*pc)])
            ref_lines, ref_closed = lines_of(ref)
            fw_closed = sum(1 for f in flags if f)
            figures.append({"level": level, "valuesAtALevel": bool(np.any(z == level)),
                            "pieces": {"fieldwork": len(mine), "reference": len(ref)}, "largestEndDistance": worst,
                            "notInFieldwork": [list(p) for p in missing[:5]], "notInReference": [list(p) for p in extra[:5]],
                            "lines": {"fieldwork": len(got["lines"]), "reference": ref_lines},
                            "closed": {"fieldwork": fw_closed, "reference": ref_closed}, "saddles": n_saddles,
                            "faults": faults[:5],
                            "agrees": not missing and not extra and not faults and len(got["lines"]) == ref_lines and fw_closed == ref_closed})
        named = out.get("name", grid["name"]) == grid["name"]
        held = [f for f in figures if not f["valuesAtALevel"]]
        cases.append({"name": grid["name"], "nameMatches": named, "figures": figures, "held": len(held),
                      "agrees": named and bool(figures) and all(f["agrees"] for f in held)})
    held = [f for c in cases for f in c["figures"] if not f["valuesAtALevel"]]
    return {
        "check": "66-contour-lines",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "scikit-image": skimage.__version__, "numpy": np.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"pieces": f"the same pieces in every square, each matched once, both ends within {TOL} of a cell",
                      "lines": "the same number of lines and of closed lines at each level; each line two positions or more, "
                               "no piece of no length, and closed exactly where it returns to its start",
                      "labels": "each level labelled as asked, each grid named as its input",
                      "valuesAtALevel": "a level a cell's value equals is reported, not held to agree: scikit-image counts a corner above only when greater",
                      "nothingHeld": "no level held to agree is a divergence, not an agreement"},
        "cases": cases,
        "levelsHeld": len(held),
        "levelsReported": sum(len(c["figures"]) for c in cases),
        "notEstablished": [
            "That a line is where the ground is at that height: it is interpolated between cell centres.",
            "The saddle rule against a second implementation that settles saddles square by square: scikit-image fixes the rule for a grid, "
            "so each saddle square is run here on its own with the rule the mean asks for. That choice applies Fieldwork's stated rule.",
            "How a value exactly at a level is counted: scikit-image and Fieldwork differ by design, and that level is reported, not held to agree.",
            "How the lines are drawn: simplified and smoothed lines are not checked; the experiment measured how far they stray.",
        ],
        "agrees": bool(cases) and bool(held) and all(c["agrees"] for c in cases),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        good = sum(f["agrees"] for f in c["figures"])
        print(f"  {c['name'][:64]:64} {good}/{len(c['figures'])}, {c['held']} held")
        for f in c["figures"]:
            if not f["agrees"]:
                print("    ", {k: f[k] for k in ("level", "valuesAtALevel", "pieces", "lines", "closed", "saddles", "faults", "notInFieldwork", "notInReference")})
    print(f"  {report['levelsHeld']} of {report['levelsReported']} levels held to agree")
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
