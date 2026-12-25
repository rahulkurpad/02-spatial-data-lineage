#!/usr/bin/env bash
# Build paper/paper.pdf and paper/supplement.pdf with the pinned LaTeX engine (tectonic 0.17.0).
# Set TECTONIC=/path/to/tectonic to choose the binary. The version is checked; any other version is refused unless
# ALLOW_OTHER_TECTONIC=1. Writes paper/BUILD.json with engine version, page counts and PDF digests.
set -euo pipefail
cd "$(dirname "$0")/../paper"
PIN="0.17.0"
TEC="${TECTONIC:-$(command -v tectonic || true)}"
if [ -z "$TEC" ] && [ -x "$HOME/.local/tools/tectonic-$PIN/tectonic" ]; then TEC="$HOME/.local/tools/tectonic-$PIN/tectonic"; fi
if [ -z "$TEC" ]; then
  echo "tectonic $PIN is required (https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%40$PIN)" >&2
  exit 1
fi
VER="$("$TEC" --version | awk '{print $2}')"
if [ "$VER" != "$PIN" ] && [ "${ALLOW_OTHER_TECTONIC:-0}" != "1" ]; then
  echo "found tectonic $VER, pinned version is $PIN" >&2
  exit 1
fi

mkdir -p figures
cp ../results/figures/*.pdf figures/
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1798000000}"
"$TEC" paper.tex
"$TEC" supplement.tex
cd ..
uv run python scripts/pdf_info.py paper/paper.pdf paper/supplement.pdf --engine "$VER" --out paper/BUILD.json
echo "built paper/paper.pdf and paper/supplement.pdf"
