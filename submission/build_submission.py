#!/usr/bin/env python3
"""Build the generated parts of the submission package.

Writes paper/provenance.tex, builds the named and anonymous manuscripts and supplements with the pinned Tectonic,
creates deterministic source zips, runs the anonymity, metadata and restricted-term scans and writes SHA256SUMS.
Hand-written files (cover letter, declarations, statements, venue notes) are not touched.

Usage (from the study root):  uv run python submission/build_submission.py
Environment: TECTONIC=/path/to/tectonic (version 0.17.0 is pinned); SOURCE_DATE_EPOCH (default 1798000000).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / "paper"
SUB = ROOT / "submission"
PIN = "0.17.0"
EPOCH = os.environ.get("SOURCE_DATE_EPOCH", "1798000000")
ZIP_TIME = (2026, 12, 24, 0, 0, 0)

# Terms are assembled from parts so that this file does not match its own scan.
EMPLOYER_TERMS = ["ama" + "zon", "a" + "ws", "cit" + "rix", "ber" + "ryessa", "neb" + "ula", "sd" + "ma", "cus" + "tomer",
                  "wor" + "kdocs", "mid" + "way", "cor" + "al", "cod" + "e.amazon", "inter" + "nal use"]
IDENTITY_TERMS = ["rahul", "kurpad", "rahulrpk", "gmail", "0009-0007-1478-9881", "/Users/", "independent researcher"]


def tectonic() -> str:
    exe = os.environ.get("TECTONIC") or shutil.which("tectonic") or str(Path.home() / ".local/tools" / f"tectonic-{PIN}" / "tectonic")
    ver = subprocess.run([exe, "--version"], capture_output=True, text=True, check=True).stdout.split()[1]
    if ver != PIN and os.environ.get("ALLOW_OTHER_TECTONIC") != "1":
        sys.exit(f"tectonic {ver} found, {PIN} is pinned")
    return exe


def run_tectonic(exe: str, directory: Path, *names: str) -> None:
    env = dict(os.environ, SOURCE_DATE_EPOCH=EPOCH)
    for n in names:
        subprocess.run([exe, n], cwd=directory, check=True, env=env, capture_output=True)


def _commit_label(commit: str | None) -> str:
    c = (commit or "unrecorded")[:12]
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", c, "HEAD"], cwd=ROOT,
                              capture_output=True).returncode == 0
    return c if ancestor else f"{c}, later squashed"


def write_provenance() -> dict:
    env = json.loads((ROOT / "results" / "environment.json").read_text())
    runs = env.get("runs") or [{"git_head_at_run": env.get("git_head_at_run"), "code_dirty": env.get("code_dirty"),
                                "experiments": []}]
    commit_label = _commit_label(runs[-1].get("git_head_at_run"))
    tree = "clean" if all(r.get("code_dirty") is False for r in runs) else "not clean"
    last = runs[-1]
    ls, le = last.get("load_avg_start"), last.get("load_avg_end")
    load = f"{ls[1]:.0f} at the start and {le[1]:.0f} at the end" if ls and le else "unrecorded"
    parts = []
    for r in runs:
        what = ", ".join(r.get("experiments", [])) if len(r.get("experiments", [])) <= 3 else \
            f"{len(r['experiments'])} experiments"
        parts.append(f"{_commit_label(r.get('git_head_at_run'))} ({what})")
    (PAPER / "provenance.tex").write_text(
        "% Written by submission/build_submission.py from results/environment.json.\n"
        f"\\newcommand{{\\provCommit}}{{{commit_label}}}\n\\newcommand{{\\provTree}}{{{tree}}}\n"
        f"\\newcommand{{\\provRuns}}{{{'; '.join(parts)}}}\n\\newcommand{{\\provNRuns}}{{{len(runs)}}}\n"
        f"\\newcommand{{\\provLoad}}{{{load}}}\n\\newcommand{{\\provCores}}{{{env.get('cpu_count')}}}\n")
    return env


AUTHOR_BLOCK = re.compile(r"\\ifnum\\anonmode=1\n(.*?)\n\\else\n.*?\n\\fi\n", re.S)


def anonymize(text: str) -> str:
    """Keep only the anonymous branch of the author block."""
    return AUTHOR_BLOCK.sub(lambda m: m.group(1) + "\n", text)


def stage(dst: Path, anon: bool) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    (dst / "figures").mkdir(parents=True)
    shutil.copytree(PAPER / "generated", dst / "generated")
    for f in sorted((ROOT / "results" / "figures").glob("*.pdf")):
        shutil.copy(f, dst / "figures" / f.name)
    shutil.copy(PAPER / "references.bib", dst / "references.bib")
    shutil.copy(PAPER / "provenance.tex", dst / "provenance.tex")
    for name in ("paper.tex", "supplement.tex"):
        text = (PAPER / name).read_text()
        (dst / name).write_text(anonymize(text) if anon else text)
    (dst / "BUILD.md").write_text(
        "Build with Tectonic 0.17.0: `SOURCE_DATE_EPOCH=1798000000 tectonic paper.tex && tectonic supplement.tex`.\n"
        "The IEEEtran class, BibTeX styles and fonts come from the Tectonic bundle.\n")


def zip_dir(src: Path, out: Path) -> None:
    keep = [p for p in sorted(src.rglob("*")) if p.is_file() and (p.suffix in {".tex", ".bib", ".md"} or p.parent.name == "figures")]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in keep:
            info = zipfile.ZipInfo(f.relative_to(src).as_posix(), ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, f.read_bytes())


def has(term: str, text: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None


def pdf_text(path: Path) -> str:
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)


def pdf_facts(path: Path) -> dict:
    r = PdfReader(str(path))
    fonts, unembedded = set(), set()
    for page in r.pages:
        res = page.get("/Resources")
        if not res:
            continue
        fdict = (res.get_object().get("/Font") or {})
        for _k, ref in fdict.get_object().items():
            f = ref.get_object()
            name = str(f.get("/BaseFont"))
            fonts.add(name)
            desc = f.get("/FontDescriptor")
            descendants = f.get("/DescendantFonts")
            if descendants:
                desc = descendants.get_object()[0].get_object().get("/FontDescriptor")
            d = desc.get_object() if desc is not None else {}
            if not any(k in d for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                unembedded.add(name)
    refs_page = next((i + 1 for i, p in enumerate(r.pages) if re.search(r"^\s*references\s*$", (p.extract_text() or "").replace("\r", ""), re.M | re.I)), None)
    meta = {k: str(v) for k, v in (r.metadata or {}).items()}
    return {"pages": len(r.pages), "references_start_page": refs_page, "fonts": len(fonts),
            "unembedded_fonts": sorted(unembedded), "metadata": meta}


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def scan_anonymous(pdfs: list[Path], zips: list[Path]) -> tuple[list[str], bool]:
    lines, ok = [], True
    terms = [t.lower() for t in IDENTITY_TERMS + EMPLOYER_TERMS]
    for p in pdfs:
        text = pdf_text(p).lower()
        meta = json.dumps(pdf_facts(p)["metadata"]).lower()
        hits = sorted({t for t in terms if has(t, text) or has(t, meta)})
        lines.append(f"| `{p.name}` | text and metadata | {', '.join(hits) if hits else 'none'} |")
        ok &= not hits
    for z in zips:
        with zipfile.ZipFile(z) as zf:
            blob = " ".join(zf.namelist()).lower() + " " + " ".join(zf.read(n).decode("utf-8", "ignore").lower()
                                                                       for n in zf.namelist() if not n.endswith(".pdf"))
        hits = sorted({t for t in terms if has(t, blob)})
        lines.append(f"| `{z.name}` | file names and contents | {', '.join(hits) if hits else 'none'} |")
        ok &= not hits
    return lines, ok


def scan_repo() -> tuple[list[str], bool]:
    files = subprocess.run(["git", "ls-files", "-z", "."], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
    terms = [t.lower() for t in EMPLOYER_TERMS]
    own = {"submission/build_submission.py", "submission/anonymity_scan.md"}
    hits: dict[str, set[str]] = {}
    n = 0
    for f in filter(None, files):
        p = ROOT / f
        if (f in own or f.startswith("submission/readiness_logs/") or not p.is_file()
                or p.suffix in {".pdf", ".png", ".zip", ".db"}):
            continue
        try:
            if p.suffix == ".gz":
                text = gzip.decompress(p.read_bytes()).decode("utf-8", "ignore").lower()
            else:
                text = p.read_text(errors="ignore").lower()
        except OSError:
            continue
        n += 1
        for t in terms:
            if has(t, text):
                hits.setdefault(f, set()).add(t)
    lines = [f"Scanned {n} tracked text files for {len(terms)} restricted employer, customer and internal terms."]
    lines += [f"- `{f}`: {', '.join(sorted(h))}" for f, h in sorted(hits.items())]
    return lines, not hits


def main() -> int:
    exe = tectonic()
    env = write_provenance()
    (SUB).mkdir(exist_ok=True)
    work = Path(os.environ.get("KIROCREW_SCRATCH") or tempfile.gettempdir()) / "submission-build"
    named, anon = work / "named", work / "anonymous"
    stage(named, False)
    stage(anon, True)
    run_tectonic(exe, named, "paper.tex", "supplement.tex")
    run_tectonic(exe, anon, "paper.tex", "supplement.tex")
    out = {"manuscript_named.pdf": named / "paper.pdf", "supplement_named.pdf": named / "supplement.pdf",
           "manuscript_anonymous.pdf": anon / "paper.pdf", "supplement_anonymous.pdf": anon / "supplement.pdf"}
    for name, src in out.items():
        shutil.copy(src, SUB / name)
    zip_dir(named, SUB / "source_named.zip")
    zip_dir(anon, SUB / "source_anonymous.zip")

    facts = {n: pdf_facts(SUB / n) for n in out}
    anon_lines, anon_ok = scan_anonymous([SUB / "manuscript_anonymous.pdf", SUB / "supplement_anonymous.pdf"],
                                         [SUB / "source_anonymous.zip"])
    repo_lines, repo_ok = scan_repo()
    report = ["# Anonymity, metadata and restricted-term scan", "",
              f"Generated by `submission/build_submission.py` (Tectonic {PIN}, SOURCE_DATE_EPOCH {EPOCH}).", "",
              "## Anonymous files against author-identity and restricted terms", "",
              "| File | Checked | Matches |", "|---|---|---|", *anon_lines, "",
              f"Result: {'PASS' if anon_ok else 'FAIL'}. Identity terms checked: author name parts, e-mail provider, ORCID, home paths and the phrase used in the author affiliation. Restricted terms are listed in the script.", "",
              "## PDF facts", "", "| PDF | Pages | References start | Fonts | Unembedded fonts | Metadata keys |", "|---|---|---|---|---|---|"]
    for n, f in facts.items():
        report.append(f"| `{n}` | {f['pages']} | {f['references_start_page']} | {f['fonts']} | {', '.join(f['unembedded_fonts']) or 'none'} | {', '.join(f['metadata']) or 'none'} |")
    report += ["", "## Repository restricted-term scan (tracked text files)", "", *repo_lines, "",
               f"Result: {'PASS' if repo_ok else 'FAIL'}.", "",
               f"Code tree hash of the results: `{env.get('code_tree_sha256')}`; run commit `{env.get('git_head_at_run')}`; code_dirty={env.get('code_dirty')}."]
    (SUB / "anonymity_scan.md").write_text("\n".join(report) + "\n")

    sums = []
    for p in sorted(SUB.iterdir()):
        if p.is_file() and p.name not in {"SHA256SUMS", "build_submission.py"}:
            sums.append(f"{sha256(p)}  {p.name}")
    (SUB / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    print("\n".join(report))
    return 0 if anon_ok and repo_ok else 1


if __name__ == "__main__":
    sys.exit(main())
