"""Autonomous workflow.

Client Request -> Brief Retrieval -> Data Retrieval -> Data Validation -> Performance Analysis
-> Creative Inspection -> Strategic Reasoning -> Budget Optimization -> Recommendation
Generation -> Evidence Validation -> Output Generation -> Evaluation.

Every stage appends a structured event to the case's *raw agent trace* so each decision is
reproducible and auditable.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Optional

from . import config
from .budget import Plan, optimize
from .constraints import Rules, parse_rules
from .data import Dataset, get_dataset
from .metrics import EvidenceBuilder, PairFact
from .recommend import Recommendation, Recommender


@dataclass
class CaseRun:
    request: dict
    rules: Rules
    pairs: dict
    plan: Plan
    rec: Recommendation
    trace: list[dict] = field(default_factory=list)
    validation: dict = field(default_factory=dict)


class Tracer:
    def __init__(self, case_id: str):
        self.case_id = case_id
        self.events: list[dict] = []
        self._t0 = time.time()

    def step(self, stage: str, tool: str, inputs: dict, output: dict, note: str = "") -> None:
        self.events.append({
            "case_id": self.case_id, "seq": len(self.events) + 1, "stage": stage, "tool": tool,
            "inputs": inputs, "output": output, "note": note,
            "model_used": None,  # the analytical core is deterministic; no model call is made
            "elapsed_ms": round((time.time() - self._t0) * 1000, 1),
        })


def validate_data(ds: Dataset, req: dict, pairs: dict) -> dict:
    issues: list[str] = []
    ads_ok = True
    for (ad_id, scope_id), p in pairs.items():
        ad = ds.ad(ad_id)
        if ad is None:
            issues.append(f"{ad_id} missing from the ad catalog")
            ads_ok = False
            continue
        if ad["campaign_id"] != req["campaign_id"]:
            issues.append(f"{ad_id} belongs to {ad['campaign_id']}, not {req['campaign_id']}")
        if ad["ad_source"] != "campaign":
            issues.append(f"{ad_id} is a peer ad and cannot be funded")
        if p.scope.get("case_id") != req["case_id"]:
            issues.append(f"{scope_id} does not belong to {req['case_id']}")
        for f in p.deliveries:
            if f.date > str(req["as_of"]):
                issues.append(f"{f.delivery_id} dated after cutoff")
    return {"ok": not issues, "issues": issues, "pairs": len(pairs)}


def run_case(ds: Dataset, req: dict, rec_agent: Optional[Recommender] = None) -> CaseRun:
    tr = Tracer(req["case_id"])
    tr.step("client_request", "get_request", {"case_id": req["case_id"]},
            {k: req.get(k) for k in ("campaign_id", "as_of", "decision_deadline", "budget_usd", "objective",
                                      "success_event", "secondary_metric", "secondary_operator", "secondary_limit_pct")})
    brief = ds.brief(req["campaign_id"])
    tr.step("brief_retrieval", "get_campaign_brief", {"campaign_id": req["campaign_id"]},
            {"found": bool(brief), "title": brief and brief["title"], "total_budget_usd": brief and brief["total_budget_usd"]})
    rules = parse_rules(req["question"], str(req["as_of"]))
    tr.step("client_request", "parse_request_rules", {"question_chars": len(req["question"])},
            {k: v for k, v in rules.__dict__.items() if v not in (None, [], {}, False)})
    eb = EvidenceBuilder(ds)
    scopes = ds.case_scopes(req["case_id"])
    tr.step("data_retrieval", "get_case_scopes", {"case_id": req["case_id"]},
            {"scopes": len(scopes), "eligible": int((scopes["eligible"] == 1).sum())})
    pairs = eb.pair_facts(req)
    tr.step("data_retrieval", "build_pair_evidence", {"as_of": str(req["as_of"])},
            {"pairs": len(pairs), "deliveries": sum(len(p.deliveries) for p in pairs.values())})
    val = validate_data(ds, req, pairs)
    tr.step("data_validation", "validate_identifiers", {}, val)
    tr.step("performance_analysis", "compute_metrics", {},
            {f"{k[0]}@{k[1]}": {"spend": r2s(p.spend), "outcomes": p.outcomes, "outcome_status": p.outcome_status,
                                "sec": [p.sec_num, p.sec_den], "sec_status": p.sec_status, "meets": p.meets_limit}
             for k, p in pairs.items()})
    plan = optimize(req, rules, pairs)
    tr.step("budget_optimization", "optimize_allocation", {"budget": req["budget_usd"], "mode": plan.mode},
            {"allocations": [(a.ad_id, a.scope_id, a.amount) for a in plan.allocations],
             "unallocated": plan.unallocated,
             "excluded": {f"{k[0]}@{k[1]}": v for k, v in plan.excluded.items()}})
    rec_agent = rec_agent or Recommender(ds)
    rec = rec_agent.recommend(req, rules, plan, pairs)
    tr.step("creative_inspection", "inspect_creative", {},
            {"recommendations": len(rec.creative),
             "inspection": "catalog copy, ffprobe/ffmpeg frames and Tesseract OCR where applicable; no vision model"})
    tr.step("recommendation_generation", "compose_output", {},
            {"allocations": rec.allocations, "comparisons": [c["status"] for c in rec.comparisons],
             "evidence_refs": len(rec.evidence)})
    return CaseRun(request=req, rules=rules, pairs=pairs, plan=plan, rec=rec, trace=tr.events, validation=val)


def r2s(x):
    return round(float(x), 2)


def run_all(ds: Optional[Dataset] = None, case_ids: Optional[list[str]] = None, progress=None) -> list[CaseRun]:
    ds = ds or get_dataset()
    rec_agent = Recommender(ds)
    ids = case_ids or ds.request_ids()
    runs = []
    for i, cid in enumerate(ids):
        runs.append(run_case(ds, ds.get_request(cid), rec_agent))
        if progress:
            progress(i + 1, len(ids))
    return runs
