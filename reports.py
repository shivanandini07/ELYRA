"""Writes the submission reports: evaluation/evaluation.md, evaluation/usage_report.md, raw agent traces."""
from __future__ import annotations

import json
from pathlib import Path

from .evaluation import check_run, known_ids
from .llm import llm
from .pipeline import CaseRun


def write_traces(runs: list[CaseRun], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in runs:
            for ev in r.trace:
                fh.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")


def write_evaluation_md(ds, runs: list[CaseRun], path: Path) -> dict:
    ids = known_ids(ds)
    lines = ["# ELYRA evaluation report", "",
             "Independent checks (retrieval, cutoff-aware evidence, secondary limits, caps, budget arithmetic, evidence ids) "
             "re-run on every scored case. Verdict is PASS only if every check passes.", ""]
    n_pass = 0
    body = []
    for r in runs:
        fails = check_run(ds, r, ids)
        n_pass += not fails
        funded = ", ".join(f"{a['ad_variant_id']}@{a['scope']['scope_id']} ${a['allocation_usd']}" for a in r.rec.allocations) or "none (budget held)"
        steps = " > ".join(sorted({e["stage"] for e in r.trace}, key=[e["stage"] for e in r.trace].index))
        reason = "all checks passed" if not fails else "; ".join(f"{f['check']}: {f['message']}" for f in fails)
        body.append(f"| {r.request['case_id']} | {'PASS' if not fails else 'FAIL'} | {funded} | ${r.rec.unallocated} | {reason} | {steps} |")
    lines += [f"**Summary:** {n_pass}/{len(runs)} cases PASS.", "",
              "| case_id | verdict | funded | unallocated | reason | steps |", "|---|---|---|---|---|---|"] + body
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"passed": n_pass, "total": len(runs)}


def write_usage_md(path: Path, runs: int, seconds: float) -> None:
    s = llm.status()
    txt = f"""# ELYRA usage report

Run that generated the submitted output.csv.

| item | value |
|---|---|
| cases processed | {runs} |
| wall-clock time | {seconds:.1f} s |
| language-model provider | {s['provider']} |
| model calls | {s['calls']} |
| input tokens | {s['input_tokens']} |
| output tokens | {s['output_tokens']} |
| model cost | $0.00 |
| mode | {s['mode']} |

Planning, metric calculation, budget optimization, evidence validation and CSV writing are deterministic
and reproducible. Creative inspection uses catalog copy, ffprobe/ffmpeg frame extraction and Tesseract OCR
when installed; no vision-language model is used. Video-frame OCR may vary slightly with the Tesseract version.
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(txt, encoding="utf-8")
