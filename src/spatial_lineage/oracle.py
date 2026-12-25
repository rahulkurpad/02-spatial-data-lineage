"""Reference implementation over a materialized visible subgraph, plus two naive (leaky) strategies.

The oracle first builds the subgraph a principal is entitled to see, then answers queries on that
subgraph only, with deliberately simple level-synchronous set arithmetic that shares no code with the
production stores. It is the correctness reference for policy-filtered results.
"""

from __future__ import annotations

from . import geo
from .model import LINEAGE_EDGES, T_VERSION, USED, NodeNotFound, Principal


def _axes(poly):
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        yield (y1 - y2, x2 - x1)


def _convex_overlap(a, b) -> bool:
    """Separating-axis test for two convex polygons (touching counts as overlap). Windows are convex but about 6% of
    the catalogue footprints are slightly non-convex, where this test can only over-report overlap. It is checked
    against shapely and pyproj in tests/test_spatial_e2e.py."""
    for poly in (a, b):
        for ax, ay in _axes(poly):
            pa = [ax * x + ay * y for x, y in a]
            pb = [ax * x + ay * y for x, y in b]
            if max(pa) < min(pb) or max(pb) < min(pa):
                return False
    return True


class Oracle:
    def __init__(self, dump: tuple[list[tuple], list[tuple]], p: Principal, min_conf: float = 0.0):
        nodes, edges = dump
        self.p = p
        self.type = {n[0]: n[1] for n in nodes}
        self.bbox = {n[0]: n[5] for n in nodes}
        self.geom = {n[0]: n[8] for n in nodes}
        resolved = {n[0] for n in nodes if n[2]}
        self.vis = {n[0] for n in nodes if n[2] and p.sees(n[3], n[4])}
        self.fwd: dict[int, set[int]] = {}
        self.rev: dict[int, set[int]] = {}
        self.unres_used: dict[int, bool] = {}
        nm = p.deny_mask()
        for src, dst, et, lv, cm, conf, _inf in edges:
            if et not in LINEAGE_EDGES or lv > p.clearance or cm & nm or conf < min_conf or src not in self.vis:
                continue
            if dst in self.vis:
                self.fwd.setdefault(src, set()).add(dst)
                self.rev.setdefault(dst, set()).add(src)
            elif et == USED and dst not in resolved:
                self.unres_used[src] = True

    def _start(self, v: int) -> None:
        if v not in self.vis or self.type.get(v) != T_VERSION:
            raise NodeNotFound(v)

    def _closure(self, v: int, adj, hops):
        self._start(v)
        reached = {v}
        frontier = {v}
        steps = 0
        while frontier and (hops is None or steps < 2 * hops):
            nxt = set().union(*(adj.get(u, set()) for u in frontier)) - reached
            reached |= nxt
            frontier = nxt
            steps += 1
        return reached

    def upstream(self, v, max_hops=None):
        reached = self._closure(v, self.fwd, max_hops)
        return {x for x in reached if x != v and self.type[x] == T_VERSION}, self._flag(v, max_hops)

    def _flag(self, v, hops) -> bool:
        reached = {v}
        frontier = {v}
        steps = 0
        while frontier and (hops is None or steps < 2 * hops):
            if any(self.unres_used.get(u) for u in frontier):
                return True
            nxt = set().union(*(self.fwd.get(u, set()) for u in frontier)) - reached
            reached |= nxt
            frontier = nxt
            steps += 1
        return False

    def downstream(self, v, max_hops=None):
        reached = self._closure(v, self.rev, max_hops)
        return {x for x in reached if x != v and self.type[x] == T_VERSION}

    def path_length(self, src, dst) -> int | None:
        """Length in versions of the shortest chain src -> dst, or None."""
        self._start(src)
        if dst not in self.vis or self.type.get(dst) != T_VERSION:
            return None
        reached = {src}
        frontier = {src}
        steps = 0
        while frontier:
            if dst in reached:
                return steps // 2 + 1
            nxt = set().union(*(self.fwd.get(u, set()) for u in frontier)) - reached
            reached |= nxt
            frontier = nxt
            steps += 1
        return None

    def valid_path(self, path: list[int]) -> bool:
        """Check that consecutive versions are linked by a visible activity."""
        for a, b in zip(path, path[1:]):
            if not any(b in self.fwd.get(act, ()) for act in self.fwd.get(a, ())):
                return False
        return all(x in self.vis for x in path)

    def compare(self, v1, v2):
        a, _ = self.upstream(v1)
        b, _ = self.upstream(v2)
        return a - b, b - a, len(a & b)

    def spatial_upstream(self, v, window, crs=None):
        res = set()
        if crs is None:
            x0, y0, x1, y1 = window
            for a in self.upstream(v)[0]:
                bb = self.bbox[a]
                if bb and bb[0] <= x1 and bb[2] >= x0 and bb[1] <= y1 and bb[3] >= y0:
                    res.add(a)
            return res
        win = geo.window_ring(window, crs)[:-1]
        for a in self.upstream(v)[0]:
            fp = (self.geom[a] or tuple(geo.rect_ring(*self.bbox[a])))
            fp = list(fp[:-1] if fp[0] == fp[-1] else fp)
            if _convex_overlap(fp, win):
                res.add(a)
        return res


# ---------------------------------------------------------------------------------------------
# Naive strategies used only to quantify what unfiltered traversal would expose.
# ---------------------------------------------------------------------------------------------

def naive_upstream(store, v: int, p: Principal, mode: str) -> set[int]:
    """mode 'none': return the unrestricted closure; 'output': traverse as root, drop hidden results."""
    root = Principal.root()
    anc, _ = store.upstream(v, root)
    if mode == "none":
        return anc
    if mode == "output":
        return {a for a in anc if store._visible(a, p)}
    raise ValueError(mode)
