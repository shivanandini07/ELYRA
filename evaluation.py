"""Evaluation Agent: independent checks of retrieval, calculations, constraints and output format."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ValidationError

from .data import Dataset
from .metrics import meets
from .output import COLUMNS, JSON_COLUMNS
from .pipeline import CaseRun


class _Scope(BaseModel):
    scope_id: str


class _Alloc(BaseModel):
    ad_variant_id: str
    scope: _Scope
    allocation_usd: float


class _Ref(BaseModel):
    source_id: str
    detail: str


def known_ids(ds: Dataset) -> set[str]:
    t = ds.t
    ids = set(ds.requests["case_id"]) | set(ds.sample_requests.get("case_id", []))
    for col, tab in [("ad_id", "ads"), ("scope_id", "case_scopes"), ("delivery_id", "delivery_report"),
                     ("report_id", "outcome_reports"), ("report_id", "secondary_reports"),
                     ("limit_id", "ad_limits"), ("comparison_id", "ab_tests"),
                     ("segment_report_id", "video_segment_metrics")]:
        ids |= set(t[tab][col])
    ids |= set(ds.briefs.keys())
    return ids


def check_run(ds: Dataset, run: CaseRun, ids: set[str]) -> list[dict]:
    """Return a list of failed checks (empty = pass)."""
    req, rec, fails = run.request, run.rec, []

    def fail(check, msg):
        fails.append({"case_id": req["case_id"], "check": check, "message": msg})

    total = sum(a["allocation_usd"] for a in rec.allocations)
    budget = float(req["budget_usd"])
    if total > budget + 1e-6:
        fail("budget", f"allocated {total} > budget {budget}")
    if abs((budget - total) - float(rec.unallocated)) > 0.01:
        fail("budget", f"unallocated {rec.unallocated} != budget - allocated {budget - total}")
    scope_tot: dict[str, float] = {}
    for a in rec.allocations:
        key = (a["ad_variant_id"], a["scope"]["scope_id"])
        p = run.pairs.get(key)
        if p is None:
            fail("retrieval", f"{key} has no delivery evidence in this case")
            continue
        scope_tot[key[1]] = scope_tot.get(key[1], 0) + a["allocation_usd"]
        if not p.eligible:
            fail("eligibility", f"{key} scope ineligible")
        if p.ad_cap_usd is not None and a["allocation_usd"] > p.ad_cap_usd + 1e-6:
            fail("cap", f"{key} exceeds ad cap {p.ad_cap_usd}")
        if p.outcome_status != "confirmed":
            fail("evidence", f"{key} funded on non-settled outcomes")
        if p.sec_status != "confirmed" or not meets(p.sec_num, p.sec_den, req["secondary_operator"], float(req["secondary_limit_pct"])):
            if run.plan.mode == "greedy" or run.plan.mode == "single_block":
                fail("secondary_limit", f"{key} does not meet the secondary limit on settled evidence")
        ad = ds.ad(key[0])
        if ad is None or ad["ad_source"] != "campaign" or ad["campaign_id"] != req["campaign_id"]:
            fail("retrieval", f"{key[0]} is not a campaign ad of {req['campaign_id']}")
    for sid, tot in scope_tot.items():
        cap = ds.scope(sid)["max_spend_usd"] or 0
        if tot > cap + 1e-6:
            fail("cap", f"{sid} total {tot} exceeds scope cap {cap}")
    for e in rec.evidence:
        if e["source_id"] not in ids:
            fail("evidence_ref", f"unknown source_id {e['source_id']}")
    for m in rec.decision_metrics:
        if m["primary"]["status"] == "confirmed" and m["primary"]["value"] is None:
            fail("metrics", "confirmed primary metric with null value")
        if m["secondary"]["status"] != "confirmed" and m["secondary"]["meets_limit"] is not None:
            fail("metrics", "meets_limit set without a settled secondary metric")
        if m["qualifying_outcomes"] == 0 and m["primary"]["value"] == 0:
            fail("metrics", "missing/zero outcomes treated as a zero ratio")
    for a in rec.allocations:
        if not any(e["source_id"] in (a["scope"]["scope_id"], a["ad_variant_id"]) or e["source_id"].startswith("delivery") for e in rec.evidence):
            fail("evidence_ref", f"no evidence for {a}")
    if not rec.rationale.strip():
        fail("rationale", "empty")
    return fails


def evaluate_runs(ds: Dataset, runs: list[CaseRun]) -> dict:
    ids = known_ids(ds)
    fails = []
    for r in runs:
        fails += check_run(ds, r, ids)
    return {"cases": len(runs), "failed_checks": len(fails), "cases_with_failures": len({f["case_id"] for f in fails}),
            "failures": fails[:200], "passed": not fails}


def validate_csv(path: Path | str, ds: Optional[Dataset] = None, expected_cases: Optional[list[str]] = None) -> dict:
    problems: list[str] = []
    with open(path, encoding="utf-8", newline="") as fh:
        rdr = csv.DictReader(fh)
        if rdr.fieldnames != COLUMNS:
            problems.append(f"header {rdr.fieldnames} != {COLUMNS}")
        rows = list(rdr)
    seen = set()
    for r in rows:
        cid = r["case_id"]
        if cid in seen:
            problems.append(f"duplicate case {cid}")
        seen.add(cid)
        for c in JSON_COLUMNS:
            try:
                v = json.loads(r[c])
                if not isinstance(v, list):
                    problems.append(f"{cid}.{c} is not a JSON array")
            except Exception as e:
                problems.append(f"{cid}.{c} invalid JSON: {e}")
        try:
            [_Alloc(**a) for a in json.loads(r["allocations_json"])]
            [_Ref(**a) for a in json.loads(r["evidence_refs_json"])]
            float(r["unallocated_budget_usd"])
        except (ValidationError, ValueError, Exception) as e:  # noqa: BLE001
            problems.append(f"{cid} schema: {str(e)[:120]}")
    if expected_cases is not None:
        miss = set(expected_cases) - seen
        extra = seen - set(expected_cases)
        if miss:
            problems.append(f"missing cases: {sorted(miss)[:5]}...")
        if extra:
            problems.append(f"unexpected cases: {sorted(extra)[:5]}...")
        if [r["case_id"] for r in rows] != list(expected_cases):
            problems.append("row order differs from marketing_requests.csv")
    return {"rows": len(rows), "problems": problems, "valid": not problems}


def score_against_samples(ds: Dataset, runs: list[CaseRun]) -> dict:
    """Regression: allocation + unallocated vs. the 37 worked sample answers."""
    p = ds.root / "sample_output.csv"
    if not p.exists():
        return {"available": False}
    exp = {r["case_id"]: r for r in csv.DictReader(open(p, encoding="utf-8"))}
    ok = n = 0
    diffs = []
    for r in runs:
        e = exp.get(r.request["case_id"])
        if not e:
            continue
        n += 1
        mine = sorted((a["ad_variant_id"], a["scope"]["scope_id"], a["allocation_usd"]) for a in r.rec.allocations)
        want = sorted((a["ad_variant_id"], a["scope"]["scope_id"], a["allocation_usd"]) for a in json.loads(e["allocations_json"]))
        same = mine == want and abs(float(e["unallocated_budget_usd"]) - float(r.rec.unallocated)) < 0.01
        ok += same
        if not same:
            diffs.append(r.request["case_id"])
    return {"available": True, "cases": n, "allocation_matches": ok, "mismatched": diffs}
