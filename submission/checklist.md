# Submission checklist

The authoritative status is `READINESS_CHECKLIST.md`, written by `readiness_check.py` from logs, result files, the built PDFs and live reads of GitHub, ORCID and the venue site. This file lists the package contents, the commands behind each check, and what only the author can do.

## Package contents

| File | Purpose |
|---|---|
| `manuscript_named.pdf`, `manuscript_anonymous.pdf` | Main paper with and without the author block (IEEEtran, conference) |
| `supplement_named.pdf`, `supplement_anonymous.pdf` | Supplement with and without the author block |
| `source_named.zip`, `source_anonymous.zip` | Buildable LaTeX sources with a fixed timestamp |
| `cover_letter.md`, `declarations.md`, `ai_disclosure.md`, `data_code_statement.md`, `venue.md` | Text for the submission forms and the venue choice |
| `anonymity_scan.md` | Anonymity, PDF metadata, font and restricted-term scans |
| `results_diff.md` | Macro and raw-file differences against the previous committed results |
| `READINESS_CHECKLIST.md` | The owner's 20-row readiness checklist with evidence |
| `readiness_logs/` | Logs the checklist cites: `reproduce_quick.log` (lint, tests, quick reproduction), `check_claims.log`, Tectonic logs, `render_review.md` |
| `SHA256SUMS` | Hashes of the generated files |

## Commands

| Check | Command |
|---|---|
| Lint, tests, quick reproduction | `./reproduce.sh quick` |
| Full experiments | `uv run lineage-bench run --profile full --require-clean-code` (this release: two runs, recorded in `results/manifest.json` under `runs`), then `uv run lineage-bench report` |
| Provenance | `uv run lineage-bench verify` |
| Claims | `uv run python scripts/check_claims.py` |
| PDFs and package | `./scripts/build_paper.sh`, `uv run python submission/build_submission.py` |
| Result differences | `uv run python submission/results_diff.py <previous commit>` |
| Readiness | `uv run python submission/readiness_check.py ...` (arguments in its docstring) |

## Only the author can do

- [ ] Review the manuscript, results and claims check output, and record approval (checklist row 20).
- [ ] Confirm the three statements in `ai_disclosure.md` and the employer, competing-interest and funding statements in `declarations.md` (rows 14 and 15).
- [ ] Push the commit and publish a versioned GitHub release; cite its tag or archive DOI in the paper (rows 16 and 17).
- [ ] Read the IEEE eScience 2027 call when published and confirm page limit, template, review model, AI policy, portal, deadline and registration fee (row 19).
- [ ] If a venue is double-blind, share the anonymous source tree without git history.
- [ ] Submit to one venue at a time; on acceptance, complete the IEEE copyright or licence form.
