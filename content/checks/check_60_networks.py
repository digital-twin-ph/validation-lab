"""Check 60: Shape as a network against networkx.

Shape as a network makes a network from a table and hands on its nodes or its links. This check reads the step's own
nodes and links for five settings on one table, Hagelloch's 188 measles cases of 1861:

- **infections**: a directed link from each case's recorded infector to the case;
- **households**, full and fractional: children linked when they share a `family_ID`;
- **classes**, full and fractional: children linked when they share a `class`.

**Independent.** Each network is rebuilt here from the fixture's input rows with networkx, by the rules Fieldwork
states, read as the specification and not as its code:

- Links: one per pair named in the two columns, rows naming the same pair added, 1 a row; an empty end gives no link,
  and the other end is still a node. Directed keeps the order.
- Membership: a bipartite graph of members and groups; full counting is `bipartite.weighted_projected_graph` (the
  number of groups a pair share), fractional is `bipartite.collaboration_weighted_projected_graph` (each shared group
  of n members adds 1/(n-1), Newman 2001). A member with no group is a node with no link.
- Degree is networkx's (in plus out when directed); strength the weighted degree; components the connected, or
  weakly connected, components.

Criteria, fixed before running:

1. **Every link** present both ways, once only, with the same weight to 1e-9; for a membership table, each link's
   number of shared groups equal.
2. **Every node's** degree, in and out degree and number of groups exactly equal, its strength to 1e-9.
3. **The connected groups** the same partition of the nodes, and each node's group size exactly equal. How Fieldwork
   numbers its groups is not compared: a number names a group and measures nothing.

What this cannot establish: that a link from a shared group means contact, which is the data's question; the layout,
whose positions mean nothing a reader can measure and are not compared; and networks other than these five, the
literature's being check 61.

Design record: fieldwork/docs/experiments/241-shaping-data-as-networks.md
"""
import json
import pathlib
import platform
import sys
from datetime import datetime, timezone

import networkx as nx
from networkx.algorithms import bipartite

from .fixtures import load_fixture

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE.parent / "fixtures" / "network-hagelloch-001.json"
RESULT = HERE.parent / "results" / "check-60-networks.json"
TOLERANCE = 1e-9


def cell(row, column):
    return str(row.get(column) or "").strip()


def rebuild(rows, declared):
    """The network networkx makes from the rows: the graph, and each node's group count for a membership table."""
    if declared["shape"] == "links":
        graph = nx.DiGraph() if declared.get("directed") else nx.Graph()
        for row in rows:
            a, b = cell(row, declared["from"]), cell(row, declared["to"])
            for end in (a, b):
                if end:
                    graph.add_node(end)
            if a and b:
                weight = graph[a][b]["weight"] + 1 if graph.has_edge(a, b) else 1
                graph.add_edge(a, b, weight=weight)
        return graph, {}
    members, groups = set(), {}
    bip = nx.Graph()
    # A member listed twice in one group is one membership: a graph edge is added once.
    for row in rows:
        member, group = cell(row, declared["member"]), cell(row, declared["group"])
        if not member:
            continue
        members.add(member)
        bip.add_node(("m", member), bipartite=0)
        if group:
            bip.add_node(("g", group), bipartite=1)
            bip.add_edge(("m", member), ("g", group))
    nodes = [("m", m) for m in members]
    project = (bipartite.collaboration_weighted_projected_graph if declared.get("counting") == "fractional"
               else bipartite.weighted_projected_graph)
    projected = project(bip, nodes)
    graph = nx.relabel_nodes(projected, {n: n[1] for n in projected.nodes})
    # Each pair's shared groups, whichever way the weight is counted.
    shared = bipartite.weighted_projected_graph(bip, nodes)
    for a, b, d in shared.edges(data=True):
        graph[a[1]][b[1]]["shared"] = d["weight"]
    groups = {n[1]: bip.degree(n) for n in nodes}
    return graph, groups


def compare(case, rows):
    declared = case["declared"]
    graph, groups = rebuild(rows, declared)
    directed = graph.is_directed()
    divergences = []

    def close(a, b):
        return abs(float(a) - float(b)) <= TOLERANCE * max(1.0, abs(float(b)))

    def same(a, b):
        # A count is equal or it is not: compared as an integer, never within a tolerance.
        return float(a) == float(b) and float(b).is_integer()

    membership = declared["shape"] == "membership"
    fw_links, fw_shared = {}, {}
    for link in case["links"]:
        key = (link["source"], link["target"]) if directed else frozenset((link["source"], link["target"]))
        if key in fw_links:
            divergences.append({"link": sorted(key) if not directed else list(key), "what": "given more than once by Fieldwork"})
        fw_links[key] = float(link["weight"])
        if membership:
            fw_shared[key] = link.get("groups")
    nx_links = {((a, b) if directed else frozenset((a, b))): d for a, b, d in graph.edges(data=True)}
    for key in set(fw_links) | set(nx_links):
        name = sorted(key) if not directed else list(key)
        if key not in fw_links or key not in nx_links or not close(fw_links[key], nx_links[key]["weight"]):
            divergences.append({"link": name, "fieldwork": fw_links.get(key),
                                "networkx": nx_links[key]["weight"] if key in nx_links else None})
        elif membership and (fw_shared[key] is None or not same(fw_shared[key], nx_links[key]["shared"])):
            divergences.append({"link": name, "measure": "groups", "fieldwork": fw_shared[key], "networkx": nx_links[key]["shared"]})
    components = list(nx.weakly_connected_components(graph) if directed else nx.connected_components(graph))
    size = {n: len(c) for c in components for n in c}
    fw_groups = {}
    for node in case["nodes"]:
        n = node["id"]
        if n not in graph:
            divergences.append({"node": n, "what": "in Fieldwork's nodes, not in networkx's"})
            continue
        want = {"degree": graph.degree(n), "strength": graph.degree(n, weight="weight"), "component_size": size[n]}
        if directed:
            want.update(in_degree=graph.in_degree(n), out_degree=graph.out_degree(n))
        if groups:
            want["groups"] = groups[n]
        for k, v in want.items():
            if k not in node or not (close(node[k], v) if k == "strength" else same(node[k], v)):
                divergences.append({"node": n, "measure": k, "fieldwork": node.get(k), "networkx": v})
        fw_groups.setdefault(node["component"], set()).add(n)
    if len({node["id"] for node in case["nodes"]}) != len(case["nodes"]):
        divergences.append({"what": "a node given more than once by Fieldwork"})
    if len(case["nodes"]) != graph.number_of_nodes():
        divergences.append({"what": "nodes", "fieldwork": len(case["nodes"]), "networkx": graph.number_of_nodes()})
    if sorted(map(sorted, fw_groups.values())) != sorted(map(sorted, components)):
        divergences.append({"what": "connected groups are not the same partition",
                            "fieldwork": len(fw_groups), "networkx": len(components)})
    return {"name": case["name"], "nodes": graph.number_of_nodes(), "links": graph.number_of_edges(),
            "components": len(components), "largest": max((len(c) for c in components), default=0),
            "divergences": divergences}


def run(fixture_path: pathlib.Path = FIXTURE) -> dict:
    fixture, digest = load_fixture(fixture_path)
    rows = fixture["input"]["cases"]
    results = [compare(case, rows) for case in fixture["output"]["cases"]]
    return {
        "check": "60-networks",
        "ranAt": datetime.now(timezone.utc).isoformat(),
        "environment": {"runtime": f"{platform.python_implementation()} {platform.python_version()} on {platform.system()} {platform.machine()}",
                        "isPyodide": sys.platform == "emscripten", "networkx": nx.__version__},
        "fixture": {"id": fixture["fixtureId"], "sha256": digest, "application": fixture["application"], "operation": fixture["operation"]},
        "criterion": {"links": "every link present both ways and once only, the same weight to 1e-9; a membership link's shared groups equal",
                      "nodes": "degree, in and out degree and groups exactly equal for every node, strength to 1e-9",
                      "components": "the same partition into connected groups, each node's group size exactly equal; the groups' numbering not compared"},
        "cases": [{k: v for k, v in r.items() if k != "divergences"} | {"agrees": not r["divergences"]} for r in results],
        "divergences": [d | {"case": r["name"]} for r in results for d in r["divergences"]],
        "notEstablished": ["That a link from a shared group means contact: the data's question, not the step's.",
                           "The layout: its positions mean nothing a reader can measure and are not compared.",
                           "Networks other than these five; the literature example's co-authorship network is check 61.",
                           "Branches Hagelloch does not reach: every child is in one household and one class, so no pair shares "
                           "two groups and no member is listed twice in a group; no group value is empty; no infector-case pair "
                           "is repeated, so no weights are added; and no link table is undirected. Check 61, on the literature, "
                           "reaches pairs sharing several groups and a member listed twice in a group."],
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
