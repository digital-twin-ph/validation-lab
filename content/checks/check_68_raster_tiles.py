"""Check 68: Raster input's tiles laid side by side, against rasterio's merge.

Raster input release 0.19.0 reads several GeoTIFF files as tiles: the files reaching the study area are chosen, and
their cells over the area are laid side by side into one window, at their own cells. The rules Fieldwork states, read
here as the specification:

- A file is chosen where its bounds reach the study area's bounding box widened by `padding` cells: strictly
  overlapping, so a file sharing only an edge with the box is not chosen.
- The window is the smallest whole-cell rectangle on the files' grid covering the widened box, cut to the rectangle
  holding the chosen files.
- Each file's cells are laid in the order the files are listed; a cell keeps the value of the last file giving one,
  and a file's no data (-9999) never covers a value. A cell no file gives a value has no value.

How each part is recomputed:

- **The files**: each is written here as a GeoTIFF by rasterio, from the cells the fixture declares, and opened again.
- **Which files are chosen**: shapely, each file's box against the widened area box, by `intersection(...).area > 0`.
- **The window**: rasterio's `windows.from_bounds` over the rectangle holding the chosen files, its offsets rounded down
  and its far edges up, cut to that rectangle. This is the stated rule, applied with rasterio's arithmetic.
- **The cells**: rasterio's `merge.merge`, over the window's bounds, `method="last"`, which copies a file's cell where
  that file has a value and leaves the cell as it was where it has none.

Criteria, fixed before running: the same files chosen, in order; the same window, origin and bounds within 1e-9
degrees, the same width and height; every cell the same value exactly (float32 both sides), no value where the other has none.

What this cannot establish: that a real file's header is read as rasterio reads it beyond these made-up GeoTIFFs; that
tiles on grids offset by part of a cell, or of different cell sizes, are handled (Fieldwork refuses them, and that is
held by its own tests); anything about a study area that is not a rectangle beyond its bounding box, since the window
is the box's.

Design record: fieldwork/docs/widgets/raster_input.md, History 0.19.0.
"""
import json
import math
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from .fixtures import load_fixture

import numpy as np
import rasterio
import rasterio.merge
import rasterio.windows
import shapely
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "raster-tiles-001.json"
RESULT = HERE.parent / "results" / "check-68-raster-tiles.json"


def open_file(memories: list, f: dict):
    """The declared cells written as a GeoTIFF by rasterio and opened again."""
    data = np.array(f["values"], dtype="float32").reshape(f["height"], f["width"])
    memory = MemoryFile()
    memories.append(memory)
    with memory.open(driver="GTiff", width=f["width"], height=f["height"], count=1, dtype="float32", crs="EPSG:4326",
                     transform=from_origin(f["west"], f["north"], f["cell"], f["cell"]), nodata=f["noData"]) as out:
        out.write(data, 1)
    return memory.open()


def check_case(case: dict, fw: dict) -> dict:
    memories, opened = [], []
    try:
        for f in case["files"]:
            opened.append((f, open_file(memories, f)))
        cell = case["files"][0]["cell"]
        pad = case["padding"] * cell
        w, s, e, n = shapely.geometry.shape(case["area"]).bounds
        widened = shapely.geometry.box(w - pad, s - pad, e + pad, n + pad)
        chosen = [(f, d) for f, d in opened if widened.intersection(shapely.geometry.box(*d.bounds)).area > 0]
        names = [f["name"] for f, _ in chosen]
        if not chosen:
            return {"name": case["name"], "chosen": names, "fieldworkChosen": fw["chosen"], "chosenAgree": False,
                    "windowAgrees": False, "cells": 0, "noValue": 0, "differingCells": None, "firstDiffering": None,
                    "agrees": False, "why": "no file reaches the area here"}
        west = min(d.bounds.left for _, d in chosen)
        north = max(d.bounds.top for _, d in chosen)
        east = max(d.bounds.right for _, d in chosen)
        south = min(d.bounds.bottom for _, d in chosen)
        union = from_origin(west, north, cell, cell)
        width, height = round((east - west) / cell), round((north - south) / cell)
        win = rasterio.windows.from_bounds(w - pad, s - pad, e + pad, n + pad, transform=union)
        c0, r0 = max(0, math.floor(win.col_off + 1e-9)), max(0, math.floor(win.row_off + 1e-9))
        c1 = min(width, math.ceil(win.col_off + win.width - 1e-9))
        r1 = min(height, math.ceil(win.row_off + win.height - 1e-9))
        left, top = west + c0 * cell, north - r0 * cell
        right, bottom = west + c1 * cell, north - r1 * cell
        merged, transform = rasterio.merge.merge([d for _, d in chosen], bounds=(left, bottom, right, top), res=cell,
                                                 method="last", nodata=np.nan)
        band = merged[0]
        ref = [None if math.isnan(v) else float(v) for v in band.ravel()]
        got = fw["values"]
        # THE FAR EDGES TOO (review of PR #19): origin, width and height alone do not hold the cell size.
        bounds = [transform.c, transform.f + band.shape[0] * transform.e, transform.c + band.shape[1] * transform.a, transform.f]
        window_agrees = (abs(transform.c - fw["window"]["origin"][0]) <= 1e-9
                         and abs(transform.f - fw["window"]["origin"][1]) <= 1e-9
                         and len(fw["window"].get("bounds", [])) == 4
                         and all(abs(a - b) <= 1e-9 for a, b in zip(bounds, fw["window"]["bounds"]))
                         and band.shape == (fw["window"]["height"], fw["window"]["width"]))

        def same(a, b):
            # STRICTLY NUMERIC (review of PR #19): Python takes 1.0 == True; a boolean is not a cell value.
            if a is None or b is None:
                return a is None and b is None
            return not isinstance(b, bool) and isinstance(b, (int, float)) and a == b

        differing = [i for i, (a, b) in enumerate(zip(ref, got)) if not same(a, b)] if len(ref) == len(got) else None
        return {"name": case["name"], "chosen": names, "fieldworkChosen": fw["chosen"],
                "chosenAgree": names == fw["chosen"],
                "window": {"rasterio": {"origin": [transform.c, transform.f], "bounds": bounds, "width": int(band.shape[1]),
                                        "height": int(band.shape[0])},
                           "fieldwork": fw["window"]},
                "windowAgrees": bool(window_agrees),
                "cells": len(ref), "noValue": sum(v is None for v in ref),
                "differingCells": None if differing is None else len(differing),
                "firstDiffering": None if not differing else [
                    {"cell": i, "rasterio": ref[i], "fieldwork": got[i]} for i in differing[:10]],
                "agrees": bool(names == fw["chosen"] and window_agrees and differing == [])}
    finally:
        for _, d in opened:
            d.close()
        for m in memories:
            m.close()


def run(path: Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(path)
    inputs, outputs = fixture["input"]["cases"], fixture["output"]["cases"]
    if [c["name"] for c in inputs] != [c["name"] for c in outputs]:
        raise SystemExit("The fixture's input and output cases are not the same cases.")
    cases = [check_case(c, o) for c, o in zip(inputs, outputs)]
    return {
        "check": "68-raster-tiles",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "rasterio": rasterio.__version__,
                        "gdal": rasterio.__gdal_version__, "shapely": shapely.__version__, "numpy": np.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"],
                    "operation": fixture["operation"]},
        "criterion": "the same files chosen, in order; the same window, origin and bounds within 1e-9 degrees, width and height; "
                     "every cell the same value exactly, no value where the other has none",
        "cases": cases,
        "notEstablished": [
            "That a real file's header is read as rasterio reads it, beyond these made-up GeoTIFFs.",
            "Tiles on grids offset by part of a cell, or of different cell sizes: Fieldwork refuses them, held by its own tests.",
            "Anything about a study area that is not a rectangle beyond its bounding box: the window is the box's.",
        ],
        "agrees": bool(cases) and all(c["agrees"] for c in cases),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        print(f"  {c['name'][:70]:70} chosen {'=' if c.get('chosenAgree') else '≠'}  window {'=' if c.get('windowAgrees') else '≠'}  "
              f"cells differing {c.get('differingCells')} of {c.get('cells')}")
