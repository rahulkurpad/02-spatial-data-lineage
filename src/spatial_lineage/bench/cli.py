"""Command line entry point: run experiments, then build summaries, figures and LaTeX macros."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from .env import code_dirty, code_tree_hash, environment
from .experiments import EXPERIMENTS, PROFILES, log


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lineage-bench")
    ap.add_argument("command", choices=["run", "report", "all", "verify"])
    ap.add_argument("--profile", choices=sorted(PROFILES), default="full")
    ap.add_argument("--out", default="results", help="results directory")
    ap.add_argument("--only", nargs="*", choices=sorted(EXPERIMENTS), help="run a subset of experiments")
    ap.add_argument("--paper-dir", default="paper", help="where generated LaTeX fragments are written")
    ap.add_argument("--require-clean-code", action="store_true",
                    help="refuse to run when tracked code or data differ from the index/HEAD")
    args = ap.parse_args(argv)
    out = Path(args.out)
    raw = out / "raw"

    if args.command == "verify":
        rec = json.loads((out / "environment.json").read_text())
        ok = rec.get("code_tree_sha256") == code_tree_hash()
        print(f"recorded {rec.get('code_tree_sha256')}\ncurrent  {code_tree_hash()}\n{'MATCH' if ok else 'MISMATCH'}")
        return 0 if ok else 1
    if args.require_clean_code and args.command in ("run", "all") and code_dirty():
        print("tracked code or data are modified; commit them first", file=sys.stderr)
        return 2

    if args.command in ("run", "all"):
        P = PROFILES[args.profile]
        raw.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        timings = {}
        for name, fn in EXPERIMENTS.items():
            if args.only and name not in args.only:
                continue
            t = time.time()
            log(f"== experiment {name}")
            fn(P, raw)
            timings[name] = round(time.time() - t, 1)
        (out / "environment.json").write_text(json.dumps(environment(), indent=2) + "\n")
        manifest = {
            "profile": args.profile,
            "parameters": {k: v for k, v in P.items()},
            "experiment_seconds": timings,
            "total_seconds": round(time.time() - t0, 1),
            "raw_files": {p.name: sha256(p) for p in sorted(raw.glob("*.csv"))},
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        log(f"run complete in {manifest['total_seconds']}s")

    if args.command in ("report", "all"):
        from .report import build_report

        build_report(out, Path(args.paper_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
