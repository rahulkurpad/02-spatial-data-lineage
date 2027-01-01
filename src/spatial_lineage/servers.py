"""Local SPARQL servers (Oxigraph server, Apache Jena GeoSPARQL Fuseki) and the shared dataset and query text.

Security. Each server is a local process bound to 127.0.0.1 on a free port; no port is published, no credentials are
used, the data directory is temporary and removed on stop, and ``listen_addresses`` reads the bound addresses back
with lsof so that a run refuses to continue when anything other than loopback is listening. Neither server has its
own authorization layer in the configuration used, so any local client of the endpoint can read every named graph;
the per-principal isolation measured here is the client choosing its graph (see ``endpoint_exposure``).

Dataset. One named graph per principal holds that principal's materialized visible view, exactly as in rdf_store,
extended with ``lin:supersedes`` between visible versions (label-visible edges only) and a GeoSPARQL geometry per
visible version (WKT polygon in CRS84 longitude/latitude). Every engine, embedded or server, is loaded from the same
N-Quads file and answers the same SPARQL text, so the query semantics are literally identical across SPARQL engines.

Pins. Oxigraph 0.5.14 (the same version as pyoxigraph in uv.lock) and Jena GeoSPARQL Fuseki 5.6.0 are fetched by
scripts/fetch_servers.sh; their paths can be overridden with OXIGRAPH_BIN and FUSEKI_GEOSPARQL_JAR.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from .graph_store import GraphStore
from .model import SUPERSEDES, T_VERSION, Principal
from .rdf_store import C_PLACEHOLDER, EX, PATH, RDF_TYPE, view_graph_iri, view_triples

TOOLS = Path(os.environ.get("TOOLS_DIR", str(Path.home() / ".local" / "tools")))
OXIGRAPH_BIN = Path(os.environ.get("OXIGRAPH_BIN", str(TOOLS / "oxigraph-0.5.14" / "oxigraph")))
FUSEKI_JAR = Path(os.environ.get("FUSEKI_GEOSPARQL_JAR",
                                 str(TOOLS / "jena-5.6.0" / "jena-fuseki-geosparql-5.6.0.jar")))
PINNED_SHA256 = {
    "oxigraph": "d4cca380ea1ad39dbd57ab9de5b6a394efc17440b522f7c4030ec12ec907bde6",
    "fuseki": "6919630be7a2c60c1a60b237e4bcbfb499c6642da461d4de7d7a0739cd1fe83d",
}
JAVA_HEAP = os.environ.get("FUSEKI_HEAP", "2g")
LIN = "http://example.org/lineage/vocab#"
P_SUP = LIN + "supersedes"
GEO = "http://www.opengis.net/ont/geosparql#"
GEOF = "http://www.opengis.net/def/function/geosparql/"
P_HASGEOM, P_ASWKT, WKT = GEO + "hasGeometry", GEO + "asWKT", GEO + "wktLiteral"
LOOPBACK = {"127.0.0.1", "[::1]", "localhost"}


class ServerUnavailable(RuntimeError):
    pass


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def available() -> dict[str, str | None]:
    """Reason a server cannot run, or None when it can."""
    out: dict[str, str | None] = {}
    out["oxigraph"] = None if OXIGRAPH_BIN.is_file() else f"missing {OXIGRAPH_BIN.name} (run scripts/fetch_servers.sh)"
    java = shutil.which("java")
    if not FUSEKI_JAR.is_file():
        out["fuseki"] = f"missing {FUSEKI_JAR.name} (run scripts/fetch_servers.sh)"
    elif java is None:
        out["fuseki"] = "java not found (Java 17 or newer is required)"
    else:
        out["fuseki"] = None
    return out


def java_version() -> str | None:
    try:
        r = subprocess.run(["java", "-version"], capture_output=True, text=True, timeout=30)
        return (r.stderr or r.stdout).splitlines()[0].strip()
    except Exception:
        return None


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def listen_addresses(pid: int) -> list[str]:
    """Addresses the process listens on (lsof, listening TCP sockets only)."""
    r = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"], capture_output=True,
                       text=True, timeout=30)
    return sorted({line[1:].rsplit(":", 1)[0] for line in r.stdout.splitlines() if line.startswith("n")})


def dir_bytes(path: Path) -> tuple[int, int]:
    """(apparent bytes, allocated bytes) of all files below path."""
    app = alloc = 0
    for r, _, fs in os.walk(path):
        for f in fs:
            try:
                st = os.stat(os.path.join(r, f))
            except FileNotFoundError:  # a store compacting in the background removed it
                continue
            app += st.st_size
            alloc += getattr(st, "st_blocks", 0) * 512
    return app, alloc


def rss_kb(pid: int) -> int | None:
    import psutil

    try:
        return psutil.Process(pid).memory_info().rss // 1024
    except Exception:
        return None


class RssSampler:
    """Samples a process's resident set size every interval seconds and keeps the peak."""

    def __init__(self, pid: int, interval: float = 0.25):
        self.pid, self.interval, self.peak = pid, interval, 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        while not self._stop.is_set():
            v = rss_kb(self.pid)
            if v:
                self.peak = max(self.peak, v)
            self._stop.wait(self.interval)

    def stop(self) -> int:
        self._stop.set()
        self._t.join()
        return self.peak


# ------------------------------------------------------------------------------------------------ SPARQL over HTTP
class SparqlHttp:
    """A SPARQL 1.1 Protocol client with one persistent HTTP/1.1 connection per thread."""

    transient_retries = 0

    def __init__(self, port: int, query_path: str, update_path: str):
        self.port, self.qp, self.up = port, query_path, update_path
        self._local = threading.local()

    def _conn(self) -> http.client.HTTPConnection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=600)
            c.connect()
            c.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._local.c = c
        return c

    def _post(self, path: str, field: str, text: str, accept: str) -> bytes:
        # bytes, so that http.client sends headers and body in one segment (no Nagle/delayed-ACK stall)
        body = urllib.parse.urlencode({field: text}).encode()
        for attempt in range(6):
            c = self._conn()
            try:
                c.request("POST", path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                            "Accept": accept})
                r = c.getresponse()
                data = r.read()
            except (http.client.HTTPException, ConnectionError, OSError):
                c.close()
                self._local.c = None
                if attempt >= 1:
                    raise
                continue
            if r.status >= 500 and b"temporarily unavailable" in data and attempt < 5:
                # transient EAGAIN from the server's storage layer: retried, counted, never hidden
                SparqlHttp.transient_retries += 1
                time.sleep(0.05 * 2 ** attempt)
                continue
            if r.status >= 400:
                raise RuntimeError(f"HTTP {r.status}: {data[:300]!r}")
            return data
        raise AssertionError

    def select(self, q: str) -> list[dict]:
        d = json.loads(self._post(self.qp, "query", q, "application/sparql-results+json"))
        return d["results"]["bindings"]

    def ask(self, q: str) -> bool:
        return bool(json.loads(self._post(self.qp, "query", q, "application/sparql-results+json"))["boolean"])

    def update(self, u: str) -> None:
        self._post(self.up, "update", u, "*/*")

    def close(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None


class Server:
    """A local server process. kind is 'oxigraph' or 'fuseki'."""

    def __init__(self, kind: str, data_dir: Path | None = None):
        if kind not in ("oxigraph", "fuseki"):
            raise ValueError(kind)
        why = available()[kind]
        if why:
            raise ServerUnavailable(why)
        self.kind = kind
        self.dir = data_dir or Path(tempfile.mkdtemp(prefix=f"{kind}-"))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = self.dir / "db"
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.client: SparqlHttp | None = None
        self.log = self.dir / "server.log"
        self.binary_sha256 = sha256_file(OXIGRAPH_BIN if kind == "oxigraph" else FUSEKI_JAR)
        self.pinned = self.binary_sha256 == PINNED_SHA256[kind]

    # bulk load, offline, before the server is started (both engines' documented bulk-load path)
    def bulk_load(self, nq: Path) -> tuple[float, int]:
        t0 = time.perf_counter()
        if self.kind == "oxigraph":
            cmd = [str(OXIGRAPH_BIN), "load", "--location", str(self.db), "--file", str(nq)]
        else:
            cmd = ["java", f"-Xmx{JAVA_HEAP}", "-cp", str(FUSEKI_JAR), "tdb2.tdbloader", "--loc", str(self.db), str(nq)]
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sampler = RssSampler(p.pid)
        rc = p.wait()
        peak = sampler.stop()
        if rc != 0:
            raise RuntimeError(f"{self.kind} bulk load failed ({rc})")
        return time.perf_counter() - t0, peak

    def start(self, timeout: float = 300.0) -> float:
        """Start the server on a free loopback port and wait until it answers a query. Returns seconds to ready."""
        self.port = free_port()
        if self.kind == "oxigraph":
            cmd = [str(OXIGRAPH_BIN), "serve", "--location", str(self.db), "--bind", f"127.0.0.1:{self.port}"]
            qp, up = "/query", "/update"
        else:
            # --loopback defaults to true in GeoSPARQL Fuseki; --update enables SPARQL Update for the write tests.
            cmd = ["java", f"-Xmx{JAVA_HEAP}", "-jar", str(FUSEKI_JAR), "--port", str(self.port), "--update",
                   "--tdb2", "--tdb", str(self.db)]
            qp, up = "/ds/query", "/ds/update"
        t0 = time.perf_counter()
        logf = open(self.log, "ab")
        self.proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=str(self.dir))
        logf.close()
        self.client = SparqlHttp(self.port, qp, up)
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.kind} exited during start-up: {self.log.read_text()[-800:]}")
            try:
                self.client.ask("ASK { }")
                break
            except Exception:
                self.client.close()
                if time.perf_counter() - t0 > timeout:
                    self.stop()
                    raise RuntimeError(f"{self.kind} did not become ready within {timeout}s")
                time.sleep(0.05)
        ready = time.perf_counter() - t0
        addrs = listen_addresses(self.proc.pid)
        self.listen = addrs
        if not addrs or any(a not in LOOPBACK for a in addrs):
            self.stop()
            raise RuntimeError(f"{self.kind} listens on {addrs}; only loopback is allowed")
        return ready

    def rss_kb(self) -> int | None:
        return rss_kb(self.proc.pid) if self.proc else None

    def disk(self) -> tuple[int, int]:
        return dir_bytes(self.db)

    def stop(self) -> None:
        if self.client:
            self.client.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=30)
        self.proc = None

    def destroy(self) -> None:
        self.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ dataset
def wkt_polygon(ring) -> str:
    pts = list(ring)
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    return "POLYGON((" + ", ".join(f"{x:.6f} {y:.6f}" for x, y in pts) + "))"


def footprint(n) -> list[tuple[float, float]] | None:
    if n.geom:
        return [tuple(p) for p in n.geom]
    if n.bbox and n.bbox != (0.0, 0.0, 0.0, 0.0):
        x0, y0, x1, y1 = n.bbox
        if x1 > x0 and y1 > y0:
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return None


def visible_supersedes(g: GraphStore, p: Principal) -> list[tuple[int, int]]:
    nm = p.deny_mask()
    out = []
    for lst in g.out.values():
        for e in lst:
            if e.etype != SUPERSEDES or e.level > p.clearance or e.cm & nm:
                continue
            if g._visible(e.src, p) and g._visible(e.dst, p):
                out.append((e.src, e.dst))
    return out


def principal_quads(g: GraphStore, name: str, p: Principal, geometry: bool = True) -> list[str]:
    """N-Quads lines of one principal's graph."""
    gi = f"<{view_graph_iri(name)}>"
    view = g.visible_view(p)
    lines = [f"<{s}> <{pr}> <{o}> {gi} ." for s, pr, o in view_triples(view)]
    for a, b in visible_supersedes(g, p):
        lines.append(f"<{EX}n{a}> <{P_SUP}> <{EX}n{b}> {gi} .")
    if geometry:
        for n in g.nodes.values():
            if n.type != T_VERSION or not g._visible(n.id, p):
                continue
            fp = footprint(n)
            if fp is None:
                continue
            gm = f"<{EX}n{n.id}/geom>"
            lines.append(f"<{EX}n{n.id}> <{P_HASGEOM}> {gm} {gi} .")
            lines.append(f'{gm} <{P_ASWKT}> "{wkt_polygon(fp)}"^^<{WKT}> {gi} .')
    return lines


def write_nquads(g: GraphStore, principals: dict[str, Principal], path: Path, geometry: bool = True) -> dict:
    counts = {}
    with open(path, "w") as f:
        for name, p in principals.items():
            q = principal_quads(g, name, p, geometry)
            counts[name] = len(q)
            f.write("\n".join(q) + "\n")
    return counts


# ------------------------------------------------------------------------------------------------ query text
def _n(v: int) -> str:
    return f"<{EX}n{v}>"


def q_up_set(gname: str, v: int, any_graph: bool = False) -> str:
    gp = "?g" if any_graph else f"<{view_graph_iri(gname)}>"
    reach = f"{{ SELECT DISTINCT ?x WHERE {{ GRAPH {gp} {{ {_n(v)} {PATH}+ ?x }} }} }}"
    return (f"SELECT ?x WHERE {{ {reach} FILTER NOT EXISTS {{ GRAPH {gp} {{ ?x <{RDF_TYPE}> <{C_PLACEHOLDER}> }} }} }}")


def q_up_flag(gname: str, v: int) -> str:
    g = view_graph_iri(gname)
    reach = f"{{ SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ {_n(v)} {PATH}+ ?x }} }} }}"
    return f"ASK {{ {reach} GRAPH <{g}> {{ ?x <{RDF_TYPE}> <{C_PLACEHOLDER}> }} }}"


def q_down(gname: str, v: int) -> str:
    return f"SELECT DISTINCT ?x WHERE {{ GRAPH <{view_graph_iri(gname)}> {{ {_n(v)} ^{PATH}+ ?x }} }}"


def q_versions(gname: str, v: int) -> str:
    return (f"SELECT DISTINCT ?x WHERE {{ GRAPH <{view_graph_iri(gname)}> "
            f"{{ {_n(v)} (<{P_SUP}>|^<{P_SUP}>)* ?x }} }}")


def q_stale(gname: str, old: int, new: int) -> str:
    g = view_graph_iri(gname)
    return (f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ {_n(old)} ^{PATH}+ ?x }} "
            f"MINUS {{ GRAPH <{g}> {{ {_n(new)} ^{PATH}+ ?x }} }} }}")


def q_spatial_geosparql(gname: str, v: int, ring) -> str:
    """Upstream versions whose footprint intersects the window, evaluated in the server with geof:sfIntersects."""
    g = view_graph_iri(gname)
    reach = f"{{ SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ {_n(v)} {PATH}+ ?x }} }} }}"
    return (f"SELECT DISTINCT ?x WHERE {{ {reach} GRAPH <{g}> {{ ?x <{P_HASGEOM}> ?gm . ?gm <{P_ASWKT}> ?w }} "
            f"FILTER(<{GEOF}sfIntersects>(?w, \"{wkt_polygon(ring)}\"^^<{WKT}>)) }}")


def q_up_geoms(gname: str, v: int) -> str:
    """Upstream versions with their WKT, for client-side refinement on engines without GeoSPARQL."""
    g = view_graph_iri(gname)
    reach = f"{{ SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ {_n(v)} {PATH}+ ?x }} }} }}"
    return f"SELECT ?x ?w WHERE {{ {reach} GRAPH <{g}> {{ ?x <{P_HASGEOM}> ?gm . ?gm <{P_ASWKT}> ?w }} }}"


def q_window_filter(gname: str, ring) -> str:
    g = view_graph_iri(gname)
    return (f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ ?x <{P_HASGEOM}> ?gm . ?gm <{P_ASWKT}> ?w }} "
            f"FILTER(<{GEOF}sfIntersects>(?w, \"{wkt_polygon(ring)}\"^^<{WKT}>)) }}")


def q_window_index(gname: str, ring) -> str:
    """The property-function form, which GeoSPARQL Fuseki answers from its spatial index."""
    g = view_graph_iri(gname)
    return (f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ ?gm <{GEO}sfIntersects> \"{wkt_polygon(ring)}\"^^<{WKT}> . "
            f"?x <{P_HASGEOM}> ?gm }} }}")


def q_all_geoms(gname: str) -> str:
    g = view_graph_iri(gname)
    return f"SELECT ?x ?w WHERE {{ GRAPH <{g}> {{ ?x <{P_HASGEOM}> ?gm . ?gm <{P_ASWKT}> ?w }} }}"


Q_LIST_GRAPHS = "SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }"


def ids_of(rows, var: str = "x") -> set[int]:
    out = set()
    for r in rows:
        v = r[var]["value"] if isinstance(r, dict) else r
        out.add(int(str(v).rsplit("/n", 1)[1].split("/")[0].rstrip(">")))
    return out


def parse_wkt(w: str) -> list[tuple[float, float]]:
    inner = w[w.index("((") + 2: w.rindex("))")]
    return [tuple(float(t) for t in pt.split()) for pt in inner.split(",")]


def insert_quads(lines: list[str]) -> str:
    """SPARQL Update INSERT DATA with GRAPH blocks from N-Quads lines (one request, one transaction)."""
    by_g: dict[str, list[str]] = {}
    for ln in lines:
        body, g = ln.rstrip(" .").rsplit(" ", 1)
        by_g.setdefault(g, []).append(body + " .")
    return "INSERT DATA { " + " ".join(f"GRAPH {g} {{ {' '.join(t)} }}" for g, t in by_g.items()) + " }"

