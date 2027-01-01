#!/usr/bin/env bash
# One-command reproduction: install locked dependencies, run tests, run the benchmark,
# regenerate summaries/figures/LaTeX fragments, and rebuild the paper PDF.
#   ./reproduce.sh          full profile (about 150 minutes on a laptop-class machine)
#   ./reproduce.sh quick    smoke profile (about 10 minutes), written to results-quick/
#   REQUIRE_CLEAN=1 ./reproduce.sh   refuse to run when tracked code or data are modified
#   SKIP_SERVERS=1 ./reproduce.sh    do not download the two pinned SPARQL servers (the servers experiment then
#                                    records them as unavailable and the claims check fails)
set -euo pipefail
cd "$(dirname "$0")"

PROFILE="${1:-full}"
case "$PROFILE" in
  full)  OUT=results;       PAPER_DIR=paper ;;
  quick) OUT=results-quick; PAPER_DIR=results-quick/paper-fragments ;;
  *) echo "usage: $0 [full|quick]" >&2; exit 2 ;;
esac

uv sync --frozen
if [ "${SKIP_SERVERS:-0}" != "1" ]; then ./scripts/fetch_servers.sh; fi
uv run ruff check src tests scripts
uv run pytest
EXTRA=""
if [ "${REQUIRE_CLEAN:-0}" = "1" ]; then EXTRA="--require-clean-code"; fi
uv run lineage-bench all --profile "$PROFILE" --out "$OUT" --paper-dir "$PAPER_DIR" $EXTRA

if [ "$PROFILE" = "full" ]; then
  uv run python scripts/check_claims.py
  ./scripts/build_paper.sh
  uv run python submission/build_submission.py
fi
echo "done: results in $OUT/"
