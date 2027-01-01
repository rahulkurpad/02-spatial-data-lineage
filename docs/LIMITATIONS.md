# Limitations

These limits apply to the code, the measurements and the paper.

1. **Mostly synthetic; real metadata for four areas and three years.** Levels L0-L2 of the Earth-observation workloads come from public catalogue metadata and their links are inferred from identifiers; composites, classification, delivered maps, the restricted zone and all labels are modeled by fixed rules (the zone is placed at the same relative position in every area). No observed processing logs were used. Public traceability records confirm datastrips and report obsolescence, but name no L1C input of an L2A product, and the Landsat metadata files that name a Level-1 parent need a sign-in, so all inter-level links stay inferred. Real reprocessing appears in two of twelve region-years (22 products from two datatakes), and in Bavaria 2024 all affected products have high cloud cover, so what was built from them is modeled and its size depends on a modeled cloud rule; the 05.10 to 05.11 baseline analysis is an author-defined what-if and not an observed reprocessing. Graph
   shape (layered, acyclic, uniform fan-in, bounded depth) and arrival behaviour are modeled, not
   observed. Result sizes of lineage queries are small (tens to hundreds of versions) except in the
   deep and high-fan-in sweeps, and absolute latencies depend on that.
2. **Stores and runtimes.** The "graph" store is a pure-Python adjacency-list structure; the
   baselines are SQLite, rdflib and Oxigraph called from Python. Differences mix data model, storage engine, language runtime
   and durability: the graph store and rdflib are memory-only, the SQLite file and Oxigraph disk variants are durable and
   were read warm. SPARQL property paths cannot check labels per step, so the SPARQL engines run over materialized
   per-principal views, and their latency depends strongly on how the query is written. Two SPARQL servers
   (Oxigraph server and Apache Jena GeoSPARQL Fuseki on TDB2) were run as local processes on the same machine, over
   loopback HTTP, with the same N-Quads data and the same query text. No property-graph server, relational server
   (for example PostGIS) or document store was run, and no server was tuned beyond defaults (Fuseki heap 2 GiB).
   Oxigraph has no GeoSPARQL functions, so its spatial answers are refined in the client. Neither server enforced
   access control in the configuration used: per-principal isolation is the client choosing its named graph, and a
   client that names no graph reads every view. Fuseki's own per-graph access control needs user credentials, which
   this study does not use, and was not evaluated.
3. **Single machine; limited concurrency; no cold cache.** Timings come from one laptop-class machine and no
   network beyond loopback. Concurrency is up to eight client threads in one Python process (the graph store,
   SQLite and embedded Oxigraph share its interpreter lock) and one writer with four readers; it is a correctness test
   and a small throughput sweep, not a load test. "First" latencies are the first query after restarting a server or
   reopening a store; the operating-system page cache was not dropped, so no result is a cold-cache result. Latency of
   every engine also depends on client idle time between requests (measured separately), which the warm protocol does
   not control, and the server run shared the machine with other workloads (load averages in `results/manifest.json`).
4. **Relational baseline is one design.** One schema (typed edge table, two covering indexes, R-tree
   for extents) and recursive common table expressions. Other relational designs (closure tables,
   materialized derivation edges, path enumeration) may behave differently.
5. **Policy model is simple.** Levels plus compartments, with node labels and edge labels. Label
   dominance (edge label at least as restrictive as both endpoints) is assumed by the non-interference
   argument and holds by construction in the generator. If a deployment violates it, the guarantee
   does not hold. Timing side channels, inference from aggregate statistics outside the query API, and
   attacks on the storage layer are out of scope. Non-interference is tested, not formally verified.
6. **Incompleteness detection is limited.** Missing events are detected through dangling references.
   Instrumentation gaps that silently drop input links (partial events) are not detectable by
   structure alone, and the experiments quantify that blind spot.
7. **Spatial predicate.** About 6% of the catalogue footprints are slightly non-convex, where the separating-axis oracle can only over-report overlap; agreement with shapely and pyproj was complete in the tested windows. Synthetic workloads use planar boxes and never interpret the CRS label. The Earth-observation workload uses lon/lat footprint polygons and windows in EPSG:4326, 3857 or WGS 84 UTM zones; no geodesic edges, antimeridian wrapping, polar caps or other CRSs.
8. **Statistics.** The Bavaria 2024 spatial experiment has 864 rows but 72 (window centre, map) pairs, which are the largest defensible number of independent units; its intervals resample pairs. Across region-years the pooled intervals come from a nested bootstrap over regions, region-years and pairs; with four regions they are indicative and the pairs-only interval is reported beside them. The reference implementation's separating-axis test over-reports on non-convex footprints; where it disagreed with the stores, shapely sided with the stores, and agreement between stores and the reference implementation is a regression check, not independent evidence, because they share predicates.
   Other statistics notes: Intervals are BCa bootstrap intervals over ten independent seeds (five for A1,
   ingestion and storage), not over individual queries. They are indicative: BCa under-covers at these
   sample sizes. The Earth-observation workload is one fixed snapshot with one query sample, so its
   latencies and spatial results carry no interval. Zero counts are reported as counts, not as intervals.
9. **No claim of review.** This is an unreviewed manuscript and software artifact.
10. **Baselines.** The graph store is in-memory Python, SQLite is a C engine with optional durability, rdflib is
    in-memory Python and Oxigraph is Rust in memory or on RocksDB. No database server, property-graph server or
    GeoSPARQL function was run. SQL bounded-hop queries revisit nodes; SPARQL 1.1 cannot express hop limits or
    shortest paths.
11. **PROV and ISO.** The checker covers a listed subset of PROV-CONSTRAINTS (no normalization or inference). The ISO
    column of the mapping table is read from the public ISO 19115-3 XML schema, not from the standard text.
12. **Timing.** Queries are timed with shuffled engine order and repeated runs, on a shared laptop without CPU pinning.
13. **Call cost and the SQL ratio.** The graph-over-SQLite latency ratio mixes data model, language runtime and durability. A call-cost study with in-memory and file-backed SQLite and two trivial statements shows that the fixed cost of a sqlite3 call (about 2 microseconds) does not explain the one-hop gap, but does not remove the confounding or decompose the rest; no server-based graph database was run.
14. **A1 violations.** When edge labels do not dominate endpoint labels, deleting hidden events changes the incomplete flag but no result set in the measured runs; the leak is an existence signal.
15. **Observed workflow is small.** The executed raster workflow is 25 steps over 12 windows of about 1 MB from one
    sensing in two processing baselines, four runs, and a 3.7 by 2.8 km area. It shows that observed provenance can
    drive exact reprocessing and be queried, not how a production processing system behaves. The policy labels on
    its graph are modeled. Execution times are single observations, not benchmarks.
16. **Provenance of the numbers.** The code tree hash covers code and data, not the paper; the full run started from a clean committed tree.
