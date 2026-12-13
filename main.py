#!/usr/bin/env python3
"""ELYRA CLI.  python main.py            -> output.csv + traces + evaluation reports
              python main.py --serve    -> start the API (and built UI if present)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from elyra import config  # noqa: E402


def generate(args) -> int:
    from elyra.data import Dataset
    from elyra.evaluation import evaluate_runs, score_against_samples, validate_csv
    from elyra.output import write_csv
    from elyra.pipeline import run_all
    from elyra.reports import write_evaluation_md, write_traces, write_usage_md

    ds = Dataset()
    t0 = time.time()
    runs = run_all(ds, progress=lambda i, n: (i % 100 == 0 or i == n) and print(f"  planned {i}/{n}"))
    secs = time.time() - t0
    out = Path(args.output or config.OUTPUT_PATH)
    write_csv([r.rec for r in runs], out)
    root = out.parent
    write_traces(runs, root / "agent_traces" / "agent_trace.jsonl")
    ev = write_evaluation_md(ds, runs, root / "evaluation" / "evaluation.md")
    write_usage_md(root / "evaluation" / "usage_report.md", len(runs), secs)
    v = validate_csv(out, ds, ds.request_ids())
    reg = score_against_samples(ds, run_all(ds, list(ds.sample_requests["case_id"])))
    print(f"wrote {out} ({v['rows']} rows) valid={v['valid']} problems={v['problems'][:3]}")
    print(f"evaluation: {ev['passed']}/{ev['total']} cases PASS | sample regression: {reg}")
    return 0 if v["valid"] and ev["passed"] == ev["total"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="ELYRA - AI Marketing Decision Intelligence")
    ap.add_argument("--output", help="output.csv path (default: project root)")
    ap.add_argument("--serve", action="store_true", help="start the API server")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    if args.serve:
        import uvicorn
        uvicorn.run("elyra.api:app", host="127.0.0.1", port=args.port)
        return 0
    return generate(args)


if __name__ == "__main__":
    raise SystemExit(main())
