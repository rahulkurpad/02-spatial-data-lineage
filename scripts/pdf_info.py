#!/usr/bin/env python3
"""Record page counts and SHA-256 digests of built PDFs."""

import argparse
import hashlib
import json
from pathlib import Path

from pypdf import PdfReader

ap = argparse.ArgumentParser()
ap.add_argument("pdfs", nargs="+")
ap.add_argument("--engine", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
info = {"engine": f"tectonic {a.engine}", "pdfs": {}}
for p in a.pdfs:
    path = Path(p)
    info["pdfs"][path.name] = {"pages": len(PdfReader(str(path)).pages),
                               "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
Path(a.out).write_text(json.dumps(info, indent=2) + "\n")
print(json.dumps(info, indent=2))
