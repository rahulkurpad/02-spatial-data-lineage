# Cover letter

To the program chairs of the IEEE International Conference on eScience (primary venue; if the paper is sent to IEEE Access instead, address the editor and keep the body):

I submit "Version-Aware, CRS-Aware and Policy-Filtered Lineage for Earth-Observation Products: Public Catalogue Metadata, an Executed Raster Workflow and Local SPARQL Servers" for consideration as a full paper.

**What the paper does.** It describes a version-aware lineage model for Earth-observation products with a PROV export, a CRS-aware spatial predicate and policy-filtered traversal, and evaluates it on public Sentinel-2 and Landsat catalogue metadata from four regions (Bavaria, the Central Valley of California, central Kenya, Victoria in Australia) and three years (2019, 2022, 2024), on public Copernicus traceability records, on a small raster workflow that it executes on public Sentinel-2 windows while recording provenance, and on a synthetic generator. Five questions structure the evaluation: whether public metadata and traceability records identify real reprocessing, how much CRS handling changes spatially constrained answers, what policy enforcement during traversal costs and when it leaks, how much of a latency gap between a graph store, SQLite, embedded SPARQL stores and two local SPARQL servers comes from formulation, runtime, durability and the server boundary, and whether provenance recorded during execution says exactly what to reprocess after a real input change.

**What it claims, and what it does not.**
- Only processing levels L0 to L2 are observed. Composites, classifications, delivered maps, the restricted zone and all access labels are modeled, and the paper says so in a table and in its limitations.
- Across 12 region-years, repeated tile keys come mostly from adjacent datastrips; real reprocessing appears in two region-years only, and what was built from it is modeled.
- The traceability records confirm the datastrip encoded in catalogue identifiers but never name an L1C input of an L2A product, so that link is reported as inferred. They also show products marked obsolete that the catalogue still serves.
- On the first region-year the spatial results rest on 72 independent centre and map pairs, not 864 rows; pooled results use a nested bootstrap over regions, region-years and pairs, and with four regions the intervals are called indicative.
- When edge labels do not dominate endpoint labels, deleting hidden events changed the incomplete flag in up to 18.7% of queries and changed no result set. The paper calls this an existence signal.
- Embedded SPARQL stores (rdflib, Oxigraph in memory and on disk) are compared over materialized per-principal views, with runtime, durability and query formulation reported separately. Two local servers (Oxigraph and Apache Jena GeoSPARQL Fuseki) get the same N-Quads and the same query text; they return the same answers, also under concurrent reads and writes, but enforce no per-principal isolation in the configuration used, and Fuseki's spatial index does not see updates until it is rebuilt. They ran on one laptop with default settings; this is not a load test, no measurement is cold, and no property-graph or relational server was run.
- The executed workflow (25 steps on twelve windows from two UTM zones in two processing baselines) is observed, not modeled, and it is small. Its run log keeps observed provenance separate from catalogue-derived links, and the synthetic generator never contributes to it.

**Fit.** The call lists FAIR principles, reproducibility, scientific workflows and data management as topics. The artifact reproduces every number from a locked environment, and a claims check fails if a reported property does not hold in the committed results.

**Disclosure.** The work was done independently and without funding. The Kiro AI coding assistant generated and revised the code, the manuscript text and the reference checks under my direction; this is disclosed in the acknowledgment and in `ai_disclosure.md`. The assistant is not an author. The manuscript has not been published and is not under review elsewhere.

Rahul Kurpad, independent researcher
