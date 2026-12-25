"""Lineage held in an in-process RDF store and queried with SPARQL 1.1 property paths.

Three backends: rdflib (pure Python, in memory), Oxigraph in memory and Oxigraph on disk (Rust, embedded through
pyoxigraph; the on-disk store is RocksDB in a local directory). No backend starts a server or opens a socket.

Policy semantics. A SPARQL property path cannot test a label on each step, so enforcement during traversal cannot be
expressed in one path query. Each principal therefore gets a named graph that holds its materialized visible view
(the same view as ``GraphStore.visible_view``: label-visible lineage edges between visible resolved nodes, plus
label-visible ``used`` edges to placeholders). Queries run inside that graph. Hop limits and shortest paths are not
expressible with SPARQL 1.1 property paths and are not offered.

Formulation. ``tuned`` evaluates the property path in a DISTINCT subquery and removes placeholders afterwards with
FILTER NOT EXISTS; the incomplete flag joins the same subquery with the placeholder class. ``naive`` writes the class
test inside the path pattern. Both return the same answers; on Oxigraph the naive form was two to three orders of
magnitude slower in a pilot, so both are measured.
"""

from __future__ import annotations

import os
import shutil
import tempfile

from .graph_store import GraphStore
from .model import T_VERSION, USED, WAS_GENERATED_BY, Principal

EX = "http://example.org/lineage/"
PROV = "http://www.w3.org/ns/prov#"
LIN = "http://example.org/lineage/vocab#"
P_USED, P_WGB = PROV + "used", PROV + "wasGeneratedBy"
C_VERSION, C_PLACEHOLDER = LIN + "Version", LIN + "Placeholder"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
BACKENDS = ("rdflib", "oxigraph-mem", "oxigraph-disk")
PATH = "(<%s>/<%s>)" % (P_WGB, P_USED)


def view_graph_iri(name: str) -> str:
    return f"{EX}view/{name}"


def view_triples(view: GraphStore) -> list[tuple[str, str, str]]:
    """Triples of one visible view: lineage edges in PROV direction and the class of each version endpoint."""
    out: list[tuple[str, str, str]] = []
    typed: set[int] = set()
    for lst in view.out.values():
        for e in lst:
            if e.etype == WAS_GENERATED_BY:
                out.append((f"{EX}n{e.src}", P_WGB, f"{EX}n{e.dst}"))
            elif e.etype == USED:
                out.append((f"{EX}n{e.src}", P_USED, f"{EX}n{e.dst}"))
            else:
                continue
            for nid in (e.src, e.dst):
                n = view.nodes[nid]
                if n.type == T_VERSION and nid not in typed:
                    typed.add(nid)
                    out.append((f"{EX}n{nid}", RDF_TYPE, C_VERSION if n.resolved else C_PLACEHOLDER))
    return out


def _ids(rows) -> set[int]:
    return {int(str(r).rsplit("/n", 1)[1].rstrip(">")) for r in rows}


class SparqlStore:
    """One RDF dataset with a named graph per principal view."""

    def __init__(self, backend: str, form: str = "tuned"):
        if backend not in BACKENDS or form not in ("tuned", "naive"):
            raise ValueError((backend, form))
        self.backend = backend
        self.form = form
        self.dir: str | None = None
        self.n_quads = 0
        if backend == "rdflib":
            from rdflib import Dataset

            self.ds = Dataset()
        else:
            import pyoxigraph as ox

            self.ox = ox
            if backend == "oxigraph-disk":
                self.dir = tempfile.mkdtemp(prefix="oxigraph-")
                self.store = ox.Store(self.dir)
            else:
                self.store = ox.Store()

    # ---------------------------------------------------------------- loading
    def load_view(self, name: str, triples: list[tuple[str, str, str]]) -> None:
        g = view_graph_iri(name)
        if self.backend == "rdflib":
            from rdflib import URIRef

            ctx = self.ds.graph(URIRef(g))
            for s, p, o in triples:
                ctx.add((URIRef(s), URIRef(p), URIRef(o)))
        else:
            ox = self.ox
            gn = ox.NamedNode(g)
            self.store.extend(ox.Quad(ox.NamedNode(s), ox.NamedNode(p), ox.NamedNode(o), gn) for s, p, o in triples)
        self.n_quads += len(triples)

    def flush(self) -> None:
        """Make the loaded data durable (on-disk backend only)."""
        if self.backend == "oxigraph-disk":
            self.store.flush()

    def size_bytes(self) -> int | None:
        if self.dir is None:
            return None
        return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(self.dir) for f in fs)

    def close(self) -> None:
        if self.dir:
            del self.store
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None

    # ---------------------------------------------------------------- queries
    def _select(self, q: str) -> list:
        if self.backend == "rdflib":
            return [r[0] for r in self.ds.query(q)]
        return [s[0].value for s in self.store.query(q)]

    def _ask(self, q: str) -> bool:
        if self.backend == "rdflib":
            return bool(self.ds.query(q).askAnswer)
        return bool(self.store.query(q))

    def upstream(self, view: str, vid: int) -> tuple[set[int], bool]:
        g, v = view_graph_iri(view), f"{EX}n{vid}"
        if self.form == "naive":
            found = self._select(
                f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ <{v}> {PATH}+ ?x . ?x <{RDF_TYPE}> <{C_VERSION}> }} }}")
            flag = self._ask(
                f"ASK {{ GRAPH <{g}> {{ <{v}> {PATH}* ?y . ?y <{P_WGB}> ?a . ?a <{P_USED}> ?s . "
                f"?s <{RDF_TYPE}> <{C_PLACEHOLDER}> }} }}")
            return _ids(found), flag
        reach = f"{{ SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ <{v}> {PATH}+ ?x }} }} }}"
        found = self._select(
            f"SELECT ?x WHERE {{ {reach} FILTER NOT EXISTS {{ GRAPH <{g}> {{ ?x <{RDF_TYPE}> <{C_PLACEHOLDER}> }} }} }}")
        flag = self._ask(f"ASK {{ {reach} GRAPH <{g}> {{ ?x <{RDF_TYPE}> <{C_PLACEHOLDER}> }} }}")
        return _ids(found), flag

    def downstream(self, view: str, vid: int) -> set[int]:
        g, v = view_graph_iri(view), f"{EX}n{vid}"
        if self.form == "naive":
            return _ids(self._select(
                f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ <{v}> ^{PATH}+ ?x . ?x <{RDF_TYPE}> <{C_VERSION}> }} }}"))
        return _ids(self._select(f"SELECT DISTINCT ?x WHERE {{ GRAPH <{g}> {{ <{v}> ^{PATH}+ ?x }} }}"))


def build_sparql_store(g: GraphStore, principals: dict[str, Principal], backend: str,
                       form: str = "tuned") -> SparqlStore:
    st = SparqlStore(backend, form)
    for name, p in principals.items():
        st.load_view(name, view_triples(g.visible_view(p)))
    st.flush()
    return st
