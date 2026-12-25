# Study 02: Version-aware spatial data lineage with policy-filtered traversal

A reproducible research artifact: a PROV-aligned lineage model for versioned spatial data products, an
in-process typed graph store, a relational SQLite baseline, embedded SPARQL stores (rdflib, Oxigraph) for comparison, a synthetic workflow generator with fault
injection, a benchmark harness, tests, and the manuscript.

Synthetic workloads are generated from integer seeds. The Earth-observation workloads are built from public STAC catalogue metadata (Copernicus Data Space and USGS Landsat) with real, public footprint coordinates: the original snapshot for Bavaria 2024 (`data/eo_snapshot.json`, retrieved 2026-12-23, SHA-256 `f20f55226a7c3bd4fa2bcd71555bb0751a9f46e0c666ffe8bfbea2bac82d73d5`), 11 further region-years for Bavaria, the Central Valley of California, central Kenya and Victoria (Australia) in 2019, 2022 and 2024 (`data/eo_regions/`), and sampled public records of the Copernicus traceability service (`data/eo_traces/`), both retrieved 2026-12-24 with digests in their manifests. No confidential, proprietary or personal data are used.

## One command

```bash
./reproduce.sh          # full run: tests, experiments, both PDFs (about 70 minutes)
./reproduce.sh quick    # smoke run written to results-quick/ (1-2 minutes; not for the paper)
REQUIRE_CLEAN=1 ./reproduce.sh   # refuse to run if tracked code or data are modified
```

Requirements: [uv](https://docs.astral.sh/uv/), Python 3.11-3.13 (lock resolved for 3.13; the tests and the benchmark were run on 3.13 only), SQLite 3.35 or newer built with R*Tree (checked at start), and for the PDFs [tectonic 0.17.0](https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.17.0), which `scripts/build_paper.sh` pins (other versions are refused unless `ALLOW_OTHER_TECTONIC=1`). The build writes `paper/BUILD.json` with page counts and PDF digests. Dependencies are locked in `uv.lock` and `requirements.lock.txt` (with hashes).

The Earth-observation workload reads the committed snapshot `data/eo_snapshot.json` (public STAC metadata, no imagery; terms in `data/README.md`). No network is needed to reproduce. `python3 scripts/fetch_eo_snapshot.py` refreshes the snapshot, which changes the results.

Provenance of results: `results/environment.json` records `code_tree_sha256`, a hash over the files under `src`, `tests`, `data`, `scripts`, `pyproject.toml`, `uv.lock` and `requirements.lock.txt`, read from the working tree; `git_head_at_run`, the commit the run started from; and `code_dirty`. The reported full run was started with `--require-clean-code` from a clean committed tree, so `code_dirty` is false. The hash covers code and data and not the paper, so it stays valid when results and the manuscript are added in later commits. `uv run lineage-bench verify` recomputes it and compares. `python scripts/check_claims.py` additionally checks the manifest digests, the agreement and A1 properties the paper states, and that the paper fragments are regenerated from the committed results.

License: Apache-2.0 as for the repository (`LICENSE`); the snapshot keeps the upstream terms in `data/README.md`.

## Layout

| Path | Content |
|---|---|
| `src/spatial_lineage/model.py` | node and edge vocabulary, principals, event to record conversion |
| `src/spatial_lineage/generator.py` | synthetic workflow generator and fault injection |
| `src/spatial_lineage/graph_store.py` | in-process graph store |
| `src/spatial_lineage/sql_store.py` | SQLite baseline (recursive CTEs, R*Tree, fair path and one-pass upstream variants) |
| `src/spatial_lineage/geo.py` | CRS transforms (UTM, Web Mercator), polygon predicates |
| `src/spatial_lineage/eo.py` | Earth-observation workload built from a STAC snapshot of any region-year |
| `src/spatial_lineage/rdf_store.py` | per-principal views in rdflib or Oxigraph (memory or disk), queried with SPARQL property paths |
| `src/spatial_lineage/prov_export.py` | PROV-JSON / PROV-O / GeoSPARQL export, PROV-CONSTRAINTS subset checker, mapping table |
| `data/` | public STAC metadata (original snapshot, `eo_regions/`), traceability records (`eo_traces/`), manifests and terms |
| `src/spatial_lineage/oracle.py` | independent reference for policy-filtered queries and the naive leaky strategies |
| `src/spatial_lineage/bench/` | experiments, statistics, environment capture, report, LaTeX fragments |
| `tests/` | generator, store agreement, ingestion convergence, policy non-interference tests |
| `results/raw/` | per-observation CSV from the experiments |
| `results/summary/` | aggregates with bootstrap CIs derived only from `raw/` |
| `results/figures/` | figures generated from the summaries |
| `results/environment.json`, `results/manifest.json` | software versions, CPU model, run parameters, SHA-256 of every raw file |
| `paper/` | IEEEtran manuscript (`paper.tex`), supplement (`supplement.tex`), `references.bib`, citation verification log, built `paper.pdf` |
| `scripts/check_claims.py` | checks that the committed results support the paper's claims |
| `submission/` | submission package: named and anonymous PDFs and sources, cover letter, declarations, venue notes, scans, hashes (`build_submission.py` rebuilds the generated parts) |
| `docs/` | generator documentation, data card, limitations |

## Step by step

```bash
uv sync --frozen
uv run pytest                                           # tests
uv run lineage-bench run --profile full --out results   # experiments (raw CSV)
uv run lineage-bench report --out results               # summaries, figures, paper fragments
./scripts/build_paper.sh                                # paper/paper.pdf
```

`lineage-bench run --only scale policy` runs a subset of experiments (`generator scale depth fanin versions overlap
hops fairness spatial policy declass a1 eo faults ingest callcost eo_reprocessing eo_regions stores`).

`scripts/fetch_eo_regions.py` and `scripts/fetch_trace_evidence.py` refetch the region-years and the traceability records (read-only HTTPS requests to public services; this changes the results).

## What is measured

The identifier audit of the catalogue links and the reprocessing case study (`eo_reprocessing`), the per-call cost of the SQLite path (`callcost`), and
upstream provenance, downstream impact, dependency path, version comparison, spatially constrained lineage
(latency at median and tail, and bootstrap CIs over seeds); hop-limited queries; bulk and incremental ingestion
throughput; storage per event; completeness under lost, truncated, duplicated and delayed events; and policy
correctness and leakage for node and edge labels. Every query is answered by both stores and compared; policy
answers are also compared with the oracle.

## Security and data hygiene

- No services are started and nothing listens on a network port. SQLite databases and the on-disk Oxigraph store are local, temporary and removed after each run.
- No credentials, tokens, personal or confidential data or non-public names are used. The only real coordinates are the public footprints in the catalogue snapshot.
  `docs/DATA_CARD.md` and `docs/LIMITATIONS.md` describe scope and limits.
- Environment metadata deliberately excludes host names, user names and paths.

## Status

Unreviewed manuscript and software artifact, with a submission package in `submission/`. Not submitted, reviewed or accepted anywhere.
