"""Questions asked of the architecture map once it is on screen: what is affected if a subsystem changes, what it
depends on. Pure functions over the map model; nothing here reads the repo."""

from __future__ import annotations

from collections import defaultdict, deque

DIRECTIONS = ("breaks", "depends_on")


def subsystem_impact(map_model: dict, target: str, direction: str) -> dict:
    """Subsystems reached from `target` over import edges. "breaks": everything that imports it, directly or not
    (what a change here can break). "depends_on": everything it imports, directly or not. Exact: it follows the
    scan's import graph, not a name search."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}, got {direction!r}")
    ids = {n["id"] for n in map_model["nodes"]}
    if target not in ids:
        raise ValueError(f"unknown subsystem {target!r}")

    forward: dict[str, list[str]] = defaultdict(list)
    for edge in map_model["edges"]:
        near, far = (edge["b"], edge["a"]) if direction == "breaks" else (edge["a"], edge["b"])
        forward[near].append(far)

    distance: dict[str, int] = {}
    queue = deque([(target, 0)])
    seen = {target}
    while queue:
        node, hops = queue.popleft()
        for nxt in sorted(forward[node]):
            if nxt not in seen:
                seen.add(nxt)
                distance[nxt] = hops + 1
                queue.append((nxt, hops + 1))

    edges = [
        {"a": e["a"], "b": e["b"], "n": e["n"]} for e in map_model["edges"] if e["a"] in seen and e["b"] in seen
    ]
    return {
        "target": target,
        "direction": direction,
        "nodes": sorted(distance, key=lambda n: (distance[n], n)),
        "distance": distance,
        "edges": edges,
        "exact": True,
    }
