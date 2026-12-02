"""Check 56: Transmission chains against networkx.

Transmission chains adds four columns to each case: `chain`, the case its chain starts with; `generation`, links from
that case; `offspring`, the cases it is the recorded source of; `chain_size`, the cases in its chain. Checks 43 and 44
recompute the offspring counts and the tree Chart draws; this one reads the step's own output, on the MERS example's
line list as the workflow carries it.

**Independent.** The graph is built here from the fixture's input rows with networkx: an edge from each case's
recorded source to the case, where the source is held and is not the case itself. The rules Fieldwork states, read
here as the specification, not as its code:

- A case's source is the first one recorded for it; a later row naming another is counted, not followed.
- A chain starts with each case naming no source, a source the table does not hold, or itself.
- A case that cannot reach such a start by following sources, because it is in a loop of sources or below one,
  starts a chain of its own, of one case.
- Generation is the length of the path from the chain's first case; chain size the first case and all it reaches.

Criteria, fixed before running:

1. **Every case's four values** equal, exactly.
2. **The chains**: as many, each of the same size.
3. **Rows with no case id** get no values, and are as many.

What this cannot establish: that the recorded sources are right, which is the data's question, not the step's; and the
order of cases within a chain, which only the drawing uses.

Design record: fieldwork/docs/experiments/216-each-case-its-chain.md
"""
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import networkx as nx

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "chains-mers-001.json"
RESULT = HERE.parent / "results" / "check-56-transmission-chains.json"


def recompute(rows, id_column, parent_column, none_value):
    source, order = {}, []
    for row in rows:
        case = str(row["key"].get(id_column) or "").strip()
        if not case:
            continue
        written = str(row["key"].get(parent_column) or "").strip()
        parent = "" if none_value and written == none_value.strip() else written
        if case not in source:
            source[case] = parent
            order.append(case)
        elif parent and not source[case]:
            source[case] = parent
    graph = nx.DiGraph()
    graph.add_nodes_from(order)
    for case, parent in source.items():
        if parent and parent in source and parent != case:
            graph.add_edge(parent, case)
    starts = [c for c in order if graph.in_degree(c) == 0]
    reached = set()
    values = {}
    for start in starts:
        depth = nx.single_source_shortest_path_length(graph, start)
        reached.update(depth)
        for case, generation in depth.items():
            values[case] = {"chain": start, "generation": generation, "chain_size": len(depth)}
    # IN A LOOP OR BELOW ONE: nothing reached them from a start; each is a chain of one.
    for case in order:
        if case not in reached:
            values[case] = {"chain": case, "generation": 0, "chain_size": 1}
    for case in order:
        values[case]["offspring"] = sum(1 for child in graph.successors(case)
                                        if child in reached and values[child]["chain"] == values[case]["chain"]
                                        and values[child]["generation"] == values[case]["generation"] + 1)
    chains = {}
    for v in values.values():
        chains[v["chain"]] = v["chain_size"]
    return values, chains


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    declared, out = fixture["declaredParameters"], fixture["output"]
    rows = fixture["input"]["table"]["rows"]
    values, chains = recompute(rows, declared["id"], declared["parent"], declared.get("none"))
    divergences = []
    unidentified = 0
    for row in out["rows"]:
        case = str(row["key"].get(declared["id"]) or "").strip()
        got = {k: row["key"][k] for k in ("chain", "generation", "offspring", "chain_size")}
        if not case:
            unidentified += 1
            if any(got.values()):
                divergences.append({"what": "a row with no case id", "fieldwork": got})
            continue
        want = {k: str(v) for k, v in values[case].items()}
        if got != {k: want[k] for k in got}:
            divergences.append({"case": case, "fieldwork": got, "networkx": want})
    sizes = sorted(chains.values(), reverse=True)
    fw_sizes = sorted(out["chainSizes"], reverse=True)
    if sizes != fw_sizes:
        divergences.append({"what": "chain sizes", "fieldwork": fw_sizes[:10], "networkx": sizes[:10]})
    if unidentified != out["unidentified"]:
        divergences.append({"what": "rows with no case id", "fieldwork": out["unidentified"], "counted": unidentified})
    return {
        "check": "56-transmission-chains",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "networkx": nx.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"cases": "chain, generation, offspring and chain size equal for every case",
                      "chains": "as many chains, of the same sizes", "unidentified": "rows with no case id get no values"},
        "cases": len(values), "chains": len(chains), "largest": sizes[:3], "unidentified": unidentified,
        "divergences": divergences,
        "notEstablished": ["That the recorded sources are right: the data's question, not the step's.",
                           "The order of cases within a chain, which only the drawing uses."],
        "agrees": not divergences,
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES", f"{report['cases']} cases, {report['chains']} chains, largest {report['largest']}")
    for d in report["divergences"][:10]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
