"""In-process typed property graph with adjacency lists in both directions."""

from __future__ import annotations

from collections import deque

from . import geo
from .model import (
    LINEAGE_EDGES,
    SUPERSEDES,
    T_VERSION,
    USED,
    WAS_GENERATED_BY,
    EdgeRec,
    NodeNotFound,
    NodeRec,
    Principal,
    event_to_records,
)

Window = tuple[float, float, float, float]


class GraphStore:
    name = "graph"

    def __init__(self, dedup: bool = True):
        self.dedup = dedup
        self.nodes: dict[int, NodeRec] = {}
        self.out: dict[int, list[EdgeRec]] = {}   # PROV direction: src -> dst
        self.inc: dict[int, list[EdgeRec]] = {}   # reverse index: dst -> src
        self.edge_keys: set[tuple[int, int, int]] = set()
        self.events_seen: set[int] = set()
        self.n_edges = 0

    # ---------------------------------------------------------------- ingestion
    def ingest(self, ev: dict) -> bool:
        if self.dedup:
            if ev["eid"] in self.events_seen:
                return False
            self.events_seen.add(ev["eid"])
        nodes, edges, stubs = event_to_records(ev)
        for n in nodes:
            old = self.nodes.get(n.id)
            if old is None or not old.resolved:
                self.nodes[n.id] = n
        for s in stubs:
            if s.id not in self.nodes:
                self.nodes[s.id] = s
        for e in edges:
            if self.dedup:
                key = (e.src, e.dst, e.etype)
                if key in self.edge_keys:
                    continue
                self.edge_keys.add(key)
            self.out.setdefault(e.src, []).append(e)
            self.inc.setdefault(e.dst, []).append(e)
            self.n_edges += 1
        return True

    def ingest_many(self, events, batch: int = 1000) -> int:
        n = 0
        for ev in events:
            n += self.ingest(ev)
        return n

    # ---------------------------------------------------------------- visibility
    def _visible(self, nid: int, p: Principal) -> bool:
        n = self.nodes.get(nid)
        return n is not None and bool(n.resolved) and p.sees(n.level, n.comp)

    def _check_start(self, vid: int, p: Principal) -> None:
        n = self.nodes.get(vid)
        if n is None or n.type != T_VERSION or not n.resolved or not p.sees(n.level, n.comp):
            raise NodeNotFound(vid)

    def _walk_unlabelled(self, vid: int, forward: bool, max_hops: int | None, min_conf: float):
        """The same BFS as _walk with no label read at all (control for the cost of enforcement)."""
        n0 = self.nodes.get(vid)
        if n0 is None or n0.type != T_VERSION or not n0.resolved:
            raise NodeNotFound(vid)
        limit = None if max_hops is None else 2 * max_hops
        adj = self.out if forward else self.inc
        nodes = self.nodes
        dist = {vid: 0}
        q = deque([vid])
        incomplete = False
        while q:
            u = q.popleft()
            d = dist[u]
            if limit is not None and d >= limit:
                continue
            for e in adj.get(u, ()):
                if e.etype not in LINEAGE_EDGES or e.conf < min_conf:
                    continue
                w = e.dst if forward else e.src
                if w in dist:
                    continue
                if not nodes[w].resolved:
                    if forward and e.etype == USED:
                        incomplete = True
                    continue
                dist[w] = d + 1
                q.append(w)
        return dist, {}, incomplete

    def _walk(self, vid: int, p: Principal, forward: bool, max_hops: int | None, min_conf: float):
        """BFS over lineage edges. Returns (dist by node id, parent by node id, flag_incomplete)."""
        if not p.enforce:
            return self._walk_unlabelled(vid, forward, max_hops, min_conf)
        self._check_start(vid, p)
        limit = None if max_hops is None else 2 * max_hops
        adj = self.out if forward else self.inc
        dist = {vid: 0}
        parent: dict[int, int] = {}
        q = deque([vid])
        incomplete = False
        clr = p.clearance
        nm = p.deny_mask()
        while q:
            u = q.popleft()
            d = dist[u]
            if limit is not None and d >= limit:
                continue
            for e in adj.get(u, ()):
                if e.etype not in LINEAGE_EDGES or e.level > clr or e.conf < min_conf or e.cm & nm:
                    continue
                w = e.dst if forward else e.src
                if w in dist:
                    continue
                n = self.nodes[w]
                if not n.resolved:
                    if forward and e.etype == USED:
                        incomplete = True
                    continue
                if not p.sees(n.level, n.comp):
                    continue
                dist[w] = d + 1
                parent[w] = u
                q.append(w)
        return dist, parent, incomplete

    # ---------------------------------------------------------------- queries
    def _versions(self, dist: dict[int, int], start: int) -> set[int]:
        return {n for n in dist if n != start and self.nodes[n].type == T_VERSION}

    def upstream(self, vid, p: Principal, max_hops=None, min_conf=0.0) -> tuple[set[int], bool]:
        dist, _, inc = self._walk(vid, p, True, max_hops, min_conf)
        return self._versions(dist, vid), inc

    def downstream(self, vid, p: Principal, max_hops=None, min_conf=0.0) -> set[int]:
        dist, _, _ = self._walk(vid, p, False, max_hops, min_conf)
        return self._versions(dist, vid)

    def path(self, src, dst, p: Principal, min_conf=0.0) -> list[int] | None:
        """Shortest dependency chain (as versions) from src back to its ancestor dst."""
        self._check_start(src, p)
        if not self._visible(dst, p) or self.nodes[dst].type != T_VERSION:
            return None
        if src == dst:
            return [src]
        dist = {src: 0}
        parent: dict[int, int] = {}
        q = deque([src])
        clr = p.clearance
        nm = p.deny_mask()
        while q:
            u = q.popleft()
            for e in self.out.get(u, ()):
                if e.etype not in LINEAGE_EDGES or e.level > clr or e.conf < min_conf or e.cm & nm:
                    continue
                w = e.dst
                if w in dist:
                    continue
                n = self.nodes[w]
                if not n.resolved or not p.sees(n.level, n.comp):
                    continue
                dist[w] = dist[u] + 1
                parent[w] = u
                if w == dst:
                    chain = [w]
                    while chain[-1] != src:
                        chain.append(parent[chain[-1]])
                    chain.reverse()
                    return [x for x in chain if self.nodes[x].type == T_VERSION]
                q.append(w)
        return None

    def versions(self, vid, p: Principal) -> set[int]:
        """Versions linked to vid by visible supersedes edges in either direction, vid included."""
        self._check_start(vid, p)
        nm = p.deny_mask()
        seen = {vid}
        stack = [vid]
        while stack:
            u = stack.pop()
            for e, w in [(e, e.dst) for e in self.out.get(u, ())] + [(e, e.src) for e in self.inc.get(u, ())]:
                if e.etype != SUPERSEDES or w in seen:
                    continue
                if p.enforce and (e.level > p.clearance or e.cm & nm):
                    continue
                if not self._visible(w, p):
                    continue
                seen.add(w)
                stack.append(w)
        return seen

    def compare(self, v1, v2, p: Principal, min_conf=0.0) -> tuple[set[int], set[int], int]:
        a, _ = self.upstream(v1, p, None, min_conf)
        b, _ = self.upstream(v2, p, None, min_conf)
        return a - b, b - a, len(a & b)

    def spatial_upstream(self, vid, window: Window, p: Principal, min_conf=0.0, crs: str | None = None) -> set[int]:
        """Ancestors whose extent meets the window. crs=None: planar boxes. Otherwise footprints are lon/lat
        polygons and the window (given in crs) is transformed before an exact polygon test."""
        anc, _ = self.upstream(vid, p, None, min_conf)
        if crs is None:
            return {a for a in anc if geo.planar_hit(self.nodes[a].bbox, window)}
        ring = geo.window_ring(window, crs)
        wbox = geo.ring_bbox(ring)
        return {a for a in anc if geo.footprint_hit(self.nodes[a].bbox, self.nodes[a].geom, ring, wbox)}

    def a1_violations(self) -> tuple[int, int]:
        """(lineage edges whose label does not dominate an endpoint, lineage edges), resolved endpoints only."""
        bad = total = 0
        for lst in self.out.values():
            for e in lst:
                if e.etype not in LINEAGE_EDGES:
                    continue
                total += 1
                for nid in (e.src, e.dst):
                    n = self.nodes[nid]
                    if n.resolved and (e.level < n.level or (n.comp >= 0 and not e.cm & (1 << n.comp))):
                        bad += 1
                        break
        return bad, total

    def visible_view(self, p: Principal) -> GraphStore:
        """Materialized per-principal view: only label-visible lineage content, queried later without label checks."""
        view = GraphStore(dedup=False)
        nm = p.deny_mask()
        vis = {n.id for n in self.nodes.values() if n.resolved and p.sees(n.level, n.comp)}
        for nid in vis:
            view.nodes[nid] = self.nodes[nid]
        for src in vis:
            for e in self.out.get(src, ()):
                if e.etype not in LINEAGE_EDGES or e.level > p.clearance or e.cm & nm:
                    continue
                if e.dst in vis:
                    pass
                elif e.etype == USED and not self.nodes[e.dst].resolved:
                    if e.dst not in view.nodes:
                        view.nodes[e.dst] = self.nodes[e.dst]
                else:
                    continue
                view.out.setdefault(e.src, []).append(e)
                view.inc.setdefault(e.dst, []).append(e)
                view.n_edges += 1
        return view

    # ---------------------------------------------------------------- introspection
    def stats(self) -> dict:
        return {"nodes": len(self.nodes), "edges": self.n_edges,
                "unresolved": sum(1 for n in self.nodes.values() if not n.resolved)}

    def dump(self) -> tuple[list[tuple], list[tuple]]:
        nodes = sorted(
            (n.id, n.type, n.resolved, n.level, n.comp, n.bbox, n.asset, n.seq, n.geom) for n in self.nodes.values()
        )
        edges = sorted({(e.src, e.dst, e.etype, e.level, e.cm, e.conf, e.inferred)
                        for lst in self.out.values() for e in lst})
        return nodes, edges

    def version_ids(self, resolved_only: bool = True) -> list[int]:
        return [n.id for n in self.nodes.values() if n.type == T_VERSION and (n.resolved or not resolved_only)]


__all__ = ["GraphStore", "WAS_GENERATED_BY"]
