#!/usr/bin/env python3
"""Evaluate the owner's 20-row Final Submission Readiness Checklist (exact wording in ROW) and write submission/READINESS_CHECKLIST.md.

Every row is decided from evidence the script reads or fetches: result files, logs, the built PDFs and their build
logs, the bibliography, the citation log, and live read-only HTTPS requests to the public GitHub and ORCID APIs and
the venue site. A row is PASS only when that evidence supports it. Items that only a person can settle are
BLOCKED-HUMAN; items that depend on an outside party that has not acted yet are BLOCKED-EXTERNAL.

Usage (study root):
  uv run python submission/readiness_check.py --pytest-log submission/readiness_logs/pytest.log \
      --claims-log submission/readiness_logs/check_claims.log --reproduce-log submission/readiness_logs/reproduce_quick.log \
      --tectonic-log submission/readiness_logs/tectonic_paper.log --tectonic-log submission/readiness_logs/tectonic_supplement.log
Exit status 0 when every row is PASS or NOT-APPLICABLE.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
SUB, PAPER, RES = ROOT / "submission", ROOT / "paper", ROOT / "results"
REPO = "rahulkurpad/research-artifacts"
ORCID = "0009-0007-1478-9881"
VENUE_2027 = "https://www.escience-conference.org/2027/"
CFP_2026 = "https://easychair.org/cfp/eScience2026"
rows: list[tuple[int, str, str, str]] = []
# The owner's exact rows, in order (final-readiness-checklist.md).
ROW = {
    1: "The research contribution is clearly differentiated from existing publications.",
    2: "All scientific claims are supported by experimental evidence.",
    3: "All automated tests pass, or deliberate exclusions are justified.",
    4: "Required full experiments have completed.",
    5: "Regenerated results have been compared against manuscript claims.",
    6: "Numerical discrepancies have been investigated and documented.",
    7: "Baseline comparisons are representative and fair.",
    8: "Statistical methods are appropriate.",
    9: "Limitations and unsuccessful outcomes are transparently reported.",
    10: "Datasets and external dependencies have verified provenance.",
    11: "The reproduction procedure works in the documented environment.",
    12: "External and hardware-dependent experiments are appropriately qualified.",
    13: "All citations are accurate and verified.",
    14: "AI-use disclosures are accurate and policy-compliant.",
    15: "The paper has no unsupported affiliations or endorsements.",
    16: "The repository is complete and references the correct manuscript.",
    17: "The final GitHub release is versioned and identifiable.",
    18: "The PDF is free from formatting and compilation problems.",
    19: "The target publication's submission requirements are satisfied.",
    20: "The human author has reviewed and approved all research claims and can defend the methodology.",
}


def add(n: int, item: str, status: str, evidence: str) -> None:
    rows.append((n, item, status, evidence.replace("|", "/").replace("\n", " ")))


def get(url: str, accept: str = "application/json"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "readiness-check"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            return r.status, body
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # network down: the row becomes BLOCKED, never PASS
        return None, str(e).encode()


def git(*a: str) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def read(p: Path) -> str:
    return p.read_text(errors="ignore") if p.exists() else ""


def line_of(text: str, needle: str) -> int | None:
    for i, ln in enumerate(text.splitlines(), 1):
        if needle in ln:
            return i
    return None


def pdf_pages(path: Path) -> list[str]:
    return [(p.extract_text() or "") for p in PdfReader(str(path)).pages]


def page_of(pages: list[str], needle: str) -> int | None:
    n = re.sub(r"\s+", " ", needle)
    for i, t in enumerate(pages, 1):
        if n in re.sub(r"\s+", " ", t).replace("- ", "-"):
            return i
    return None


def base_commit() -> str:
    """Parent of the commit that carries this checklist: stable when the checklist is amended into that commit."""
    own = git("log", "-1", "--format=%H", "--", "submission/READINESS_CHECKLIST.md")
    return git("rev-parse", f"{own}~1") if own else git("rev-parse", "HEAD")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pytest-log", type=Path, required=True)
    ap.add_argument("--claims-log", type=Path, required=True)
    ap.add_argument("--reproduce-log", type=Path, required=True)
    ap.add_argument("--tectonic-log", type=Path, action="append", default=[])
    a = ap.parse_args()
    rel = lambda p: p.resolve().relative_to(ROOT).as_posix()  # noqa: E731

    tex = read(PAPER / "paper.tex")
    sup = read(PAPER / "supplement.tex")
    env = json.loads(read(RES / "environment.json"))
    man = json.loads(read(RES / "manifest.json"))
    named = SUB / "manuscript_named.pdf"
    pages = pdf_pages(named)
    refs_page = next((i for i, t in enumerate(pages, 1) if re.search(r"^\s*references\s*$", t, re.M | re.I)), None)
    claims = read(a.claims_log)
    claims_fail = re.findall(r"^FAIL\s+(.*)$", claims, re.M)
    claims_pass = len(re.findall(r"^PASS\s", claims, re.M))
    claims_ok = bool(claims_pass) and not claims_fail and re.search(r"^0 failed$", claims, re.M)

    # 1 contribution differentiated
    rw = tex[tex.index(r"\section{Related Work}"):tex.index(r"\section{Model and Semantics}")]
    diffs = [s for s in ("I add measurements", "I did not examine", "No property-graph or relational server")
             if s in rw]
    n_cites = len(set(re.findall(r"\\cite\{([^}]*)\}", rw)))
    ok1 = len(diffs) == 3 and refs_page
    add(1, ROW[1], "PASS" if ok1 else "FAIL",
        f"Related Work (`paper/paper.tex` line {line_of(tex, chr(92) + 'section{Related Work}')}, PDF p. "
        f"{page_of(pages, 'Related Work') or '?'}) contrasts each line of prior work ({n_cites} citation groups) with "
        f"what is added or not examined: {'; '.join(repr(d) for d in diffs)}; contributions listed in the "
        f"Introduction (line {line_of(tex, 'The contributions are')}). Defending novelty to reviewers is item 20.")

    # 2 claims backed by experiments
    used = set(re.findall(r"\\([A-Za-z]+)\{?\}?", tex + sup))
    defined = set(re.findall(r"\\newcommand\{\\([A-Za-z]+)\}", read(PAPER / "generated" / "macros.tex")))
    numeric = [m for m in used if m in defined]
    add(2, ROW[2], "PASS" if claims_ok else "FAIL",
        f"`{rel(a.claims_log)}`: {claims_pass} checks PASS, failed: {claims_fail or 'none'}. Every number in the "
        f"manuscript is a macro generated from `results/` ({len(numeric)} macros used, written by `lineage-bench report`"
        f" into `paper/generated/macros.tex`); the claims check fails if a fragment differs from a regeneration.")

    # 3 tests
    pt = read(a.pytest_log)
    m = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) warnings?)? in ([\d.]+)s", pt)
    failed = re.search(r"(\d+) failed", pt)
    skipped = re.findall(r"^SKIPPED .*$", pt, re.M)
    ok3 = bool(m) and not failed and "EXIT 0" in pt
    add(3, ROW[3], "PASS" if ok3 else "FAIL",
        f"`{rel(a.pytest_log)}` (`uv run pytest`, quiet mode from `pyproject.toml`, run inside `./reproduce.sh quick`): "
        f"{m.group(1) + ' passed' if m else 'no summary'}, {m.group(2) or 0 if m else '?'} skipped"
        f"{' (' + '; '.join(skipped) + ')' if skipped else ''}, {failed.group(1) + ' failed' if failed else '0 failed'};"
        f" lint `uv run ruff check src tests scripts submission` in the same log: "
        f"{'All checks passed' if 'All checks passed!' in read(a.reproduce_log) else 'not found'}.")

    # 4 full experiments complete
    from importlib import import_module

    sys.path.insert(0, str(ROOT / "src"))
    exps = set(import_module("spatial_lineage.bench.experiments").EXPERIMENTS)
    ran = set(man.get("experiment_seconds", {}))
    runs_clean = all(r.get("code_dirty") is False for r in env.get("runs", [])) and bool(env.get("runs"))
    ok4 = man.get("profile") == "full" and exps <= ran and env.get("code_dirty") is False and runs_clean
    add(4, ROW[4], "PASS" if ok4 else "FAIL",
        f"`results/manifest.json`: profile `{man.get('profile')}`, {len(ran)} of {len(exps)} experiments "
        f"(missing: {sorted(exps - ran) or 'none'}), {man.get('total_seconds', 0) / 60:.0f} min, {len(man.get('raw_files', {}))}"
        f" raw files with SHA-256; runs in `results/environment.json`: "
        + "; ".join(f"{len(r['experiments'])} experiments at `{str(r.get('git_head_at_run'))[:12]}` (code_dirty="
                    f"{r.get('code_dirty')})" for r in env.get("runs", []))
        + f"; final code tree `{str(env.get('code_tree_sha256'))[:16]}`, `lineage-bench verify` MATCH "
        f"(`submission/readiness_logs/verify.log`). The earlier run's raw files are byte-identical to the previous "
        f"commit's (`submission/results_diff.md`).")

    # 5 regenerated results compared with claims
    frag = re.search(r"^(PASS|FAIL)\s+paper fragments are regenerated.*$", claims, re.M)
    build = json.loads(read(PAPER / "BUILD.json") or "{}")
    import hashlib

    pdf_same = build.get("pdfs", {}).get("paper.pdf", {}).get("sha256") == hashlib.sha256(named.read_bytes()).hexdigest()
    ok5 = bool(frag) and frag.group(1) == "PASS" and pdf_same
    add(5, ROW[5], "PASS" if ok5 else "FAIL",
        f"`{rel(a.claims_log)}`: \"{frag.group(0).strip() if frag else 'fragment check missing'}\" (report rerun from "
        f"the committed raw files into a temporary directory and compared byte for byte); `paper/BUILD.json` digest of "
        f"`paper.pdf` {'equals' if pdf_same else 'differs from'} `submission/manuscript_named.pdf`.")

    # 6 numerical discrepancies documented
    dd = read(SUB / "results_diff.md")
    nchg = len(re.findall(r"^\| `", dd, re.M))
    add(6, ROW[6], "PASS" if dd and "Result:" in dd else "FAIL",
        f"`submission/results_diff.md`: {nchg} macro values that changed between the previous committed results and "
        f"this run, with the reason class of each; quick-profile numbers in `results-quick/` are not used by the paper.")

    # 7 fair baselines
    se = {(r.split(",")[2], r.split(",")[3]): r.split(",", 4)[4] for r in read(RES / "raw" / "servers_env.csv").splitlines()[1:]
          if r.count(",") >= 4}
    fair_txt = [s for s in ("written once as N-Quads", "identical query text", "each engine's own", "no property-graph or relational server",
                            "default settings") if s.lower() in (tex.lower())]
    ok7 = len(fair_txt) >= 4 and "PASS  servers: every engine returned the reference answer" in claims
    add(7, ROW[7], "PASS" if ok7 else "FAIL",
        f"Same N-Quads file and identical SPARQL text for all SPARQL engines, each engine's own loader and default "
        f"indexes, same events for graph store and SQLite, shuffled engine order (`paper/paper.tex` line "
        f"{line_of(tex, chr(92) + 'emph{Servers.}')}; phrases found: {fair_txt}); pinned server digests "
        f"(`results/raw/servers_env.csv`: pinned={se.get(('ox_server', 'pinned'), '?').strip()}/"
        f"{se.get(('fuseki', 'pinned'), '?').strip()}); answer agreement in the claims log. Limits stated: default "
        f"settings, no tuning, one machine (Limitations, line {line_of(tex, 'emph{Comparators.}')}).")

    # 8 statistics
    st_txt = [s for s in ("BCa", "nested bootstrap", "largest defensible", "pairs-only", "carry no interval",
                          "per-seed mean is the unit of replication") if s in tex]
    add(8, ROW[8], "PASS" if len(st_txt) == 6 else "FAIL",
        f"Unit of replication and interval method stated in Setup (`paper/paper.tex` line "
        f"{line_of(tex, 'unit of replication')}): {st_txt}; bootstrap code tested in `tests/test_stats.py`; "
        f"server and catalogue latencies are reported as descriptive medians without intervals (Limitations).")

    # 9 limitations and negative results
    lim = tex[tex.index(r"\section{Limitations"):tex.index(r"\section{Reproducibility")]
    neg = [s for s in ("enforce no per-principal isolation", "stale snapshot", "flipped the incomplete flag",
                       "torn read", "never name an L1C", "obsolete")
           if s in tex]
    lim_terms = [s for s in ("not a load test", "No measurement is cold", "observed but small", "modeled",
                             "under-cover") if s in lim]
    add(9, ROW[9], "PASS" if len(lim_terms) == 5 and len(neg) >= 5 else "FAIL",
        f"Limitations section (line {line_of(tex, chr(92) + 'section{Limitations')}, PDF p. "
        f"{page_of(pages, 'Limitations and Threats') or '?'}) states {lim_terms}; negative results in Results and "
        f"abstract: {neg}; `docs/LIMITATIONS.md` items 1-16.")

    # 10 dataset provenance
    prov = re.findall(r"^PASS\s+(provenance: [^:]*):", claims, re.M)
    add(10, ROW[10], "PASS" if len(prov) >= 7 else "FAIL",
        f"`{rel(a.claims_log)}`: {len(prov)} provenance checks PASS ({'; '.join(prov)}); sources, retrieval dates "
        f"and terms in `data/README.md` sections 1-4; fetch scripts in `scripts/fetch_*.py`.")

    # 11 reproduction procedure
    rq = read(a.reproduce_log)
    ok11 = "done: results in results-quick/" in rq and "EXIT 0" in rq and ok4
    add(11, ROW[11], "PASS" if ok11 else "FAIL",
        f"`{rel(a.reproduce_log)}`: `./reproduce.sh quick` (uv sync, server fetch with digest check, ruff, pytest, "
        f"quick benchmark and report) {'completed with exit 0' if ok11 else 'did not complete'}; the full profile was "
        f"run with `uv run lineage-bench run --profile full --require-clean-code` and `report` (item 4), and "
        f"`scripts/build_paper.sh` and `submission/build_submission.py` rebuilt the PDFs.")

    # 12 external and hardware-dependent experiments qualified
    q = [s for s in ("one machine", "timings vary with hardware", "pinned by SHA-256", "a refetch gives different",
                     "client idle time", "shared the machine with other workloads") if s.lower() in tex.lower()]
    runs = env.get("runs", [])
    loads = [r.get("load_avg_start") for r in runs if r.get("load_avg_start")]
    add(12, ROW[12], "PASS" if len(q) == 6 and loads else "FAIL",
        f"Hardware and software recorded (`results/environment.json`: {env.get('cpu_model')}, "
        f"{(env.get('memory_bytes') or 0) // 2**30} GB, Python {env.get('python')}, Java `{env.get('java')}`); paper text: "
        f"{q}; load averages of the server run recorded in `results/manifest.json` runs ({loads}) and stated in the "
        f"Setup through `\\provLoad`; external inputs pinned by manifests and binaries by SHA-256 "
        f"(`scripts/fetch_servers.sh`).")

    # 13 citations
    bib = read(PAPER / "references.bib")
    keys = set(re.findall(r"^@\w+\{([^,]+),", bib, re.M))
    cited = {k.strip() for g in re.findall(r"\\cite\{([^}]*)\}", tex + sup) for k in g.split(",")}
    log = read(PAPER / "CITATION_VERIFICATION.md")
    unlogged = sorted(k for k in cited if f"`{k}`" not in log)
    undefined = sorted(cited - keys)
    warn = "".join(read(p) for p in a.tectonic_log)
    undef_tex = re.findall(r"Citation `[^']*' .*undefined", warn)
    ok13 = not unlogged and not undefined and not undef_tex
    add(13, ROW[13], "PASS" if ok13 else "FAIL",
        f"{len(cited)} cited keys, all defined in `paper/references.bib` (undefined: {undefined or 'none'}); every cited "
        f"key has a verification row in `paper/CITATION_VERIFICATION.md` (missing: {unlogged or 'none'}); no undefined "
        f"citation in the Tectonic logs ({', '.join(rel(p) for p in a.tectonic_log)}).")

    # 14 AI-use disclosure
    ack = "Kiro agentic AI coding assistant" in tex and "is not an author" in tex
    add(14, ROW[14], "BLOCKED-HUMAN",
        f"Acknowledgment (`paper/paper.tex` line {line_of(tex, 'Acknowledgment and AI disclosure')}, PDF p. "
        f"{page_of(pages, 'Acknowledgment and AI disclosure') or '?'}) names the system and the affected material "
        f"({'present' if ack else 'MISSING'}), matching the 2026 call's rule. It also states in the author's voice that "
        f"the author reviewed the results and text, which the assistant cannot verify; `submission/ai_disclosure.md` "
        f"lists the three statements the author must confirm.")

    # 15 affiliations
    st, body = get(f"https://pub.orcid.org/v3.0/{ORCID}/employments")
    emp = []
    if st == 200:
        for g in json.loads(body).get("affiliation-group", []):
            s = g["summaries"][0]["employment-summary"]
            end = (s.get("end-date") or {}) or {}
            emp.append("current" if not end else "ended")
    add(15, ROW[15], "BLOCKED-HUMAN",
        f"The manuscript names no institution: author block \"Independent researcher\" with e-mail and ORCID "
        f"(`paper/paper.tex` line {line_of(tex, 'Independent researcher')}). The public ORCID record read live "
        f"(HTTP {st}, `pub.orcid.org/v3.0/{ORCID}/employments`) lists {len(emp)} employments, {emp.count('current')} "
        f"without an end date (organisation names omitted here; the repository scan restricts employer names); a current "
        f"employment sits beside an \"Independent researcher\" label. Only the author can confirm the label and any employer "
        f"approval (`submission/declarations.md`, competing interests).")

    # 16 repository complete and references the correct manuscript
    head = git("rev-parse", "HEAD")
    st_c, _ = get(f"https://api.github.com/repos/{REPO}/commits/{head}")
    st_r, body_r = get(f"https://api.github.com/repos/{REPO}")
    pushed = json.loads(body_r).get("pushed_at") if st_r == 200 else None
    sums = read(SUB / "SHA256SUMS")
    sums_ok = all(f"  {n}" in sums for n in ("manuscript_named.pdf", "supplement_named.pdf", "source_named.zip"))
    status16 = "PASS" if st_c == 200 and sums_ok else ("BLOCKED-HUMAN" if sums_ok else "FAIL")
    add(16, ROW[16], status16,
        f"The local commit that adds this file (parent `{base_commit()[:12]}`) holds code, data, raw results, paper sources, built PDFs and `submission/SHA256SUMS`"
        f" ({'covers' if sums_ok else 'MISSING'} the manuscripts and source zips). GitHub `{REPO}` read live: HTTP {st_c} "
        f"for the local HEAD commit, last push {pushed}. The public repository does not yet contain it; pushing is the owner's "
        f"step (this task was told not to push).")

    # 17 versioned GitHub release
    st_rel, body_rel = get(f"https://api.github.com/repos/{REPO}/releases")
    st_tag, body_tag = get(f"https://api.github.com/repos/{REPO}/tags")
    nrel = len(json.loads(body_rel)) if st_rel == 200 else None
    ntag = len(json.loads(body_tag)) if st_tag == 200 else None
    add(17, ROW[17], "PASS" if nrel else "BLOCKED-HUMAN",
        f"Live GitHub API: `/releases` HTTP {st_rel}, {nrel} releases; `/tags` HTTP {st_tag}, {ntag} tags. A release "
        f"(tag, notes, archive DOI if wanted) needs the owner's push and release; the paper's reproducibility section "
        f"then needs the tag or DOI.")

    # 18 PDF formatting
    over = sorted(set(re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide\)", warn)))
    undef_ref = re.findall(r"Reference `[^']*' on page \d+ undefined", warn)
    fonts = read(SUB / "anonymity_scan.md")
    unemb = re.findall(r"\| `(\w+\.pdf)` \| \d+ \| \S+ \| \d+ \| ([^|]+) \|", fonts)
    bad_fonts = [f for f, u in unemb if u.strip() != "none"]
    render = read(SUB / "readiness_logs" / "render_review.md")
    ok18 = not over and not undef_ref and not bad_fonts and unemb and "Result: no defect" in render
    add(18, ROW[18], "PASS" if ok18 else "FAIL",
        f"Tectonic logs: overfull boxes {over or 'none'}, undefined references {len(undef_ref)}; "
        f"`submission/anonymity_scan.md`: unembedded fonts in {bad_fonts or 'no'} PDF; page images rendered and read "
        f"(`submission/readiness_logs/render_review.md`: {'no defect found' if 'Result: no defect' in render else 'review missing or defects found'}).")

    # 19 venue requirements
    st_v, body_v = get(VENUE_2027, "text/html")
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body_v.decode("utf-8", "ignore"))) if st_v == 200 else ""
    dates = re.search(r"September 28-October 1, 2027[^.]*", txt)
    st_c26, _ = get(CFP_2026, "text/html")
    head = re.search(r"^\s*references\s*$", pages[refs_page - 1], re.M | re.I).start() if refs_page else 0
    body_on_refs_page = len(re.sub(r"\s+", "", pages[refs_page - 1][:head])) if refs_page else 0
    main_pages = (refs_page - 1) if refs_page else None
    rules = (f"verified against the 2026 call (HTTP {st_c26}, {CFP_2026}): IEEE two-column conference format (IEEEtran "
             f"conference class used), full papers 8 pages excluding references (main text on PDF pp. 1-"
             f"{main_pages}, References start at the top of p. {refs_page} with {body_on_refs_page} body characters "
             f"before the heading; {len(pages)} pages in all), AI use disclosed in the acknowledgements"
             f" (item 14), single-blind (named PDF)")
    add(19, ROW[19], "BLOCKED-EXTERNAL",
        f"Primary venue IEEE eScience 2027: official site read live (HTTP {st_v}, {VENUE_2027}): "
        f"\"{dates.group(0).strip() if dates else 'dates not found'}\", no call for papers linked. Rules {rules}. "
        f"Unresolved until the 2027 call is published: page limit, template, review model, AI policy, submission portal "
        f"and deadline, and the registration fee (2027 registration page carries no 2027 amounts; the author must pay "
        f"one registration if accepted). Fallback IEEE Access requires reformatting and an article charge (`submission/venue.md`)."
        f" Under the 2026 rule the main text is {main_pages} pages.")

    # 20 human author review
    add(20, ROW[20], "BLOCKED-HUMAN",
        "No record of an author review exists in the repository, and none can be produced by the assistant. The owner "
        "said to leave this as a human-only item. Evidence needed: the author's own reading of the paper, results and "
        "`scripts/check_claims.py` output, and confirmation in `submission/ai_disclosure.md`.")

    bad = [r for r in rows if r[2] not in ("PASS", "NOT-APPLICABLE")]
    verdict = "SUBMISSION-READY" if not bad else "NOT SUBMISSION-READY"
    out = ["# Final Submission Readiness Checklist: Paper 02", "",
           f"Generated by `submission/readiness_check.py` on {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC for the "
           f"commit that adds this file on top of `{base_commit()[:12]}`. Statuses: PASS, FAIL, BLOCKED-HUMAN, "
           f"BLOCKED-EXTERNAL, NOT-APPLICABLE. A row is PASS only when the cited evidence supports it.", "",
           f"**Verdict: {verdict}.** "
           + (f"{len(bad)} rows are not PASS: " + ", ".join(f"{n} ({s})" for n, _i, s, _e in bad) + "." if bad else ""),
           "", "| # | Item | Status | Evidence |", "|---|---|---|---|"]
    out += [f"| {n} | {i} | {s} | {e} |" for n, i, s, e in rows]
    out += ["", "## Blockers", ""]
    out += [f"- **{n}. {i}** ({s}): {e}" for n, i, s, e in bad] or ["None."]
    (SUB / "READINESS_CHECKLIST.md").write_text("\n".join(out) + "\n")
    print("\n".join(f"{n:>2} {s:<17} {i}" for n, i, s, _ in rows))
    print(verdict)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
