# Submission checklist

Status is as of the commit that adds this file. "Done" means a script or a read of the source checked it. "Owner" means only the author can do or confirm it.

## Package contents

| File | Purpose | Status |
|---|---|---|
| `manuscript_named.pdf` | Single-blind layout with author block (IEEEtran, conference) | Done, built by `build_submission.py`; identical to `../paper/paper.pdf` |
| `manuscript_anonymous.pdf` | Same paper without author block | Done, passes the scan in `anonymity_scan.md` |
| `supplement_named.pdf`, `supplement_anonymous.pdf` | Tables and figures moved out of the main text | Done |
| `source_named.zip`, `source_anonymous.zip` | Buildable LaTeX sources (`paper.tex`, `supplement.tex`, `references.bib`, generated tables, figures, `provenance.tex`) with a fixed timestamp | Done |
| `cover_letter.md` | Cover letter | Done; Owner: review wording |
| `declarations.md` | Originality, authorship, funding, competing interests, data, ethics | Drafted; Owner must confirm marked items |
| `ai_disclosure.md` | Long-form AI disclosure | Done; Owner must confirm three statements |
| `data_code_statement.md` | Data and code availability | Done |
| `venue.md` | Primary and fallback venue with sources | Done |
| `anonymity_scan.md` | Anonymity, PDF metadata, font and restricted-term scans | Done, PASS |
| `SHA256SUMS` | Hashes of every file above except itself and `build_submission.py` | Done |

## Checks run (all in the worktree at the commit that adds this file)

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check src tests scripts submission` | All checks passed |
| Tests | `uv run pytest -q` | 96 tests, all passed |
| Full reproduction run | `uv run lineage-bench run --profile full --require-clean-code`, then `report` | Completed in 106 minutes from clean run commit `cee5373f4b36` (later squashed into the commit that adds this file); `code_dirty` is false |
| Provenance | `uv run lineage-bench verify` | MATCH, code tree hash `3f0305c08ba365834dc15a2312559c14f9771bc0086ce6d8cc70c21e317d34ae` |
| Claim checks | `uv run python scripts/check_claims.py` | 34 checks, 0 failed (provenance, raw-file and data-manifest digests, store agreement, A1 flag-only effect, reprocessing cases, four regions and three years, reference over-reports adjudicated by shapely, no L2A trace naming an L1C input, seven-engine store agreement, regenerated paper fragments) |
| PDF build | `scripts/build_paper.sh`, `submission/build_submission.py` | Tectonic 0.17.0; main paper 9 pages including references (references start on page 8); supplement 6 pages; all fonts embedded |
| Anonymity and restricted terms | `submission/build_submission.py` | PASS: no author name, e-mail, ORCID, path or employer term in the anonymous PDFs and zip; no restricted term in 158 tracked text files, gzip data files scanned decompressed |
| Rendered output | Pages of the named manuscript and supplement rendered to images and read | Tables fit their columns after the final build; figure panels do not overlap |
| Citations | `paper/CITATION_VERIFICATION.md` | 4 references added this revision (SPARQL 1.1, rdflib, Oxigraph, Copernicus traceability service), each read from its source page; the metadata clause of Regulation 1159/2013 re-read |

## Requirements read from public pages (2026-12-24)

- [x] IEEE double-column conference format, US Letter, 10 pt (eScience 2026 call).
- [x] Length: the 2026 call allows 8 pages excluding references; the main text ends on page 8, where the references start.
- [x] AI use disclosed in the acknowledgment, with system and sections (eScience 2026 call).
- [ ] **Owner:** The 2027 eScience call was not found. Confirm deadline, page limit, template, review model and AI policy when published.
- [ ] **Owner:** If submitting to IEEE Access instead, reformat to the IEEE Access template (Word or LaTeX plus a matching PDF) and confirm the charge on the submission date.
- [ ] **Owner:** Confirm the three statements in `ai_disclosure.md`, and the funding, competing-interest and employer statements in `declarations.md`.
- [ ] **Owner:** Review the manuscript text and rewrite it in your own words where the venue expects that; it was drafted by an AI assistant.
- [ ] **Owner:** If a venue is double-blind, share the anonymous source tree without git history (the history carries the author's name and e-mail).
- [ ] **Owner:** Submit to one venue at a time (IEEE multiple-submission policy). On acceptance, complete the IEEE copyright or licence form.

## Known weaknesses a reviewer may raise

- Levels above L2 and all labels are modeled; no observed processing log was analysed.
- Real reprocessing appears in 2 of 12 region-years (22 products, 2 datatakes); in Bavaria 2024 all affected products exceed the modeled cloud limit, so downstream impact is a sensitivity analysis of a modeled rule.
- The traceability records confirm datastrips and obsolescence but state no processing derivation, and they are sampled; almost no 2022 product has a record.
- One machine; four author-chosen areas; nested intervals over four regions are indicative; BCa intervals over 5 or 10 seeds under-cover.
- Graph, SQLite and SPARQL stores differ in runtime and durability, SPARQL runs over materialized views, durable stores were read warm; no database server or GeoSPARQL store was run.
- The reference implementation shares predicates and label semantics with the stores.
- The supplement is still in the journal layout and has small, resized tables.
