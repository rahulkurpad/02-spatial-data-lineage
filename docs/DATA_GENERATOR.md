# Synthetic workflow generator

Code: `src/spatial_lineage/generator.py`. Everything is generated from a seed; no input data is read.
Two calls with the same `WorkflowConfig` (including `seed`) produce byte-identical event lists
(`tests/test_generator.py::test_deterministic`).

## What is generated

A **ground-truth workflow** is a list of lineage events, one per processing-activity run. Each run
consumes zero or more existing asset versions and produces exactly one new asset version.

Layer 0 holds source captures (no inputs). Layers 1..`depth`-1 hold derived assets. A derived asset
consumes between 1 and `fan_in` input assets, mostly from the previous layer and occasionally
(`p_cross_layer`) from an older layer. Each asset is updated several times; every update is a new
version that supersedes the previous one and consumes the *latest available* versions of its
input assets at that moment, so version history and dependency structure interact.

Activity kinds cycle through `reproject, mosaic, classify, tile, filter, validate, export` by layer.
This is an illustrative analogy to an Earth-observation processing chain, not a model of any
operational system.

## Controlled parameters

| Parameter | Default | Controls |
|---|---|---|
| `n_versions` | 8000 | target number of asset versions (events); realized value is reported |
| `depth` | 12 | number of layers; maximum derivation depth is `depth - 1` |
| `fan_in` | 3 | maximum inputs per activity (uniform in `[1, fan_in]`); fan-out is emergent and measured |
| `versions_per_asset` | 3 | mean versions per asset (uniform in `[1, 2v-1]`) |
| `overlap` | 0.25 | source tile overlap ratio on a Morton-ordered grid over a 1000 x 1000 plane |
| `p_cross_layer` | 0.2 | share of inputs drawn from layers older than the previous one |
| `p_inferred` | 0.05 | share of `used` edges marked inferred with confidence in [0.5, 0.95] |
| `p_restricted` | 0.03 (benchmark) | probability a source is labeled level 2 or 3 |
| `p_declass` | 0.3 (benchmark) | probability a derived version is labeled below its inputs |
| `p_edge_extra` | 0.05 | probability an edge label exceeds its endpoints |
| `n_comps`, `p_comp` | 3, 0.3 | number of compartments; probability a source belongs to one |
| `p_miss` | 0 | event never delivered |
| `p_partial` | 0 | event delivered with a random subset of inputs removed |
| `p_dup` | 0 | event delivered 1 or 2 extra times |
| `p_delay`, `max_delay` | 0, 30 | delivery delayed by up to `max_delay` event-time units |

Realized structure (fan-in, fan-out, depth, restricted share, source overlap) is measured by
`workflow_characteristics` and written to `results/raw/generator.csv`; the paper reports realized
values, not only the requested ones.

## Spatial extents

Source assets tile a square grid ordered by Morton code. A tile's extent is its cell expanded by
`overlap * cell / 2` on each side. A derived asset's extent is the union of its inputs' extents,
scaled about its centre by a factor in `[0.6, 1.0]` and clipped to the plane. Extents are abstract
planar units, not geographic coordinates; the CRS string on each version is a label only.

## Policy labels

Every node has a level in `0..3` and an optional compartment in `0..n_comps-1`. Source labels are
drawn from `p_restricted` and `p_comp`. A derived version takes the maximum level of its inputs,
unless declassified (probability `p_declass`), in which case its level is drawn uniformly between 0
and that maximum. Compartments propagate from a random input unless declassified.

Each edge carries a level and a compartment bitmask that dominate both endpoints (level at least the
maximum endpoint level, mask the union of endpoint compartments); with probability `p_edge_extra` an
edge level is raised one step further. This *label dominance* invariant is what the non-interference
tests rely on; it is a property of the generator, and the paper states it as an assumption.

## Event schema

Events are plain dictionaries (JSON-serializable). The delivered stream is a list of
`(arrival_time, event)` pairs sorted by arrival time.

```json
{"eid": 17, "ts": 41.2,
 "act":   {"id": 901, "kind": "mosaic", "sw": "tool-2.1", "lvl": 0, "cmp": -1},
 "agent": {"id": 4}, "loc": {"id": 28},
 "in":    [[311, 0, 1.0, 0, 0], [320, 1, 0.8, 1, 0]],
 "out":   {"id": 912, "asset": 77, "seq": 2, "bbox": [10.0, 20.0, 80.0, 90.0],
           "crs": "EPSG:4326", "sum": "00ff...", "lvl": 0, "cmp": -1, "prev": 905, "slv": 0}}
```

`in` entries are `[version id, edge level, confidence, inferred flag, edge compartment mask]`.

## Fault injection

`make_stream` applies, per event and in this order: loss (`p_miss`), input truncation
(`p_partial`), duplication (`p_dup`), and per-delivery delay (`p_delay`, uniform in
`[0, max_delay]`). Arrival time is event time plus delay; the stream is sorted by arrival time, so
delays produce out-of-order delivery. Ground truth is retained separately for scoring.

## Public-safety

All identifiers are integers, all names are generic (`tool-N.M`, `EPSG:*` labels), and no real
imagery, coordinates, organizations or people appear anywhere in the data.
