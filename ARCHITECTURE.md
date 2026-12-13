# ELYRA architecture

| Agent (module) | Responsibility |
|---|---|
| Client Intelligence (`data.py` briefs, `constraints.py`) | brief sections, budget, KPIs; explicit rules parsed from the request text |
| Data Retrieval (`data.py`) | read-only SQLite/CSV access, indexed per case, id validation (`pipeline.validate_data`) |
| Performance Intelligence (`metrics.py`) | per delivery -> per (ad, scope) evidence at `as_of`; spend, settled outcomes, secondary num/den, ad limits |
| Creative Intelligence (`creative.py`) | catalog copy/CTA, image size, video probe, frame extraction, OCR, segment CTA-per-100 |
| Strategic Reasoning (`recommend.py`) | A/B interpretation from catalog diffs, reference-extract comparability, sensitivity, breakdown notes |
| Budget Optimization (`budget.py`) | qualification gate + greedy by efficiency under scope/ad/shared caps; full-budget and single-block modes |
| Recommendation + Evidence (`recommend.py`, `output.py`) | the 8 CSV columns; each record used is logged with a one-line claim |
| Evaluation (`evaluation.py`, `reports.py`) | independent per-case checks, CSV contract validation, sample regression, reports |

Flow: `pipeline.run_case` calls the stages in order and appends one event per stage to the raw trace (`agent_traces/agent_trace.jsonl`; `model_used` is null unless a model was called).

Data model: `case_scopes` (eligibility, cap) -> `delivery_report` (spend) -> `outcome_reports` / `secondary_reports` (cutoff-aware, latest report on/before `as_of`) ; `ad_limits` (latest effective on/before `as_of`) ; `ab_tests`, `video_segment_metrics`. Peer ads live in scopes without a case and are never funded.

API (`api.py`, FastAPI): `/api/overview`, `/requests`, `/requests/{id}`, `/ask`, `/simulate`, `/campaigns`, `/ads/{id}`, `/media`, `/analytics`, `/evaluation`, `/generate`, `/output/download`, `/settings`. UI (`frontend/`, React+TS+Vite) has ten pages; only the four brand colours are used (shades are alpha mixes).
