# ELYRA - AI Marketing Decision Intelligence Platform
*Clarity in every decision. Intelligence in every investment.*

ELYRA is an evidence-driven marketing decision agent for the HackerRank Orchestrate December 2026 challenge. For each client request it retrieves the brief and delivery records, rebuilds what was **knowable at the cutoff date**, applies the secondary-KPI limit, respects caps, allocates budget, leaves unsupported money unallocated, proposes controlled tests, and writes the exact `output.csv`. A React app sits on top of the same pipeline.

## Quick start
```bash
# 1. backend
cd backend
pip install -r requirements.txt
export ELYRA_DATASET_DIR=/path/to/hackerrank-orchestrate-december26-main/dataset   # folder with marketing_requests.csv + *.sqlite
python main.py                      # ONE command: writes ../output.csv, ../evaluation/*.md, ../agent_traces/agent_trace.jsonl
python -m pytest -q                 # 12 tests

# 2. app (optional)
cd ../frontend && npm install && npm run build
cd ../backend && python main.py --serve     # http://127.0.0.1:8000  (or `npm run dev` in frontend/ for hot reload)
```
Windows PowerShell: `$env:ELYRA_DATASET_DIR="C:\path\dataset"`. The dataset is opened read-only and never modified.

**Competition layout:** copy `backend/` to `code/` in the challenge checkout; `python3 code/main.py` (set `ELYRA_OUTPUT_PATH=output.csv` at the repo root) reproduces the CSV.

## What the agent does
Request -> brief retrieval -> data retrieval -> validation -> performance analysis -> creative inspection -> strategic reasoning -> budget optimization -> recommendation -> evidence validation -> output -> evaluation (see `ARCHITECTURE.md`).

Key rules enforced from the data (not hard-coded answers):
- Reports dated after `as_of` are ignored; pending reports (null counts) are never treated as zero or as settled; placeholder/provisional definitions are not authoritative.
- Ad limits and shared caps use the latest record effective on or before the cutoff; scope caps are shared by all ads in a scope.
- Secondary limits are checked with exact integer arithmetic (`at the boundary` passes `<=`/`>=`).
- Greedy-by-efficiency allocation is optimal for the only supported return model (observed outcomes per observed dollar); no marginal-return extrapolation; leftover budget stays unallocated.
- Request-specific rules parsed from the question: minimum confirmed outcomes, shared ad caps with dates, signed contribution terms, full-budget / single-block alternatives, test media + setup fees, result-date arithmetic, conditional tests, reference-extract comparability, sensitivity to one more failure.
- Completed A/B tests: what changed is read from the **ad catalog** (copy, CTA, media), not from the descriptive text, and credit is given to a single element only when exactly one differs.

## Models and reproducibility
The core is deterministic and needs **no API key**. `Settings` (or `ELYRA_LLM_PROVIDER=gemini|anthropic` + key) can enable an optional model, but nothing in the shipped plan depends on it, and `evaluation/usage_report.md` reports real call counts (0 by default). Creative inspection uses catalog text, `ffprobe`/`ffmpeg` frame extraction and Tesseract OCR when installed; **no vision-language model is used**. Re-running produces an identical CSV (OCR text in creative notes can vary with the Tesseract version).

## How evaluation works
`evaluation.py` re-checks every case independently: budget arithmetic, eligibility, scope/ad caps, secondary limit on settled evidence, ad/campaign identity, existence of every evidence id, no zero-for-missing. `evaluation/evaluation.md` has one verdict per case. Regression: allocations and unallocated amounts match all 37 `sample_output.csv` plans.

## Layout
`backend/elyra/` data, metrics, constraints, budget, creative, recommend, pipeline, evaluation, reports, output, llm, api - `backend/tests/` - `frontend/src/` pages and UI - `output.csv`, `evaluation/`, `agent_traces/` generated artifacts.

## Known limits
Narrative fields (rationale wording, proposed-test hypotheses, creative suggestions) are template-driven from retrieved facts; where the request needs genuine creative judgement the text is generic and says so. Only allocations are verified against worked answers; the hidden grader may weigh text fields differently. The development transcript (`log.txt`) and `agent-trace.zip` required by the submission must be produced from your own coding-session export.
