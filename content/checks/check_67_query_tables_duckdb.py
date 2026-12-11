"""Check 67: Query tables with SQL against DuckDB.

Query tables with SQL runs one SELECT (or WITH ... SELECT) over the tables connected to it, in SQLite (sql.js), and gives
its rows as a table. SQLite is not a reference for itself: running the same query in the same engine shows only that
the engine ran. So the query is run again here in DuckDB, by other authors, on the rows Fieldwork handed SQLite.

The rules Fieldwork states, read here as the specification:

- Each table is handed to SQLite as As SQL shows it, under its step's label: one row per record, key columns as text
  (an empty key ''), columns of numbers as numbers (an empty cell NULL).
- The result's columns: a column whose every value is a number or empty, and at least one a number, is a column of
  numbers; any other is a key, its NULL written ''. Rows in the order the query returns them.

How each figure is recomputed: DuckDB, on a database holding the fixture's tables as Fieldwork handed them. A key column
is VARCHAR and a column of numbers DOUBLE, as Fieldwork declares them TEXT and REAL in SQLite (REAL is 8 bytes there). The query is run verbatim. The result's columns are typed by Fieldwork's rule, here.

Two kinds of query, fixed in the fixture before running:

- PORTABLE: queries that mean the same in both engines. They must agree.
- DIALECT: the differences measured in Fieldwork's docs/audits/sqlite-and-duckdb-sql.md, and REAL's precision, written
  so the check records each one as a finding about the engines. They are not counted for or against Fieldwork. A
  dialect query that no longer differs is recorded too.

Criteria, fixed before running, for each portable query: the same columns; the same columns typed as numbers; the same
number of rows, in the same order; each key the same text; each number within 1e-12 relative (1e-12 absolute near 0);
NULL where the other has NULL.

What this cannot establish: that a query is right for its question (a join on a key with stray spaces runs and drops
rows); that the rows Fieldwork handed SQLite are the file's (that is the four table steps' As SQL, checked in
Fieldwork's own tests); any query beyond these; or anything about real data, since these tables are made up.

Design record: fieldwork/docs/experiments/248 (a table from another by a SQL query), its D8.
"""
import decimal
import math
import pathlib
import platform
import sys
from datetime import datetime, timezone

import duckdb

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "query-tables-001.json"
RESULT = HERE.parent / "results" / "check-67-query-tables-duckdb.json"

REL, ABS = 1e-12, 1e-12


def as_number(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, bool):
        return int(v)
    return v


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if not (is_number(a) and is_number(b)):
        return False
    return abs(a - b) <= max(ABS, REL * abs(b))


def database(tables: dict) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for name, t in tables.items():
        numbers = set(t["numbers"])
        types = ["DOUBLE" if c in numbers else "VARCHAR" for c in t["columns"]]
        con.execute(f"CREATE TABLE {ident(name)} (" + ", ".join(f"{ident(c)} {ty}" for c, ty in zip(t["columns"], types)) + ")")
        if t["rows"]:
            con.executemany(f"INSERT INTO {ident(name)} VALUES (" + ", ".join("?" for _ in t["columns"]) + ")", t["rows"])
    return con


def reference(con, query: str) -> dict:
    """DuckDB's rows, its columns typed by Fieldwork's rule: every value a number or NULL, at least one a number."""
    try:
        rel = con.execute(query)
    except duckdb.Error as refused:
        return {"refused": str(refused)}
    columns = [d[0] for d in rel.description]
    rows = [[as_number(v) for v in r] for r in rel.fetchall()]
    numbers = [c for i, c in enumerate(columns)
               if any(r[i] is not None for r in rows) and all(r[i] is None or is_number(r[i]) for r in rows)]
    keyed = set(columns) - set(numbers)
    rows = [["" if (columns[i] in keyed and v is None) else (str(v) if columns[i] in keyed else v)
             for i, v in enumerate(r)] for r in rows]
    return {"columns": columns, "numbers": numbers, "rows": rows}


def compare(fw: dict, ref: dict) -> list:
    figures = []

    def add(what, a, b, agrees):
        figures.append({"what": what, "fieldwork": a, "reference": b, "agrees": bool(agrees)})

    if "refused" in ref:
        add("DuckDB ran the query", "ran", ref["refused"], False)
        return figures
    add("columns", sorted(fw["columns"]), sorted(ref["columns"]), sorted(fw["columns"]) == sorted(ref["columns"]))
    add("columns of numbers", sorted(fw["numbers"]), sorted(ref["numbers"]), sorted(fw["numbers"]) == sorted(ref["numbers"]))
    add("rows", len(fw["rows"]), len(ref["rows"]), len(fw["rows"]) == len(ref["rows"]))
    if sorted(fw["columns"]) != sorted(ref["columns"]) or len(fw["rows"]) != len(ref["rows"]):
        return figures
    at = [ref["columns"].index(c) for c in fw["columns"]]
    numbers = set(fw["numbers"])
    worst, differing = 0.0, []
    for k, (a_row, b_row) in enumerate(zip(fw["rows"], ref["rows"])):
        for c, a, j in zip(fw["columns"], a_row, at):
            b = b_row[j]
            same = close(a, b) if c in numbers else (isinstance(a, str) and isinstance(b, str) and a == b)
            if c in numbers and is_number(a) and is_number(b) and b != 0:
                worst = max(worst, abs(a - b) / abs(b))
            if not same:
                differing.append({"row": k + 1, "column": c, "fieldwork": a, "duckdb": b})
    add("every value, row by row", f"worst relative difference {worst:.1e}",
        f"{len(differing)} differing" if differing else "DuckDB's rows", not differing)
    if differing:
        figures[-1]["differing"] = differing[:20]
    return figures


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    tables = fixture["input"]["tables"]
    outs = fixture["output"]["cases"]
    con = database(tables)
    cases, findings = [], []
    try:
        if not [c for c in outs if c["kind"] == "portable"]:
            cases.append({"name": "the cases", "figures": [{"what": "portable queries in the fixture", "fieldwork": 0,
                          "reference": "at least 1", "agrees": False}], "agrees": False})
        for c in outs:
            ref = reference(con, c["query"])
            figures = compare(c["result"], ref)
            same = all(f["agrees"] for f in figures)
            if c["kind"] == "portable":
                cases.append({"name": c["name"], "query": c["query"], "tables": c["tables"], "figures": figures, "agrees": same})
            elif c["kind"] == "dialect":
                findings.append({"name": c["name"], "query": c["query"], "why": c.get("why"),
                                 "differs": not same, "sqlite": c["result"], "duckdb": ref})
            else:
                raise ValueError(f"a query kind this check does not know: {c['kind']!r}")
    finally:
        con.close()
    return {
        "check": "67-query-tables-duckdb",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "duckdb": duckdb.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"],
                    "operation": fixture["operation"], "engine": fixture["declaredParameters"]["engine"]},
        "criterion": {"portable": "the same columns and columns of numbers; the same rows in the same order; each key the "
                                  f"same text; each number within {REL} relative ({ABS} absolute near 0); NULL for NULL",
                      "dialect": "recorded as findings about the engines, not counted"},
        "cases": cases,
        "dialectFindings": {"note": "Queries whose meaning differs between SQLite and DuckDB, as measured in Fieldwork's "
                                    "docs/audits/sqlite-and-duckdb-sql.md. 'differs' says whether the two engines gave "
                                    "different rows here. Not counted against Fieldwork.", "queries": findings},
        "notEstablished": [
            "That a query is right for its question: a join on a key with stray spaces runs, and drops rows.",
            "That the rows Fieldwork handed SQLite are the file's: that is the table steps' As SQL, checked in Fieldwork's "
            "own tests.",
            "Any query beyond these, or a real table: these are made up.",
            "A whole-number column's own division: Fieldwork declares every column of numbers REAL, so SQLite divides "
            "them as fractions; a count over a count still divides as whole numbers, as the dialect query shows.",
        ],
        "agrees": bool(cases) and all(c["agrees"] for c in cases),
    }


if __name__ == "__main__":
    import json
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        bad = [f for f in c["figures"] if not f["agrees"]]
        print(f"  {c['name']:70} {len(c['figures']) - len(bad)}/{len(c['figures'])}")
        for f in bad:
            print("    DIVERGES", f)
    for f in report["dialectFindings"]["queries"]:
        print(f"  dialect: {f['name']:60} {'differs' if f['differs'] else 'SAME in both'}")
