# Submission package

| File | Content |
| --- | --- |
| `manuscript_named.pdf`, `manuscript_anonymous.pdf` | Main paper with and without the author block |
| `supplement_named.pdf`, `supplement_anonymous.pdf` | Supplement with and without the author block |
| `source_named.zip`, `source_anonymous.zip` | LaTeX sources that build the PDFs with Tectonic 0.17.0 |
| `cover_letter.md`, `declarations.md`, `ai_disclosure.md`, `data_code_statement.md` | Text for the submission forms |
| `venue.md` | Primary and fallback venue with sources and what is not verified |
| `checklist.md` | What was verified, and what only the author can do |
| `anonymity_scan.md` | Anonymity, metadata, font and restricted-term scans |
| `READINESS_CHECKLIST.md` | The owner's 20-row Final Submission Readiness Checklist with evidence, written by `readiness_check.py` |
| `results_diff.md` | Macro and raw-file differences against the previous committed results, written by `results_diff.py` |
| `readiness_logs/` | Logs the checklist cites (reproduction, tests, claims, provenance, Tectonic, rendered-page review) |
| `SHA256SUMS` | Checksums of the generated files |
| `build_submission.py` | Rebuilds the PDFs, zips, scan report and checksums (`uv run python submission/build_submission.py`) |

The PDFs are built with `SOURCE_DATE_EPOCH=1798000000`. Rebuilding with the same engine gives the same files.
