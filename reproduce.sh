#!/usr/bin/env bash
# One-command reproduction: install locked dependencies, run tests, run the benchmark,
# regenerate summaries/figures/LaTeX fragments, and rebuild the paper PDF.
#   ./reproduce.sh          full profile (about 70 minutes on a laptop-class machine)
#   ./reproduce.sh quick    smoke profile (about 1-2 minutes), written to results-quick/
#   REQUIRE_CLEAN=1 ./reproduce.sh   refuse to run when tracked code or data are modified
set -euo pipefail
cd "$(dirname "$0")"

PROFILE="${1:-full}"
case "$PROFILE" in
  full)  OUT=results;       PAPER_DIR=paper ;;
  quick) OUT=results-quick; PAPER_DIR=results-quick/paper-fragments ;;
  *) echo "usage: $0 [full|quick]" >&2; exit 2 ;;
esac

uv sync --frozen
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
