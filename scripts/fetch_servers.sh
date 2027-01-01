#!/usr/bin/env bash
# Download the two pinned SPARQL servers used by the `servers` experiment into ~/.local/tools and verify their
# SHA-256 digests. Nothing is installed system-wide and nothing is started here.
#   Oxigraph 0.5.14 server binary (same version as the pyoxigraph wheel in uv.lock)
#   Apache Jena GeoSPARQL Fuseki 5.6.0 (needs Java 17 or newer)
# Other platforms: set OXIGRAPH_BIN to an oxigraph 0.5.14 binary for your platform; the experiment records its digest.
set -euo pipefail
TOOLS="${TOOLS_DIR:-$HOME/.local/tools}"
OX_DIR="$TOOLS/oxigraph-0.5.14"
JENA_DIR="$TOOLS/jena-5.6.0"
OX_URL="https://github.com/oxigraph/oxigraph/releases/download/v0.5.14/oxigraph_v0.5.14_aarch64_apple"
OX_SHA="d4cca380ea1ad39dbd57ab9de5b6a394efc17440b522f7c4030ec12ec907bde6"
JAR="jena-fuseki-geosparql-5.6.0.jar"
JAR_URL="https://repo1.maven.org/maven2/org/apache/jena/jena-fuseki-geosparql/5.6.0/$JAR"
JAR_SHA="6919630be7a2c60c1a60b237e4bcbfb499c6642da461d4de7d7a0739cd1fe83d"

check() { [ "$(shasum -a 256 "$1" | awk '{print $1}')" = "$2" ]; }

mkdir -p "$OX_DIR" "$JENA_DIR"
if [ "$(uname -sm)" = "Darwin arm64" ]; then
  [ -f "$OX_DIR/oxigraph" ] && check "$OX_DIR/oxigraph" "$OX_SHA" || curl -fsSL -o "$OX_DIR/oxigraph" "$OX_URL"
  check "$OX_DIR/oxigraph" "$OX_SHA" || { echo "oxigraph digest mismatch" >&2; exit 1; }
  chmod +x "$OX_DIR/oxigraph"
else
  echo "no pinned oxigraph binary for $(uname -sm); set OXIGRAPH_BIN" >&2
fi
[ -f "$JENA_DIR/$JAR" ] && check "$JENA_DIR/$JAR" "$JAR_SHA" || curl -fsSL -o "$JENA_DIR/$JAR" "$JAR_URL"
check "$JENA_DIR/$JAR" "$JAR_SHA" || { echo "jena digest mismatch" >&2; exit 1; }
echo "servers ready in $TOOLS"
