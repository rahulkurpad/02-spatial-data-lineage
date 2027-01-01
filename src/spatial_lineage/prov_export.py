"""PROV-JSON and PROV-O (Turtle, with GeoSPARQL geometry literals) export, plus a PROV-CONSTRAINTS subset checker.

Mapping rules are in MAPPING and drive the table in the paper. The checker implements the subset of PROV-CONSTRAINTS
listed in CHECKS. It does not implement normalization or the inference rules, so it reports violations of those
constraints and says nothing about the rest.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .graph_store import GraphStore
from .model import (
    SPECIALIZATION_OF,
    SUPERSEDES,
    T_ACTIVITY,
    T_AGENT,
    T_ASSET,
    T_LOCATION,
    T_VERSION,
    USED,
    WAS_ASSOCIATED_WITH,
    WAS_ATTRIBUTED_TO,
    WAS_GENERATED_BY,
    WAS_STORED_AT,
)

NS = {"ex": "https://example.org/lineage#", "geo": "http://www.opengis.net/ont/geosparql#",
      "lin": "https://example.org/lineage-model#"}

# (model element, PROV-DM, PROV-O, ISO 19115-3 lineage schema element, note)
MAPPING = [
    ("Asset", "Entity", "prov:Entity", "(none)", "Logical identity of a product."),
    ("AssetVersion", "Entity", "prov:Entity", "LI\\_Source",
     "Immutable state. Extent: LI\\_Source.scope (MD\\_Scope extent); CRS: sourceReferenceSystem."),
    ("Processing level", "Attribute", "lin:processingLevel", "LE\\_Source.processedLevel", "Free text such as L1C."),
    ("Activity", "Activity", "prov:Activity", "LI\\_ProcessStep",
     "stepDateTime from the event time. Tool and version: LE\\_Processing.softwareReference."),
    ("Agent", "Agent", "prov:Agent", "LI\\_ProcessStep.processor", "A responsibility in ISO."),
    ("used", "Usage", "prov:used", "LI\\_ProcessStep.source", ""),
    ("wasGeneratedBy", "Generation", "prov:wasGeneratedBy", "LE\\_ProcessStep.output; LI\\_Source.sourceStep", ""),
    ("wasAssociatedWith", "Association", "prov:wasAssociatedWith", "LI\\_ProcessStep.processor", ""),
    ("wasAttributedTo", "Attribution", "prov:wasAttributedTo", "(none)", "Closest ISO element is a citation party."),
    ("wasStoredAt", "Location", "prov:atLocation", "(none)", "Storage is outside the lineage schema."),
    ("specializationOf", "Specialization", "prov:specializationOf", "(none)", "Version to asset."),
    ("supersedes", "Revision", "prov:wasRevisionOf", "(none)", "Version to predecessor."),
    ("used + wasGeneratedBy", "Derivation", "prov:wasDerivedFrom", "LI\\_Lineage.source / sourceStep",
     "Computed, exported with activity, generation and usage."),
    ("Footprint", "Location", "geo:hasGeometry / geo:asWKT", "LI\\_Source.scope", "Longitude/latitude polygon."),
    ("Confidence, inferred flag", "Attribute", "lin:confidence, lin:inferred", "(none)", "Quality is ISO 19157-1 scope."),
    ("Access label", "Attribute", "lin:level, lin:compartment", "(none)", "Constraints are outside lineage."),
]

CHECKS = [
    ("typing", "Constraint 50", "relation endpoints have the declared types"),
    ("key-object", "Constraint 22", "every identifier is declared exactly once"),
    ("unique-generation", "Constraint 24", "an entity has at most one generating activity"),
    ("start-precedes-end", "Constraint 30", "activity start is not after its end"),
    ("usage-within-activity", "Constraint 33", "usage time lies within the activity"),
    ("generation-within-activity", "Constraint 34", "generation time lies within the activity"),
    ("generation-precedes-usage", "Constraint 37", "generation is not after any usage of the entity"),
    ("derivation-usage-generation-ordering", "Constraint 41", "the usage precedes the derived entity's generation"),
    ("derivation-generation-generation-ordering", "Constraint 42", "source generation strictly precedes derived"),
    ("specialization-acyclic", "Constraint 52 with transitivity", "specialization chains have no cycle"),
    ("impossible-specialization-reflexive", "Constraint 52", "no entity specializes itself"),
    ("entity-activity-disjoint", "Constraint 55", "no identifier is both entity and activity"),
]


def _iso(ts: float, t0: datetime, unit: str) -> str:
    return (t0 + timedelta(**{unit: ts})).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _wkt(geom) -> str:
    return "POLYGON((" + ", ".join(f"{x:.6f} {y:.6f}" for x, y in geom) + "))"


def export_prov_json(g: GraphStore, t0: datetime | None = None, unit: str = "days") -> dict:
    """Serialize the whole store as a PROV-JSON document (W3C member submission)."""
    t0 = t0 or datetime(2024, 1, 1, tzinfo=timezone.utc)
    doc: dict = {"prefix": dict(NS), "entity": {}, "activity": {}, "agent": {}, "used": {}, "wasGeneratedBy": {},
                 "wasAssociatedWith": {}, "wasAttributedTo": {}, "specializationOf": {}, "wasDerivedFrom": {}}
    loc_of: dict[int, int] = {}
    prefix = {T_VERSION: "ex:v", T_ASSET: "ex:asset", T_ACTIVITY: "ex:act", T_AGENT: "ex:agent", T_LOCATION: "ex:loc"}

    def ident(nid: int) -> str:
        return f"{prefix[g.nodes[nid].type]}{nid}"

    gen_rec: dict[int, tuple[str, int, float]] = {}
    for n in sorted(g.nodes.values(), key=lambda x: x.id):
        i = ident(n.id)
        if n.type in (T_VERSION, T_ASSET):
            attrs: dict = {"prov:type": "lin:AssetVersion" if n.type == T_VERSION else "lin:Asset"}
            if n.type == T_VERSION:
                if n.resolved:
                    attrs.update({"lin:crs": n.crs, "lin:checksum": n.checksum, "lin:level": n.level,
                                  "lin:sequence": n.seq, "prov:generatedAtTime": _iso(n.ts, t0, unit)})
                    if n.kind:
                        attrs["lin:processingLevel"] = n.kind
                else:
                    attrs["lin:placeholder"] = True
            doc["entity"][i] = attrs
        elif n.type == T_ACTIVITY:
            t = _iso(n.ts, t0, unit)
            doc["activity"][i] = {"prov:startTime": t, "prov:endTime": t, "lin:kind": n.kind, "lin:software": n.sw}
        elif n.type == T_AGENT:
            doc["agent"][i] = {"prov:type": "prov:SoftwareAgent"}
    n_use = n_gen = 0
    for src in sorted(g.out):
        for e in sorted(g.out[src], key=lambda x: (x.dst, x.etype)):
            s, d = ident(e.src), ident(e.dst)
            at = _iso(e.ts, t0, unit)
            if e.etype == USED:
                n_use += 1
                doc["used"][f"ex:use{n_use}"] = {"prov:activity": s, "prov:entity": d, "prov:time": at,
                                                 "lin:confidence": e.conf, "lin:inferred": bool(e.inferred),
                                                 "lin:edgeLevel": e.level}
            elif e.etype == WAS_GENERATED_BY:
                n_gen += 1
                doc["wasGeneratedBy"][f"ex:gen{n_gen}"] = {"prov:entity": s, "prov:activity": d, "prov:time": at}
                gen_rec[e.src] = (f"ex:gen{n_gen}", e.dst, e.ts)
            elif e.etype == WAS_ASSOCIATED_WITH:
                doc["wasAssociatedWith"][f"ex:assoc{len(doc['wasAssociatedWith']) + 1}"] = {
                    "prov:activity": s, "prov:agent": d}
            elif e.etype == WAS_ATTRIBUTED_TO:
                doc["wasAttributedTo"][f"ex:attr{len(doc['wasAttributedTo']) + 1}"] = {"prov:entity": s, "prov:agent": d}
            elif e.etype == WAS_STORED_AT:
                loc_of[e.src] = e.dst
            elif e.etype == SPECIALIZATION_OF:
                doc["specializationOf"][f"ex:spec{len(doc['specializationOf']) + 1}"] = {
                    "prov:specificEntity": s, "prov:generalEntity": d}
            elif e.etype == SUPERSEDES:
                doc["wasDerivedFrom"][f"ex:rev{len(doc['wasDerivedFrom']) + 1}"] = {
                    "prov:generatedEntity": s, "prov:usedEntity": d, "prov:type": "prov:Revision"}
    for vid, lid in loc_of.items():
        if ident(vid) in doc["entity"]:
            doc["entity"][ident(vid)]["prov:atLocation"] = f"ex:loc{lid}"
    uses_by_act: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for uid, u in doc["used"].items():
        uses_by_act[u["prov:activity"]].append((uid, u["prov:entity"]))
    for vid, (gid, aid, _ts) in gen_rec.items():
        act = f"ex:act{aid}"
        for uid, ent in uses_by_act.get(act, ()):
            doc["wasDerivedFrom"][f"ex:der{len(doc['wasDerivedFrom']) + 1}"] = {
                "prov:generatedEntity": ident(vid), "prov:usedEntity": ent, "prov:activity": act,
                "prov:generation": gid, "prov:usage": uid}
    for k in [k for k, v in doc.items() if isinstance(v, dict) and not v and k != "prefix"]:
        del doc[k]
    return doc


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ")


def validate_prov_json(doc: dict) -> dict:
    """Run the CHECKS subset. Returns {'checked': {name: n_instances}, 'violations': [(name, detail)]}."""
    ent, act, agt = doc.get("entity", {}), doc.get("activity", {}), doc.get("agent", {})
    used, gen = doc.get("used", {}), doc.get("wasGeneratedBy", {})
    spec, der = doc.get("specializationOf", {}), doc.get("wasDerivedFrom", {})
    checked: dict[str, int] = defaultdict(int)
    bad: list[tuple[str, str]] = []

    def fail(name: str, detail: str) -> None:
        bad.append((name, detail))

    ids = [*ent, *act, *agt]
    checked["key-object"] += len(ids)
    if len(ids) != len(set(ids)):
        fail("key-object", "duplicate identifier")
    checked["entity-activity-disjoint"] += len(ent)
    for i in set(ent) & set(act):
        fail("entity-activity-disjoint", i)
    for rid, r in used.items():
        checked["typing"] += 1
        if r["prov:activity"] not in act or r["prov:entity"] not in ent:
            fail("typing", f"used {rid}")
    for rid, r in gen.items():
        checked["typing"] += 1
        if r["prov:activity"] not in act or r["prov:entity"] not in ent:
            fail("typing", f"wasGeneratedBy {rid}")
    for rel, a_key, b_key, a_set, b_set in (("wasAssociatedWith", "prov:activity", "prov:agent", act, agt),
                                            ("wasAttributedTo", "prov:entity", "prov:agent", ent, agt),
                                            ("specializationOf", "prov:specificEntity", "prov:generalEntity", ent, ent),
                                            ("wasDerivedFrom", "prov:generatedEntity", "prov:usedEntity", ent, ent)):
        for rid, r in doc.get(rel, {}).items():
            checked["typing"] += 1
            if r[a_key] not in a_set or r[b_key] not in b_set:
                fail("typing", f"{rel} {rid}")
    by_entity: dict[str, list[str]] = defaultdict(list)
    for rid, r in gen.items():
        by_entity[r["prov:entity"]].append(rid)
    for e, rids in by_entity.items():
        checked["unique-generation"] += 1
        if len(rids) > 1:
            fail("unique-generation", e)
    start = {a: _parse(v["prov:startTime"]) for a, v in act.items()}
    end = {a: _parse(v["prov:endTime"]) for a, v in act.items()}
    for a in act:
        checked["start-precedes-end"] += 1
        if start[a] > end[a]:
            fail("start-precedes-end", a)
    gtime = {r["prov:entity"]: _parse(r["prov:time"]) for r in gen.values()}
    for rid, r in used.items():
        a, t = r["prov:activity"], _parse(r["prov:time"])
        checked["usage-within-activity"] += 1
        if a in act and not (start[a] <= t <= end[a]):
            fail("usage-within-activity", rid)
        e = r["prov:entity"]
        if e in gtime:
            checked["generation-precedes-usage"] += 1
            if gtime[e] > t:
                fail("generation-precedes-usage", rid)
    for rid, r in gen.items():
        a, t = r["prov:activity"], _parse(r["prov:time"])
        checked["generation-within-activity"] += 1
        if a in act and not (start[a] <= t <= end[a]):
            fail("generation-within-activity", rid)
    for rid, r in der.items():
        if r.get("prov:type") == "prov:Revision" or "prov:usage" not in r:
            continue  # revisions and unqualified (catalogue-derived) derivations carry no usage or generation
        u, g = used[r["prov:usage"]], gen[r["prov:generation"]]
        checked["derivation-usage-generation-ordering"] += 1
        if _parse(u["prov:time"]) > _parse(g["prov:time"]):
            fail("derivation-usage-generation-ordering", rid)
        checked["derivation-generation-generation-ordering"] += 1
        e1, e2 = r["prov:usedEntity"], r["prov:generatedEntity"]
        if e1 in gtime and e2 in gtime and not gtime[e1] < gtime[e2]:
            fail("derivation-generation-generation-ordering", rid)
    parent: dict[str, str] = {}
    for rid, r in spec.items():
        checked["impossible-specialization-reflexive"] += 1
        if r["prov:specificEntity"] == r["prov:generalEntity"]:
            fail("impossible-specialization-reflexive", rid)
        parent[r["prov:specificEntity"]] = r["prov:generalEntity"]
    for e in parent:
        checked["specialization-acyclic"] += 1
        seen, cur = set(), e
        while cur in parent:
            if cur in seen:
                fail("specialization-acyclic", e)
                break
            seen.add(cur)
            cur = parent[cur]
    return {"checked": dict(checked), "violations": bad}


def prov_json_roundtrip(doc: dict) -> dict:
    """Independent syntax check: parse with the `prov` package, re-serialize, and compare record counts."""
    from prov.model import ProvDocument

    d = ProvDocument.deserialize(content=json.dumps(doc), format="json")
    again = json.loads(d.serialize(format="json"))
    kinds = ["entity", "activity", "agent", "used", "wasGeneratedBy", "wasAssociatedWith", "wasAttributedTo",
             "specializationOf", "wasDerivedFrom"]
    n_in = {k: len(doc.get(k, {})) for k in kinds}
    n_out = {k: len(again.get(k, {})) for k in kinds}
    provn = d.get_provn()
    return {"counts_in": n_in, "counts_out": n_out, "match": n_in == n_out, "provn_chars": len(provn)}


def to_rdf(doc: dict, g: GraphStore):
    """PROV-O graph (rdflib) built from the PROV-JSON document, with GeoSPARQL geometries for versions."""
    from rdflib import RDF, Graph, Literal, Namespace, URIRef
    from rdflib.namespace import PROV, XSD

    EX, GEO, LIN = Namespace(NS["ex"]), Namespace(NS["geo"]), Namespace(NS["lin"])
    rg = Graph()
    rg.bind("prov", PROV)
    rg.bind("ex", EX)
    rg.bind("geo", GEO)
    rg.bind("lin", LIN)

    def u(s: str) -> URIRef:
        return EX[s.split(":", 1)[1]]

    for e, a in doc["entity"].items():
        rg.add((u(e), RDF.type, PROV.Entity))
        if "lin:processingLevel" in a:
            rg.add((u(e), LIN.processingLevel, Literal(a["lin:processingLevel"])))
        if "prov:atLocation" in a:
            rg.add((u(e), PROV.atLocation, u(a["prov:atLocation"])))
    for a, v in doc["activity"].items():
        rg.add((u(a), RDF.type, PROV.Activity))
        rg.add((u(a), PROV.startedAtTime, Literal(v["prov:startTime"], datatype=XSD.dateTime)))
        rg.add((u(a), PROV.endedAtTime, Literal(v["prov:endTime"], datatype=XSD.dateTime)))
    for a in doc["agent"]:
        rg.add((u(a), RDF.type, PROV.Agent))
    for r in doc.get("used", {}).values():
        rg.add((u(r["prov:activity"]), PROV.used, u(r["prov:entity"])))
    for r in doc.get("wasGeneratedBy", {}).values():
        rg.add((u(r["prov:entity"]), PROV.wasGeneratedBy, u(r["prov:activity"])))
    for r in doc.get("wasAssociatedWith", {}).values():
        rg.add((u(r["prov:activity"]), PROV.wasAssociatedWith, u(r["prov:agent"])))
    for r in doc.get("wasAttributedTo", {}).values():
        rg.add((u(r["prov:entity"]), PROV.wasAttributedTo, u(r["prov:agent"])))
    for r in doc.get("specializationOf", {}).values():
        rg.add((u(r["prov:specificEntity"]), PROV.specializationOf, u(r["prov:generalEntity"])))
    for r in doc.get("wasDerivedFrom", {}).values():
        pred = PROV.wasRevisionOf if r.get("prov:type") == "prov:Revision" else PROV.wasDerivedFrom
        rg.add((u(r["prov:generatedEntity"]), pred, u(r["prov:usedEntity"])))
    wkt = GEO.wktLiteral
    for n in g.nodes.values():
        if n.type == T_VERSION and n.resolved and n.bbox:
            geom = n.geom or ((n.bbox[0], n.bbox[1]), (n.bbox[2], n.bbox[1]), (n.bbox[2], n.bbox[3]),
                              (n.bbox[0], n.bbox[3]), (n.bbox[0], n.bbox[1]))
            node = EX[f"geom{n.id}"]
            rg.add((EX[f"v{n.id}"], GEO.hasGeometry, node))
            rg.add((node, RDF.type, GEO.Geometry))
            rg.add((node, GEO.asWKT, Literal(_wkt(geom), datatype=wkt)))
    return rg


SPARQL_UPSTREAM = (
    "PREFIX prov: <http://www.w3.org/ns/prov#> "
    "SELECT DISTINCT ?x WHERE { <%s> (prov:wasGeneratedBy/prov:used)+ ?x }"
)


def sparql_upstream(rg, vid: int) -> set[int]:
    """Upstream versions by a SPARQL property path over PROV-O (no policy, no hop limit)."""
    q = SPARQL_UPSTREAM % (NS["ex"] + f"v{vid}")
    return {int(str(r[0]).rsplit("v", 1)[1]) for r in rg.query(q)}
