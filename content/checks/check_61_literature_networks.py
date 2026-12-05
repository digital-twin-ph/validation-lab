"""Check 61: Shape as a network on the literature, against networkx.

Check 60 compared Shape as a network with networkx on Hagelloch, where every child is in one household and one class.
The literature reaches what Hagelloch could not: authors who share several works, groups of up to 139 members, and
members compared by a second identifier or by name. This check reads the step's own networks for four settings:

- **coauthors**, full and fractional: the open-access epidemiology journals example, 191,818 authorships of 25,634
  works; an author is compared by ORCID, else by name. Its 1.25 million links are given as digests (below).
- **authors-second-identifier**: Fieldwork's recording of OpenAlex for Ebola, bats and mining, 49 authorships of 5
  works; an author is compared by ORCID, else by OpenAlex's author ID, else by name.
- **institutions-second-identifier**: the same works' first institution of each author, compared by ROR, else by
  OpenAlex's institution ID, an authorship with neither left out; counted fractionally.

**Independent.** Each network is rebuilt here with networkx from the fixture's input rows, by the rules Fieldwork
states, read as the specification and not as its code:

- A member is its identifier where that is not empty; else its second identifier, where one is declared and not empty;
  else its name, unless members with no identifier are declared left out. The three are kept apart, so a name never
  meets an identifier that happens to read the same.
- Two members are linked when they share a group: full counting is `bipartite.weighted_projected_graph`, fractional is
  `bipartite.collaboration_weighted_projected_graph` (Newman 2001). A member's groups are the distinct groups it is in.
- Degree, strength (the weighted degree) and the size of each node's connected group are networkx's.

**The digests.** For the two large networks the fixture gives, for the nodes and for the links, the number of lines
and the SHA-256 of the lines sorted and joined by newlines. A node line is its id, groups, degree, strength to nine
decimals and the size of its connected group; a link line is its two ends in text order, its weight to nine decimals
and its number of shared groups; separated by tabs. Text order is UTF-16's, as Fieldwork's sort gives it. The lines
are written here from networkx's graph and digested the same way. Nine decimals hold two orders of adding the same
fractions to one line; a digest says whether every line agrees, not which line does not, so where one differs the
counts and the small networks are where to look.

Criteria, fixed before running:

1. **The large networks**: the numbers of nodes, links, connected groups, the largest group and isolated nodes equal;
   the node lines' and the link lines' digests equal.
2. **The small networks**: every link present both ways, once only, its weight to 1e-9 and its shared groups exactly;
   every node's groups, degree and group size exactly, its strength to 1e-9, and what it was compared by the same.
3. **How each member was compared**: the numbers of nodes compared by identifier, by second identifier and by name,
   and of rows left out, equal, as the step's receipt counts them.

What this cannot establish: that two authors sharing a name are one person, or that one person under two names is
two (the source's question, said by the step's counts); the layout; and networks other than these four.

Design record: fieldwork/docs/experiments/241-shaping-data-as-networks.md
"""
import hashlib
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import networkx as nx
from networkx.algorithms import bipartite

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "network-literature-001.json"
RESULT = HERE.parent / "results" / "check-61-literature-networks.json"
TOLERANCE = 1e-9


def cell(row, column):
    return str(row.get(column) or "").strip() if column else ""


def utf16(text):
    """Text order as JavaScript's sort gives it: by UTF-16 code units."""
    return text.encode("utf-16-be")


def member_of(row, declared):
    """The member a row names, as (how it was compared, its value), or None where it is left out."""
    first = cell(row, declared["member"])
    if first:
        return (declared["member"], first)
    second = cell(row, declared.get("thenBy"))
    if second:
        return (declared["thenBy"], second)
    name = cell(row, declared.get("name"))
    if name and declared.get("noIdentifier", "name") == "name":
        return (declared["name"], name)
    return None


def rebuild(rows, declared):
    """networkx's network from the rows: the graph keyed by member, each member's groups, how each was compared."""
    bip = nx.Graph()
    members = set()
    for row in rows:
        member = member_of(row, declared)
        if member is None:
            continue
        members.add(member)
        bip.add_node(("m", member), bipartite=0)
        group = cell(row, declared["group"])
        if group:
            bip.add_node(("g", group), bipartite=1)
            bip.add_edge(("m", member), ("g", group))
    nodes = [("m", m) for m in members]
    project = (bipartite.collaboration_weighted_projected_graph if declared.get("counting") == "fractional"
               else bipartite.weighted_projected_graph)
    graph = project(bip, nodes)
    shared = bipartite.weighted_projected_graph(bip, nodes)
    for a, b, d in shared.edges(data=True):
        graph[a][b]["shared"] = d["weight"]
    groups = {n: bip.degree(n) for n in nodes}
    return graph, groups


def measures(graph, groups):
    """Each node's measures and each link's, keyed by the member's value, as the step names them."""
    components = list(nx.connected_components(graph))
    size = {n: len(c) for c in components for n in c}
    nodes = {n[1][1]: {"compared_by": n[1][0], "groups": groups[n], "degree": graph.degree(n),
                       "strength": graph.degree(n, weight="weight"), "component_size": size[n]} for n in graph.nodes}
    links = {frozenset((a[1][1], b[1][1])): {"weight": d["weight"], "groups": d["shared"]} for a, b, d in graph.edges(data=True)}
    return nodes, links, components


def counts_of(rows, declared, graph, components):
    """As the step's receipt names them: nodes compared by identifier, by second identifier and by name
    (fw:nodesByIdentifier, fw:nodesBySecondIdentifier, fw:nodesByName), and rows left out (fw:rowsLeftOut)."""
    left_out = sum(1 for row in rows if member_of(row, declared) is None)
    how = [n[1][0] for n in graph.nodes]
    by = {"byIdentifier": how.count(declared["member"]),
          "bySecond": how.count(declared["thenBy"]) if declared.get("thenBy") else 0,
          "byName": how.count(declared["name"]) if declared.get("name") else 0, "leftOut": left_out}
    return {"nodes": graph.number_of_nodes(), "links": graph.number_of_edges(), "components": len(components),
            "largest": max((len(c) for c in components), default=0),
            "isolated": sum(1 for n in graph.nodes if graph.degree(n) == 0)} | by


def digest(lines):
    ordered = sorted(lines, key=utf16)
    return {"lines": len(ordered), "sha256": hashlib.sha256("\n".join(ordered).encode("utf-8")).hexdigest()}


def compare_large(case, rows):
    declared = case["declared"]
    graph, groups = rebuild(rows, declared)
    nodes, links, components = measures(graph, groups)
    divergences = []
    counted = counts_of(rows, declared, graph, components)
    for key, value in counted.items():
        if case["counts"].get(key) != value:
            divergences.append({"count": key, "fieldwork": case["counts"].get(key), "networkx": value})
    node_lines = [f"{n}\t{m['groups']}\t{m['degree']}\t{m['strength']:.9f}\t{m['component_size']}" for n, m in nodes.items()]
    link_lines = []
    for ends, m in links.items():
        a, b = sorted(ends, key=utf16) if len(ends) == 2 else (next(iter(ends)),) * 2
        link_lines.append(f"{a}\t{b}\t{m['weight']:.9f}\t{m['groups']}")
    for what, lines in (("nodes", node_lines), ("links", link_lines)):
        mine = digest(lines)
        if mine != case[what]:
            divergences.append({"digest": what, "fieldwork": case[what], "networkx": mine})
    return {"name": case["name"], **{k: counted[k] for k in ("nodes", "links", "components", "largest")},
            "divergences": divergences}


def compare_small(case, rows):
    declared = case["declared"]
    graph, groups = rebuild(rows, declared)
    nodes, links, components = measures(graph, groups)
    divergences = []

    def close(a, b):
        return abs(float(a) - float(b)) <= TOLERANCE * max(1.0, abs(float(b)))

    def same(a, b):
        return float(a) == float(b) and float(b).is_integer()

    counted = counts_of(rows, declared, graph, components)
    for key, value in counted.items():
        if case["counts"].get(key) != value:
            divergences.append({"count": key, "fieldwork": case["counts"].get(key), "networkx": value})
    seen = set()
    for link in case["links"]:
        key = frozenset((link["source"], link["target"]))
        if key in seen:
            divergences.append({"link": sorted(key), "what": "given more than once by Fieldwork"})
        seen.add(key)
        want = links.get(key)
        if want is None:
            divergences.append({"link": sorted(key), "what": "in Fieldwork's links, not in networkx's"})
        elif not close(link["weight"], want["weight"]) or not same(link["groups"], want["groups"]):
            divergences.append({"link": sorted(key), "fieldwork": [link["weight"], link["groups"]],
                                "networkx": [want["weight"], want["groups"]]})
    for key in set(links) - seen:
        divergences.append({"link": sorted(key), "what": "in networkx's links, not in Fieldwork's"})
    given = set()
    for node in case["nodes"]:
        n = node["id"]
        if n in given:
            divergences.append({"node": n, "what": "given more than once by Fieldwork"})
        given.add(n)
        want = nodes.get(n)
        if want is None:
            divergences.append({"node": n, "what": "in Fieldwork's nodes, not in networkx's"})
            continue
        for k, v in want.items():
            ok = node.get(k) == v if k == "compared_by" else close(node[k], v) if k == "strength" else same(node[k], v)
            if not ok:
                divergences.append({"node": n, "measure": k, "fieldwork": node.get(k), "networkx": v})
    for n in set(nodes) - given:
        divergences.append({"node": n, "what": "in networkx's nodes, not in Fieldwork's"})
    return {"name": case["name"], **{k: counted[k] for k in ("nodes", "links", "components", "largest")},
            "divergences": divergences}


def coauthor_rows(compact):
    strings, columns = compact["strings"], compact["columns"]
    return [dict(zip(columns, (strings[int(i)] for i in line.split(" ")))) for line in compact["rows"].split("\n")]


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest_ = load_fixture(fixture_path)
    large_rows = coauthor_rows(fixture["input"]["coauthors"])
    small_rows = fixture["input"]["literature"]
    results = ([compare_large(case, large_rows) for case in fixture["output"]["large"]]
               + [compare_small(case, small_rows) for case in fixture["output"]["small"]])
    return {
        "check": "61-literature-networks",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "networkx": nx.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest_, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"large": "nodes, links, connected groups, the largest and isolated nodes equal; the digests of the node lines and the link lines equal",
                      "small": "every link once, its weight to 1e-9 and its shared groups exactly; every node's groups, degree and group size exactly, its strength to 1e-9, what it was compared by the same",
                      "compared": "the nodes compared by identifier, by second identifier and by name, and the rows left out, equal"},
        "cases": [{k: v for k, v in r.items() if k != "divergences"} | {"agrees": not r["divergences"]} for r in results],
        "divergences": [d | {"case": r["name"]} for r in results for d in r["divergences"]],
        "notEstablished": ["That two authors sharing a name are one person, or one person under two names two: the source's question.",
                           "The layout: its positions mean nothing a reader can measure and are not compared.",
                           "Which line differs, where a digest does: a digest says whether all agree.",
                           "A second identifier for institutions: every institution in the recording has a ROR, so none is compared by OpenAlex's ID.",
                           "Networks other than these four."],
        "agrees": all(not r["divergences"] for r in results),
    }


if __name__ == "__main__":
    report = run()
    RESULT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("AGREES" if report["agrees"] else "DIVERGES")
    for c in report["cases"]:
        print(f"  {c['name']}: {c['nodes']} nodes, {c['links']} links, {c['components']} groups, largest {c['largest']}",
              "agrees" if c["agrees"] else "DIVERGES")
    for d in report["divergences"][:10]:
        print("  DIVERGES", d)
    print(f"Wrote {RESULT.relative_to(HERE.parent.parent)}")
