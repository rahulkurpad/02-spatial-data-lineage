"""Synthetic spatial workflow generator with controlled structure and injected stream faults.

A ground-truth workflow is a list of lineage events (one per processing activity run). A delivery
stream is derived from it by dropping, truncating, duplicating and delaying events.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field

KINDS = ["ingest", "reproject", "mosaic", "classify", "tile", "filter", "validate", "export"]
CRS_POOL = ["EPSG:4326", "EPSG:3857", "EPSG:32610", "EPSG:32633", "EPSG:27700"]
EXTENT = 1000.0


@dataclass(frozen=True)
class WorkflowConfig:
    n_versions: int = 8000          # target number of asset-version nodes
    depth: int = 12                 # number of processing layers (layer 0 holds source captures)
    fan_in: int = 3                 # maximum inputs per activity; actual count is uniform in [1, fan_in]
    versions_per_asset: int = 3     # mean versions per asset; per-asset count uniform in [1, 2v-1]
    overlap: float = 0.25           # source tile overlap ratio, 0 = disjoint tiles
    p_cross_layer: float = 0.2      # probability an input is drawn from a layer older than depth-1
    p_inferred: float = 0.05        # share of used-edges marked inferred (confidence < 1)
    # policy labels
    p_restricted: float = 0.2       # probability a source is labeled level >= 2
    p_declass: float = 0.15         # probability a derived version is labeled below its inputs
    p_edge_extra: float = 0.05      # probability an edge carries a label above its endpoints
    n_comps: int = 3                # number of compartments
    p_comp: float = 0.3             # probability a source belongs to a compartment
    p_a1_violate: float = 0.0       # probability a used-edge label is set below its input's label (breaks A1)
    # stream faults
    p_miss: float = 0.0             # event never delivered
    p_partial: float = 0.0          # event delivered with some inputs omitted
    p_dup: float = 0.0              # event delivered again (1-2 extra copies)
    p_delay: float = 0.0            # delivery delayed
    max_delay: float = 30.0         # maximum delay, in event-time units
    seed: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Workflow:
    cfg: WorkflowConfig
    events: list[dict]
    stats: dict = field(default_factory=dict)


def _morton(x: int, y: int) -> int:
    code = 0
    for i in range(16):
        code |= ((x >> i) & 1) << (2 * i) | ((y >> i) & 1) << (2 * i + 1)
    return code


def _layer_sizes(n_assets: int, depth: int) -> list[int]:
    weights = [1.5] + [1.0] * (depth - 1)
    total = sum(weights)
    sizes = [max(2, round(n_assets * w / total)) for w in weights]
    return sizes


def generate_workflow(cfg: WorkflowConfig) -> Workflow:
    rng = random.Random(cfg.seed * 7919 + 17)
    n_assets = max(2 * cfg.depth, round(cfg.n_versions / cfg.versions_per_asset))
    sizes = _layer_sizes(n_assets, cfg.depth)
    next_id = [1]

    def new_id() -> int:
        v = next_id[0]
        next_id[0] += 1
        return v

    agents = [new_id() for _ in range(24)]
    locations = [new_id() for _ in range(8)]

    # Assets: bbox, level, comp per asset (level/comp of version 0; later versions reuse them).
    assets: list[list[dict]] = []
    for layer, size in enumerate(sizes):
        row: list[dict] = []
        if layer == 0:
            g = math.ceil(math.sqrt(size))
            cell = EXTENT / g
            cells = sorted(((i % g, i // g) for i in range(g * g)), key=lambda c: _morton(*c))[:size]
            for cx, cy in cells:
                pad = cell * cfg.overlap / 2
                bb = (max(0.0, cx * cell - pad), max(0.0, cy * cell - pad),
                      min(EXTENT, (cx + 1) * cell + pad), min(EXTENT, (cy + 1) * cell + pad))
                row.append({"id": new_id(), "bbox": bb, "layer": 0, "key": _morton(cx, cy)})
        else:
            prev = assets[layer - 1]
            for i in range(size):
                k = rng.randint(1, cfg.fan_in)
                anchor = int(i * len(prev) / size)
                lo = max(0, min(len(prev) - k, anchor - k // 2))
                picks = prev[lo:lo + k]
                older = [a for lyr in assets[: layer - 1] for a in lyr[:: max(1, len(lyr) // 40)]]
                inputs = []
                for p in picks:
                    if older and rng.random() < cfg.p_cross_layer:
                        inputs.append(rng.choice(older))
                    else:
                        inputs.append(p)
                ids = []
                for a in inputs:
                    if a["id"] not in ids:
                        ids.append(a["id"])
                inputs = [next(a for a in inputs if a["id"] == i_) for i_ in ids]
                x0 = min(a["bbox"][0] for a in inputs)
                y0 = min(a["bbox"][1] for a in inputs)
                x1 = max(a["bbox"][2] for a in inputs)
                y1 = max(a["bbox"][3] for a in inputs)
                f = rng.uniform(0.6, 1.0)
                cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) * f, (y1 - y0) * f
                bb = (max(0.0, cx - w / 2), max(0.0, cy - h / 2), min(EXTENT, cx + w / 2), min(EXTENT, cy + h / 2))
                row.append({"id": new_id(), "bbox": bb, "layer": layer, "inputs": inputs})
        assets.append(row)

    # Labels per asset (propagated from inputs; declassification lowers a derived label).
    for layer, row in enumerate(assets):
        for a in row:
            if layer == 0:
                if rng.random() < cfg.p_restricted:
                    a["lvl"] = 2 if rng.random() < 0.6 else 3
                else:
                    a["lvl"] = 0 if rng.random() < 0.6 else 1
                a["cmp"] = rng.randrange(cfg.n_comps) if (cfg.n_comps and rng.random() < cfg.p_comp) else -1
            else:
                mx = max(i["lvl"] for i in a["inputs"])
                a["lvl"] = rng.randint(0, mx) if (rng.random() < cfg.p_declass and mx > 0) else mx
                cmps = [i["cmp"] for i in a["inputs"] if i["cmp"] >= 0]
                a["cmp"] = rng.choice(cmps) if (cmps and rng.random() > cfg.p_declass) else -1

    # Per-asset version schedule.
    t_layer = 10.0
    sched = []  # (time, asset, seq)
    for layer, row in enumerate(assets):
        for a in row:
            nv = rng.randint(1, 2 * cfg.versions_per_asset - 1)
            a["nv"] = nv
            a["vids"] = [new_id() for _ in range(nv)]
            t = layer * t_layer + rng.uniform(0, t_layer * 0.5)
            for j in range(nv):
                sched.append((t, a, j))
                t += rng.uniform(t_layer * 0.5, t_layer * 2.0)
    sched.sort(key=lambda s: (s[0], s[1]["id"], s[2]))

    # latest known version per asset as time advances
    latest: dict[int, int] = {}
    latest_level: dict[int, int] = {}
    latest_cmp: dict[int, int] = {}
    events: list[dict] = []
    eid = 0
    sw_pool = [f"tool-{i % 5}.{i % 3}" for i in range(12)]
    for t, a, j in sched:
        eid += 1
        vid = a["vids"][j]
        lvl, cmp_ = a["lvl"], a["cmp"]
        inputs = []
        if a["layer"] > 0:
            for src in a["inputs"]:
                if src["id"] in latest:
                    pv = latest[src["id"]]
                    elv = max(lvl, latest_level[pv])
                    if rng.random() < cfg.p_edge_extra:
                        elv = min(3, elv + 1)
                    inferred = 1 if rng.random() < cfg.p_inferred else 0
                    conf = round(rng.uniform(0.5, 0.95), 2) if inferred else 1.0
                    icm = (0 if cmp_ < 0 else 1 << cmp_) | (0 if latest_cmp[pv] < 0 else 1 << latest_cmp[pv])
                    if cfg.p_a1_violate > 0 and rng.random() < cfg.p_a1_violate:
                        elv, icm = 0, 0
                    inputs.append([pv, elv, conf, inferred, icm])
        prev = a["vids"][j - 1] if j > 0 else None
        kind = KINDS[0] if a["layer"] == 0 else KINDS[1 + (a["layer"] - 1) % (len(KINDS) - 1)]
        pv_level = latest_level.get(prev, lvl) if prev is not None else lvl
        ev = {
            "eid": eid,
            "ts": round(t, 4),
            "act": {"id": new_id(), "kind": kind, "sw": rng.choice(sw_pool), "lvl": lvl, "cmp": cmp_},
            "agent": {"id": rng.choice(agents)},
            "loc": {"id": rng.choice(locations)},
            "in": inputs,
            "out": {
                "id": vid, "asset": a["id"], "seq": j, "bbox": [round(x, 3) for x in a["bbox"]],
                "crs": CRS_POOL[a["id"] % len(CRS_POOL)], "sum": f"{rng.getrandbits(64):016x}",
                "lvl": lvl, "cmp": cmp_, "prev": prev, "slv": max(lvl, pv_level),
            },
        }
        latest[a["id"]] = vid
        latest_level[vid] = lvl
        latest_cmp[vid] = cmp_
        events.append(ev)

    n_edges = sum(5 + len(e["in"]) + (1 if e["out"]["prev"] is not None else 0) for e in events)
    stats = {"events": len(events), "versions": len(events), "assets": n_assets, "edges": n_edges,
             "layers": cfg.depth}
    return Workflow(cfg, events, stats)


def make_stream(wf: Workflow, seed: int | None = None) -> list[tuple[float, dict]]:
    """Apply stream faults to ground-truth events; return (arrival_time, event) sorted by arrival."""
    cfg = wf.cfg
    rng = random.Random((cfg.seed if seed is None else seed) * 104729 + 3)
    out: list[tuple[float, dict]] = []
    for ev in wf.events:
        if rng.random() < cfg.p_miss:
            continue
        e = ev
        if ev["in"] and rng.random() < cfg.p_partial:
            keep = [x for x in ev["in"] if rng.random() < 0.5]
            if len(keep) == len(ev["in"]):
                keep = keep[:-1]
            e = {**ev, "in": keep}
        copies = 1 + (rng.randint(1, 2) if rng.random() < cfg.p_dup else 0)
        for c in range(copies):
            delay = rng.uniform(0, cfg.max_delay) if rng.random() < cfg.p_delay else 0.0
            if c > 0:
                delay += rng.uniform(0, 1.0)
            out.append((ev["ts"] + delay, e))
    out.sort(key=lambda x: (x[0], x[1]["eid"]))
    return out


def workflow_characteristics(wf: Workflow) -> dict:
    """Measured structural properties of a generated workflow (used to report realized parameters)."""
    ev = wf.events
    by_vid = {e["out"]["id"]: e for e in ev}
    indeg = [len(e["in"]) for e in ev if e["in"]]
    outdeg: dict[int, int] = {}
    for e in ev:
        for v, *_ in e["in"]:
            outdeg[v] = outdeg.get(v, 0) + 1
    depth: dict[int, int] = {}
    for e in ev:  # events are in time order, so inputs precede outputs
        depth[e["out"]["id"]] = 1 + max((depth[v[0]] for v in e["in"]), default=-1)
    levels = [e["out"]["lvl"] for e in ev]
    boxes = [e["out"]["bbox"] for e in ev if e["out"]["seq"] == 0 and not e["in"]]
    boxes_s = sorted(boxes)
    ov = [0] * len(boxes_s)
    for i, a in enumerate(boxes_s):
        for j in range(i + 1, len(boxes_s)):
            b = boxes_s[j]
            if b[0] >= a[2]:
                break
            if min(a[3], b[3]) - max(a[1], b[1]) > 0 and min(a[2], b[2]) - max(a[0], b[0]) > 0:
                ov[i] += 1
                ov[j] += 1
    return {
        "versions": len(ev),
        "mean_fan_in": sum(indeg) / max(1, len(indeg)),
        "mean_fan_out": sum(outdeg.values()) / max(1, len(outdeg)),
        "max_fan_out": max(outdeg.values(), default=0),
        "max_derivation_depth": max(depth.values()),
        "mean_derivation_depth": sum(depth.values()) / len(depth),
        "frac_restricted_versions": sum(1 for lv in levels if lv >= 2) / len(levels),
        "source_overlap_neighbors": sum(ov) / max(1, len(ov)),
        "n_events_with_inputs": len(indeg),
        "n_distinct_versions": len(by_vid),
    }
