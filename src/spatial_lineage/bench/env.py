"""Environment metadata for reproducibility. Deliberately excludes host names, user names and paths."""

from __future__ import annotations

import hashlib
import os
import platform
import sqlite3
import subprocess
import sys


def _sysctl(key: str) -> str | None:
    try:
        return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def _cpu_model() -> str:
    m = _sysctl("machdep.cpu.brand_string")
    if m:
        return m
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _mem_bytes() -> int | None:
    m = _sysctl("hw.memsize")
    if m and m.isdigit():
        return int(m)
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


STUDY_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CODE_PATHS = ["src", "tests", "data", "scripts", "pyproject.toml", "uv.lock", "requirements.lock.txt"]


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], capture_output=True, text=True, timeout=30, cwd=STUDY_ROOT)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def code_tree_hash() -> str | None:
    """SHA-256 over the (path, SHA-256 of content) listing of the files under CODE_PATHS.

    It reads the working tree, so it also covers uncommitted changes, and it does not depend on the commit that
    carries the files, so it stays valid when results are added afterwards. Caches and bytecode are skipped.
    """
    entries = []
    for rel in CODE_PATHS:
        base = os.path.join(STUDY_ROOT, rel)
        files = [base] if os.path.isfile(base) else [os.path.join(d, f) for d, _, fs in os.walk(base) for f in fs]
        for path in files:
            r = os.path.relpath(path, STUDY_ROOT)
            if "__pycache__" in r or r.endswith(".pyc") or ".pytest_cache" in r:
                continue
            entries.append((r, hashlib.sha256(open(path, "rb").read()).hexdigest()))
    if not entries:
        return None
    return hashlib.sha256("\n".join(f"{h}  {r}" for r, h in sorted(entries)).encode()).hexdigest()


def code_dirty() -> bool:
    return bool(_git("status", "--porcelain", "--", *CODE_PATHS))


def _file_sha(rel: str) -> str | None:
    try:
        with open(os.path.join(STUDY_ROOT, rel), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def environment() -> dict:
    import matplotlib
    import numpy
    import prov
    import pyoxigraph
    import rdflib

    db = sqlite3.connect(":memory:")
    opts = [r[0] for r in db.execute("PRAGMA compile_options")]
    db.close()
    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "memory_bytes": _mem_bytes(),
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_has_rtree": any("RTREE" in o for o in opts),
        "numpy": numpy.__version__,
        "matplotlib": matplotlib.__version__,
        "git_head_at_run": _git("rev-parse", "HEAD"),
        "code_tree_sha256": code_tree_hash(),
        "code_paths": CODE_PATHS,
        "code_dirty": code_dirty(),
        "uv_lock_sha256": _file_sha("uv.lock"),
        "eo_snapshot_sha256": _file_sha("data/eo_snapshot.json"),
        "rdflib": rdflib.__version__,
        "prov": prov.__version__,
        "pyoxigraph": pyoxigraph.__version__,
        "eo_regions_manifest_sha256": _file_sha("data/eo_regions/MANIFEST.json"),
        "eo_traces_manifest_sha256": _file_sha("data/eo_traces/MANIFEST.json"),
        "raster_inputs_manifest_sha256": _file_sha("data/raster_inputs/MANIFEST.json"),
        **_optional_versions(),
    }


def _optional_versions() -> dict:
    out = {}
    try:
        import rasterio

        out.update(rasterio=rasterio.__version__, gdal=rasterio.__gdal_version__)
    except ImportError:
        pass
    try:
        import psutil

        out["psutil"] = psutil.__version__
    except ImportError:
        pass
    from .. import servers

    out["servers_available"] = {k: (v is None) for k, v in servers.available().items()}
    out["java"] = servers.java_version()
    return out
