"""Shared vocabulary: node/edge types, principals, and event-to-record conversion."""

from __future__ import annotations

from dataclasses import dataclass

# Node types.
T_VERSION, T_ACTIVITY, T_AGENT, T_LOCATION, T_ASSET = 0, 1, 2, 3, 4

# Edge types, named after W3C PROV relations; edges point backwards in time (PROV direction).
USED, WAS_GENERATED_BY, WAS_ASSOCIATED_WITH, WAS_ATTRIBUTED_TO = 1, 2, 3, 4
WAS_STORED_AT, SUPERSEDES, SPECIALIZATION_OF = 5, 6, 7
LINEAGE_EDGES = (USED, WAS_GENERATED_BY)

LEVELS = 4  # 0 public .. 3 restricted
NO_COMP = -1


class NodeNotFound(KeyError):
    """Raised for absent, unresolved and policy-hidden versions alike, with an identical message."""

    def __init__(self, node_id: int):
        super().__init__(node_id)
        self.node_id = node_id

    def __str__(self) -> str:
        return f"version {self.node_id} not found"


@dataclass(frozen=True)
class Principal:
    """Clearance level plus compartment set. comps=None grants every compartment.

    enforce=False selects the unlabelled code path: no label is read, so it is the cost control for enforcement.
    """

    clearance: int
    comps: frozenset[int] | None = None
    enforce: bool = True

    @staticmethod
    def root() -> Principal:
        return Principal(LEVELS - 1, None)

    @staticmethod
    def unlabelled() -> Principal:
        return Principal(LEVELS - 1, None, False)

    def deny_mask(self) -> int:
        """Bitmask of compartments this principal may not see (edges carry a compartment bitmask)."""
        if self.comps is None or not self.enforce:
            return 0
        allowed = 0
        for c in self.comps:
            allowed |= 1 << c
        return ~allowed & 0xFFFF

    def sees(self, level: int, comp: int) -> bool:
        if not self.enforce:
            return True
        if level > self.clearance:
            return False
        return comp == NO_COMP or self.comps is None or comp in self.comps


@dataclass
class NodeRec:
    id: int
    type: int
    resolved: int
    level: int
    comp: int
    bbox: tuple[float, float, float, float] | None
    asset: int
    seq: int
    ts: float
    kind: str
    sw: str
    crs: str
    checksum: str
    geom: tuple[tuple[float, float], ...] | None = None


@dataclass
class EdgeRec:
    src: int
    dst: int
    etype: int
    level: int
    conf: float
    inferred: int
    ts: float
    cm: int = 0


def event_to_records(ev: dict) -> tuple[list[NodeRec], list[EdgeRec], list[NodeRec]]:
    """Convert an event into (resolved nodes, edges, stub nodes for referenced-but-unseen versions)."""
    out, act, ts = ev["out"], ev["act"], ev["ts"]
    nodes = [
        NodeRec(act["id"], T_ACTIVITY, 1, act["lvl"], act["cmp"], None, 0, 0, ts, act["kind"], act["sw"], "", ""),
        NodeRec(
            out["id"], T_VERSION, 1, out["lvl"], out["cmp"], tuple(out["bbox"]), out["asset"], out["seq"],
            ts, out.get("plevel", ""), "", out["crs"], out["sum"],
            tuple((float(x), float(y)) for x, y in out["geom"]) if out.get("geom") else None,
        ),
        NodeRec(ev["agent"]["id"], T_AGENT, 1, 0, NO_COMP, None, 0, 0, ts, "", "", "", ""),
        NodeRec(ev["loc"]["id"], T_LOCATION, 1, 0, NO_COMP, None, 0, 0, ts, "", "", "", ""),
        NodeRec(out["asset"], T_ASSET, 1, 0, NO_COMP, None, 0, 0, ts, "", "", "", ""),
    ]
    lvl = out["lvl"]
    cm = 0 if out["cmp"] < 0 else 1 << out["cmp"]
    edges = [
        EdgeRec(out["id"], act["id"], WAS_GENERATED_BY, lvl, 1.0, 0, ts, cm),
        EdgeRec(act["id"], ev["agent"]["id"], WAS_ASSOCIATED_WITH, lvl, 1.0, 0, ts, cm),
        EdgeRec(out["id"], ev["agent"]["id"], WAS_ATTRIBUTED_TO, lvl, 1.0, 0, ts, cm),
        EdgeRec(out["id"], ev["loc"]["id"], WAS_STORED_AT, lvl, 1.0, 0, ts, cm),
        EdgeRec(out["id"], out["asset"], SPECIALIZATION_OF, lvl, 1.0, 0, ts, cm),
    ]
    stubs: list[NodeRec] = []
    for vid, elv, conf, inf, icm in ev["in"]:
        edges.append(EdgeRec(act["id"], vid, USED, elv, conf, inf, ts, icm))
        stubs.append(NodeRec(vid, T_VERSION, 0, elv, NO_COMP, None, 0, 0, ts, "", "", "", ""))
    if out["prev"] is not None:
        edges.append(EdgeRec(out["id"], out["prev"], SUPERSEDES, out["slv"], 1.0, 0, ts, cm))
        stubs.append(NodeRec(out["prev"], T_VERSION, 0, out["slv"], NO_COMP, None, 0, 0, ts, "", "", "", ""))
    return nodes, edges, stubs
