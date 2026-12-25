# Cover letter

To the program chairs of the IEEE International Conference on eScience (primary venue; if the paper is sent to IEEE Access instead, address the editor and keep the body):

I submit "Version-Aware, CRS-Aware and Policy-Filtered Lineage for Earth-Observation Products: A Study on Public Catalogue Metadata" for consideration as a full paper.

**What the paper does.** It describes a version-aware lineage model for Earth-observation products with a PROV export, a CRS-aware spatial predicate and policy-filtered traversal, and evaluates it on public Sentinel-2 and Landsat catalogue metadata from four regions (Bavaria, the Central Valley of California, central Kenya, Victoria in Australia) and three years (2019, 2022, 2024), on public Copernicus traceability records, and on a synthetic generator. Four questions structure the evaluation: whether public metadata and traceability records identify real reprocessing, how much CRS handling changes spatially constrained answers, what policy enforcement during traversal costs and when it leaks, and how much of a latency gap between a graph store, SQLite and embedded SPARQL stores comes from formulation, runtime and durability.

**What it claims, and what it does not.**
- Only processing levels L0 to L2 are observed. Composites, classifications, delivered maps, the restricted zone and all access labels are modeled, and the paper says so in a table and in its limitations.
- Across 12 region-years, repeated tile keys come mostly from adjacent datastrips; real reprocessing appears in two region-years only, and what was built from it is modeled.
- The traceability records confirm the datastrip encoded in catalogue identifiers but never name an L1C input of an L2A product, so that link is reported as inferred. They also show products marked obsolete that the catalogue still serves.
- On the first region-year the spatial results rest on 72 independent centre and map pairs, not 864 rows; pooled results use a nested bootstrap over regions, region-years and pairs, and with four regions the intervals are called indicative.
- When edge labels do not dominate endpoint labels, deleting hidden events changed the incomplete flag in up to 18.7% of queries and changed no result set. The paper calls this an existence signal.
- Embedded SPARQL stores (rdflib, Oxigraph in memory and on disk) are compared over materialized per-principal views, with runtime, durability and query formulation reported separately. The paper does not compare graph and relational models in general, and no graph or GeoSPARQL database server was run.

**Fit.** The call lists FAIR principles, reproducibility, scientific workflows and data management as topics. The artifact reproduces every number from a locked environment, and a claims check fails if a reported property does not hold in the committed results.

**Disclosure.** The work was done independently and without funding. The Kiro AI coding assistant generated and revised the code, the manuscript text and the reference checks under my direction; this is disclosed in the acknowledgment and in `ai_disclosure.md`. The assistant is not an author. The manuscript has not been published and is not under review elsewhere.

Rahul Kurpad, independent researcher
