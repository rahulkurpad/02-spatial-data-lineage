"""Relational SQLite baseline: nodes and edges tables, recursive CTE traversal, R-tree extents."""

from __future__ import annotations

import json
import sqlite3

from . import geo
from .model import (
    SUPERSEDES,
    T_VERSION,
    USED,
    WAS_GENERATED_BY,
    NodeNotFound,
    Principal,
    event_to_records,
)

Window = tuple[float, float, float, float]
LIN = f"({USED},{WAS_GENERATED_BY})"

MIN_SQLITE = (3, 35, 0)

NODE_COLS = "id,type,resolved,level,comp,minx,miny,maxx,maxy,asset,seq,ts,kind,sw,crs,checksum,geom"
NODE_UPSERT = (
    f"INSERT INTO nodes({NODE_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
    "ON CONFLICT(id) DO UPDATE SET type=excluded.type,resolved=1,level=excluded.level,comp=excluded.comp,"
    "minx=excluded.minx,miny=excluded.miny,maxx=excluded.maxx,maxy=excluded.maxy,asset=excluded.asset,"
    "seq=excluded.seq,ts=excluded.ts,kind=excluded.kind,sw=excluded.sw,crs=excluded.crs,"
    "checksum=excluded.checksum,geom=excluded.geom WHERE nodes.resolved=0"
)
STUB_INSERT = f"INSERT OR IGNORE INTO nodes({NODE_COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _row(n) -> tuple:
    bb = n.bbox or (None, None, None, None)
    geom = json.dumps(n.geom, separators=(",", ":")) if n.geom else None
    return (n.id, n.type, n.resolved, n.level, n.comp, bb[0], bb[1], bb[2], bb[3], n.asset, n.seq, n.ts,
            n.kind, n.sw, n.crs, n.checksum, geom)


def check_sqlite() -> None:
    opts = {r[0] for r in sqlite3.connect(":memory:").execute("PRAGMA compile_options")}
    if sqlite3.sqlite_version_info < MIN_SQLITE or "ENABLE_RTREE" not in opts:
        need = ".".join(map(str, MIN_SQLITE))
        raise RuntimeError(f"SQLite {need} or newer with R*Tree is required, found {sqlite3.sqlite_version}")


class SqlStore:
    name = "sql"

    def __init__(self, path: str = ":memory:", dedup: bool = True, indexes: bool = True):
        check_sqlite()
        self.dedup = dedup
        self.db_path = path
        self.db = sqlite3.connect(path, isolation_level=None)
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            "CREATE TABLE nodes(id INTEGER PRIMARY KEY, type INTEGER NOT NULL, resolved INTEGER NOT NULL,"
            "level INTEGER NOT NULL, comp INTEGER NOT NULL, minx REAL, miny REAL, maxx REAL, maxy REAL,"
            "asset INTEGER, seq INTEGER, ts REAL, kind TEXT, sw TEXT, crs TEXT, checksum TEXT, geom TEXT)"
        )
        if dedup:
            self.db.execute(
                "CREATE TABLE edges(src INTEGER NOT NULL, dst INTEGER NOT NULL, etype INTEGER NOT NULL,"
                "level INTEGER NOT NULL, conf REAL NOT NULL, inferred INTEGER NOT NULL, ts REAL,"
                "cm INTEGER NOT NULL, PRIMARY KEY(src,etype,dst)) WITHOUT ROWID"
            )
        else:
            self.db.execute(
                "CREATE TABLE edges(src INTEGER NOT NULL, dst INTEGER NOT NULL, etype INTEGER NOT NULL,"
                "level INTEGER NOT NULL, conf REAL NOT NULL, inferred INTEGER NOT NULL, ts REAL, cm INTEGER NOT NULL)"
            )
            if indexes:
                self.db.execute("CREATE INDEX idx_src ON edges(src,etype,dst,level,conf)")
        if indexes:
            self.db.execute("CREATE INDEX idx_dst ON edges(dst,etype,src,level,conf)")
        self.db.execute("CREATE VIRTUAL TABLE nodes_rt USING rtree(id,minx,maxx,miny,maxy)")

    @classmethod
    def open_existing(cls, path: str, dedup: bool = True) -> "SqlStore":
        """A second connection to an existing file database (no schema is created), e.g. one per reader thread."""
        check_sqlite()
        self = cls.__new__(cls)
        self.dedup = dedup
        self.db_path = path
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        return self

    # ---------------------------------------------------------------- ingestion
    def ingest(self, ev: dict) -> bool:
        self.ingest_many([ev], 1)
        return True

    def ingest_many(self, events, batch: int = 1000) -> int:
        buf: list[dict] = []
        n = 0
        for ev in events:
            buf.append(ev)
            n += 1
            if len(buf) >= batch:
                self._apply(buf)
                buf = []
        if buf:
            self._apply(buf)
        return n

    def _apply(self, events: list[dict]) -> None:
        reals, stubs, edges, rt = [], [], [], []
        for ev in events:
            nodes, es, st = event_to_records(ev)
            for nd in nodes:
                reals.append(_row(nd))
                if nd.type == T_VERSION:
                    b = nd.bbox
                    rt.append((nd.id, b[0], b[2], b[1], b[3]))
            stubs.extend(_row(s) for s in st)
            edges.extend((e.src, e.dst, e.etype, e.level, e.conf, e.inferred, e.ts, e.cm) for e in es)
        ins = "INSERT OR IGNORE" if self.dedup else "INSERT"
        db = self.db
        db.execute("BEGIN")
        db.executemany(NODE_UPSERT, reals)
        db.executemany(STUB_INSERT, stubs)
        db.executemany("INSERT OR REPLACE INTO nodes_rt VALUES (?,?,?,?,?)", rt)
        db.executemany(f"{ins} INTO edges VALUES (?,?,?,?,?,?,?,?)", edges)
        db.execute("COMMIT")

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _comp_clause(p: Principal, alias: str = "n") -> str:
        if p.comps is None:
            return ""
        lst = ",".join(str(int(c)) for c in sorted(p.comps)) or "NULL"
        return f" AND ({alias}.comp<0 OR {alias}.comp IN ({lst}))"

    def _check_start(self, vid: int, p: Principal) -> None:
        r = self.db.execute("SELECT level,comp,resolved,type FROM nodes WHERE id=?", (vid,)).fetchone()
        if r is None or r[3] != T_VERSION or not r[2] or not p.sees(r[0], r[1]):
            raise NodeNotFound(vid)

    def _closure(self, name: str, forward: bool, p: Principal, bounded: bool, param: str = ":s") -> str:
        a, b = ("src", "dst") if forward else ("dst", "src")
        cc = self._comp_clause(p)
        if p.enforce:
            filt = (f"e.etype IN {LIN} AND e.level<=:c AND (e.cm & :nm)=0 AND e.conf>=:mc AND n.resolved=1 "
                    f"AND n.level<=:c{cc}")
        else:
            filt = f"e.etype IN {LIN} AND e.conf>=:mc AND n.resolved=1"
        if bounded:
            return (f"{name}(id,d) AS (SELECT {param},0 UNION SELECT e.{b},{name}.d+1 FROM {name} "
                    f"JOIN edges e ON e.{a}={name}.id JOIN nodes n ON n.id=e.{b} "
                    f"WHERE {name}.d<:lim AND {filt})")
        return (f"{name}(id) AS (SELECT {param} UNION SELECT e.{b} FROM {name} "
                f"JOIN edges e ON e.{a}={name}.id JOIN nodes n ON n.id=e.{b} WHERE {filt})")

    def _args(self, vid, p, max_hops, min_conf, **extra):
        d = {"s": vid, "c": p.clearance, "mc": min_conf, "nm": p.deny_mask()}
        if max_hops is not None:
            d["lim"] = 2 * max_hops
        d.update(extra)
        return d

    # ---------------------------------------------------------------- queries
    def upstream(self, vid, p: Principal, max_hops=None, min_conf=0.0, two_pass=False) -> tuple[set[int], bool]:
        """Ancestor versions and the incomplete flag. The default evaluates the closure once and carries placeholder
        rows in it; two_pass=True is the earlier formulation that re-walks the closure to compute the flag."""
        self._check_start(vid, p)
        bounded = max_hops is not None
        if two_pass:
            return self._upstream_two_pass(vid, p, max_hops, min_conf)
        cte = self._flagged_closure(p, bounded)
        sql = f"WITH RECURSIVE {cte} SELECT r.id, r.u, n.type FROM reach r JOIN nodes n ON n.id=r.id"
        res: set[int] = set()
        flag = False
        for i, u, t in self.db.execute(sql, self._args(vid, p, max_hops, min_conf)):
            if u:
                flag = True
            elif t == T_VERSION and i != vid:
                res.add(i)
        return res, flag

    def _flagged_closure(self, p: Principal, bounded: bool) -> str:
        """Forward closure that also reaches (but does not expand) placeholder versions, marked u=1."""
        if p.enforce:
            lab = f"e.level<=:c AND (e.cm & :nm)=0 AND e.conf>=:mc AND (n.resolved=0 OR (n.level<=:c{self._comp_clause(p)}))"
        else:
            lab = "e.conf>=:mc"
        base = f"e.etype IN {LIN} AND {lab}"
        if bounded:
            return (f"reach(id,d,u) AS (SELECT :s,0,0 UNION SELECT e.dst,reach.d+1,1-n.resolved FROM reach "
                    f"JOIN edges e ON e.src=reach.id JOIN nodes n ON n.id=e.dst WHERE reach.u=0 AND reach.d<:lim AND {base})")
        return (f"reach(id,u) AS (SELECT :s,0 UNION SELECT e.dst,1-n.resolved FROM reach "
                f"JOIN edges e ON e.src=reach.id JOIN nodes n ON n.id=e.dst WHERE reach.u=0 AND {base})")

    def _upstream_two_pass(self, vid, p: Principal, max_hops, min_conf) -> tuple[set[int], bool]:
        bounded = max_hops is not None
        cte = self._closure("reach", True, p, bounded)
        lim = " AND r.d<:lim" if bounded else ""
        if p.enforce:
            lab = "e.level<=:c AND (e.cm & :nm)=0 AND e.conf>=:mc"
        else:
            lab = "e.conf>=:mc"
        sql = (
            f"WITH RECURSIVE {cte} "
            "SELECT 0, r.id FROM reach r JOIN nodes n ON n.id=r.id WHERE n.type=0 AND r.id<>:s "
            "UNION ALL SELECT 1, 0 WHERE EXISTS (SELECT 1 FROM reach r JOIN edges e ON e.src=r.id AND e.etype=1 "
            f"JOIN nodes n ON n.id=e.dst WHERE n.resolved=0 AND {lab}{lim})"
        )
        rows = self.db.execute(sql, self._args(vid, p, max_hops, min_conf)).fetchall()
        return {r[1] for r in rows if r[0] == 0}, any(r[0] == 1 for r in rows)

    def downstream(self, vid, p: Principal, max_hops=None, min_conf=0.0) -> set[int]:
        self._check_start(vid, p)
        cte = self._closure("reach", False, p, max_hops is not None)
        sql = (f"WITH RECURSIVE {cte} SELECT r.id FROM reach r JOIN nodes n ON n.id=r.id "
               "WHERE n.type=0 AND r.id<>:s")
        return {r[0] for r in self.db.execute(sql, self._args(vid, p, max_hops, min_conf))}

    def versions(self, vid, p: Principal) -> set[int]:
        """Versions linked to vid by visible supersedes edges in either direction, vid included."""
        self._check_start(vid, p)
        cc = self._comp_clause(p)
        lab = (f"e.level<=:c AND (e.cm & :nm)=0 AND n.resolved=1 AND n.level<=:c{cc}" if p.enforce
               else "n.resolved=1")
        sql = (f"WITH RECURSIVE r(id) AS (SELECT :s "
               f"UNION SELECT e.dst FROM r JOIN edges e ON e.src=r.id AND e.etype={SUPERSEDES} "
               f"JOIN nodes n ON n.id=e.dst WHERE {lab} "
               f"UNION SELECT e.src FROM r JOIN edges e ON e.dst=r.id AND e.etype={SUPERSEDES} "
               f"JOIN nodes n ON n.id=e.src WHERE {lab}) SELECT id FROM r")
        return {r[0] for r in self.db.execute(sql, self._args(vid, p, None, 0.0))}

    def path(self, src, dst, p: Principal, min_conf=0.0, cap: int = 400, early_stop: bool = True) -> list[int] | None:
        """Shortest dependency chain. early_stop=True reads the recursive queue lazily and stops at the target
        (set semantics, breadth-first order); False materializes every (node, depth, parent) row first."""
        self._check_start(src, p)
        r = self.db.execute("SELECT level,comp,resolved,type FROM nodes WHERE id=?", (dst,)).fetchone()
        if r is None or r[3] != T_VERSION or not r[2] or not p.sees(r[0], r[1]):
            return None
        if src == dst:
            return [src]
        cc = self._comp_clause(p)
        lab = "e.level<=:c AND (e.cm & :nm)=0 AND e.conf>=:mc" if p.enforce else "e.conf>=:mc"
        nlab = f"AND n.level<=:c{cc}" if p.enforce else ""
        args = {"s": src, "t": dst, "cap": cap, "c": p.clearance, "mc": min_conf, "nm": p.deny_mask()}
        if early_stop:
            sql = (
                "WITH RECURSIVE reach(id,par) AS (SELECT :s,NULL UNION SELECT e.dst,reach.id "
                "FROM reach JOIN edges e ON e.src=reach.id JOIN nodes n ON n.id=e.dst "
                f"WHERE e.etype IN {LIN} AND {lab} AND n.resolved=1 {nlab}) SELECT id,par FROM reach"
            )
            parent: dict[int, int | None] = {}
            cur = self.db.execute(sql, args)
            for i, par in cur:
                parent.setdefault(i, par)
                if i == dst:
                    break
            cur.close()
            if dst not in parent:
                return None
            chain = [dst]
            while chain[-1] != src:
                chain.append(parent[chain[-1]])
        else:
            sql = (
                "WITH RECURSIVE reach(id,d,par) AS (SELECT :s,0,NULL UNION SELECT e.dst,reach.d+1,reach.id "
                "FROM reach JOIN edges e ON e.src=reach.id JOIN nodes n ON n.id=e.dst "
                f"WHERE reach.id<>:t AND reach.d<:cap AND e.etype IN {LIN} AND {lab} AND n.resolved=1 {nlab}) "
                "SELECT id,d,par FROM reach"
            )
            best: dict[int, tuple[int, int]] = {}
            for i, d, par in self.db.execute(sql, args):
                if i not in best or d < best[i][0]:
                    best[i] = (d, par)
            if dst not in best:
                return None
            chain = [dst]
            while chain[-1] != src:
                chain.append(best[chain[-1]][1])
        chain.reverse()
        types = dict(self.db.execute(
            f"SELECT id,type FROM nodes WHERE id IN ({','.join(str(int(x)) for x in chain)})"))
        return [x for x in chain if types[x] == T_VERSION]

    def compare(self, v1, v2, p: Principal, min_conf=0.0) -> tuple[set[int], set[int], int]:
        self._check_start(v1, p)
        self._check_start(v2, p)
        ca = self._closure("ra", True, p, False, ":s1")
        cb = self._closure("rb", True, p, False, ":s2")
        sql = (
            f"WITH RECURSIVE {ca}, {cb}, "
            "va AS (SELECT ra.id FROM ra JOIN nodes n ON n.id=ra.id WHERE n.type=0 AND ra.id<>:s1), "
            "vb AS (SELECT rb.id FROM rb JOIN nodes n ON n.id=rb.id WHERE n.type=0 AND rb.id<>:s2) "
            "SELECT 1, id FROM va WHERE id NOT IN (SELECT id FROM vb) "
            "UNION ALL SELECT 2, id FROM vb WHERE id NOT IN (SELECT id FROM va) "
            "UNION ALL SELECT 3, COUNT(*) FROM va WHERE id IN (SELECT id FROM vb)"
        )
        rows = self.db.execute(sql, {"s1": v1, "s2": v2, "c": p.clearance, "mc": min_conf, "nm": p.deny_mask()}).fetchall()
        return ({r[1] for r in rows if r[0] == 1}, {r[1] for r in rows if r[0] == 2},
                next(r[1] for r in rows if r[0] == 3))

    def _spatial_sql(self, strategy: str, cte: str, crs_given: bool) -> str:
        if strategy == "window_first":
            return (f"WITH RECURSIVE {cte} SELECT t.id, n.geom, n.minx, n.miny, n.maxx, n.maxy FROM nodes_rt t "
                    "JOIN nodes n ON n.id=t.id "
                    "WHERE t.minx<=:x1 AND t.maxx>=:x0 AND t.miny<=:y1 AND t.maxy>=:y0 "
                    "AND +t.id IN (SELECT id FROM reach) AND t.id<>:s "
                    "AND n.minx<=:x1 AND n.maxx>=:x0 AND n.miny<=:y1 AND n.maxy>=:y0")
        return (f"WITH RECURSIVE {cte} SELECT r.id, n.geom, n.minx, n.miny, n.maxx, n.maxy FROM reach r "
                "JOIN nodes n ON n.id=r.id WHERE n.type=0 AND r.id<>:s "
                "AND n.minx<=:x1 AND n.maxx>=:x0 AND n.miny<=:y1 AND n.maxy>=:y0")

    def spatial_upstream(self, vid, window: Window, p: Principal, min_conf=0.0, use_rtree=False,
                         crs: str | None = None) -> set[int]:
        """use_rtree=False (default): closure first, extent columns as a post-filter. use_rtree=True: the window drives
        an R*Tree scan and the closure is a membership filter (window-first, the slower plan on these workloads).
        crs as in GraphStore.spatial_upstream."""
        self._check_start(vid, p)
        cte = self._closure("reach", True, p, False)
        if crs is None:
            x0, y0, x1, y1 = window
            ring = None
        else:
            ring = geo.window_ring(window, crs)
            x0, y0, x1, y1 = geo.ring_bbox(ring)
        sql = self._spatial_sql("window_first" if use_rtree else "closure_first", cte, crs is not None)
        args = self._args(vid, p, None, min_conf, x0=x0, y0=y0, x1=x1, y1=y1)
        out = set()
        wbox = (x0, y0, x1, y1)
        for i, g, a, b, c, d in self.db.execute(sql, args):
            if ring is None:
                out.add(i)
            else:
                geom = tuple(tuple(q) for q in json.loads(g)) if g else None
                if geo.footprint_hit((a, b, c, d), geom, ring, wbox):
                    out.add(i)
        return out

    def explain_spatial(self, use_rtree: bool = True) -> list[str]:
        """Query plan lines of the spatial query (used to check that the window drives the R*Tree)."""
        cte = self._closure("reach", True, Principal.root(), False)
        sql = self._spatial_sql("window_first" if use_rtree else "closure_first", cte, False)
        args = {"s": 0, "c": 3, "mc": 0.0, "nm": 0, "x0": 0, "y0": 0, "x1": 1, "y1": 1}
        return [r[3] for r in self.db.execute("EXPLAIN QUERY PLAN " + sql, args)]

    # ---------------------------------------------------------------- introspection
    def stats(self) -> dict:
        n = self.db.execute("SELECT COUNT(*), SUM(resolved=0) FROM nodes").fetchone()
        e = self.db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return {"nodes": n[0], "edges": e, "unresolved": n[1] or 0}

    def size_bytes(self) -> int:
        pc = self.db.execute("PRAGMA page_count").fetchone()[0]
        ps = self.db.execute("PRAGMA page_size").fetchone()[0]
        return pc * ps

    def dump(self) -> tuple[list[tuple], list[tuple]]:
        nodes = sorted(
            (i, t, r, lv, cp, (a, b, c, d) if a is not None else None, asset, seq,
             tuple(tuple(q) for q in json.loads(g)) if g else None)
            for i, t, r, lv, cp, a, b, c, d, asset, seq, g in self.db.execute(
                "SELECT id,type,resolved,level,comp,minx,miny,maxx,maxy,asset,seq,geom FROM nodes"
            )
        )
        edges = sorted(set(self.db.execute("SELECT src,dst,etype,level,cm,conf,inferred FROM edges")))
        return nodes, edges

    def version_ids(self, resolved_only: bool = True) -> list[int]:
        q = "SELECT id FROM nodes WHERE type=0" + (" AND resolved=1" if resolved_only else "")
        return [r[0] for r in self.db.execute(q)]

    def close(self) -> None:
        self.db.close()
