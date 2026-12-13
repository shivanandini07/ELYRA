"""FastAPI layer: every number the UI shows is computed by the agent pipeline on request."""
from __future__ import annotations

import copy
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .budget import optimize, primary_value
from .data import Dataset, get_dataset
from .evaluation import check_run, evaluate_runs, known_ids, score_against_samples, validate_csv
from .llm import llm
from .output import write_csv
from .pipeline import CaseRun, run_case
from .recommend import Recommender

app = FastAPI(title="ELYRA", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_lock = threading.Lock()
_runs: dict[str, CaseRun] = {}
_state = {"loaded": 0, "total": 0, "ready": False, "seconds": None}


def ds() -> Dataset:
    return get_dataset()


def _warm() -> None:
    d = ds()
    rec = Recommender(d)
    ids = d.request_ids()
    _state["total"] = len(ids)
    t = time.time()
    for cid in ids:
        r = run_case(d, d.get_request(cid), rec)
        with _lock:
            _runs[cid] = r
            _state["loaded"] += 1
    _state["ready"] = True
    _state["seconds"] = round(time.time() - t, 1)


@app.on_event("startup")
def startup() -> None:
    threading.Thread(target=_warm, daemon=True).start()


def get_run(case_id: str) -> CaseRun:
    with _lock:
        r = _runs.get(case_id)
    if r:
        return r
    try:
        req = ds().get_request(case_id)
    except KeyError:
        raise HTTPException(404, f"unknown case {case_id}")
    r = run_case(ds(), req)
    with _lock:
        _runs[case_id] = r
    return r


def pair_dict(req, rules, p, plan) -> dict:
    val, name, unit = primary_value(req, rules, p)
    alloc = next((a.amount for a in plan.allocations if (a.ad_id, a.scope_id) == (p.ad_id, p.scope_id)), 0)
    return {
        "ad_id": p.ad_id, "scope_id": p.scope_id, "region": p.scope.get("region"), "audience": p.scope.get("audience"),
        "platform": p.scope.get("platform"), "channel": p.scope.get("channel"), "eligible": p.eligible,
        "scope_cap_usd": p.scope_cap_usd, "ad_cap_usd": p.ad_cap_usd, "spend_usd": round(p.spend, 2),
        "all_spend_usd": round(p.all_spend, 2), "outcomes": p.outcomes, "outcome_status": p.outcome_status,
        "primary": val, "primary_name": name, "sec_num": p.sec_num, "sec_den": p.sec_den, "sec_value": p.sec_value,
        "sec_status": p.sec_status, "meets_limit": p.meets_limit, "allocation_usd": alloc,
        "excluded_reason": plan.excluded.get((p.ad_id, p.scope_id)),
        "limit_note": p.ad_limit_reason,
        "impressions": sum(f.impressions for f in p.deliveries), "clicks": sum(f.clicks for f in p.deliveries),
        "deliveries": [f.__dict__ for f in p.deliveries],
    }


def run_dict(r: CaseRun) -> dict:
    req = r.request
    d = ds()
    return {
        "request": req, "brief": (d.brief(req["campaign_id"]) or {}).get("text"),
        "brief_title": (d.brief(req["campaign_id"]) or {}).get("title"),
        "rules": {k: v for k, v in r.rules.__dict__.items() if v not in (None, [], {}, False)},
        "pairs": [pair_dict(req, r.rules, p, r.plan) for p in r.pairs.values()],
        "plan": {"mode": r.plan.mode, "unallocated": r.plan.unallocated,
                 "allocations": [a.__dict__ for a in r.plan.allocations],
                 "excluded": {f"{k[0]}|{k[1]}": v for k, v in r.plan.excluded.items()}},
        "recommendation": {
            "allocations": r.rec.allocations, "unallocated": r.rec.unallocated,
            "decision_metrics": r.rec.decision_metrics, "creative": r.rec.creative,
            "comparisons": r.rec.comparisons, "evidence": r.rec.evidence, "rationale": r.rec.rationale,
        },
        "validation": r.validation, "trace": r.trace,
        "checks": check_run(d, r, known_ids(d)),
        "actions": actions(r),
    }


def actions(r: CaseRun) -> list[dict]:
    """Map the plan onto ELYRA's action vocabulary (derived, never invented)."""
    out = []
    for a in r.plan.allocations:
        head = r.plan.headroom.get((a.ad_id, a.scope_id), 0)
        out.append({"action": "SCALE" if head > 0 else "FUND", "ad_id": a.ad_id, "scope_id": a.scope_id, "usd": a.amount})
    for (ad, sc), why in r.plan.excluded.items():
        if why.startswith("secondary metric") or why.startswith("outcome evidence"):
            out.append({"action": "HOLD_UNALLOCATED", "ad_id": ad, "scope_id": sc, "reason": why})
        elif why in ("fails secondary limit", "scope not eligible", "scope spend cap is $0", "ad limit is $0") or "required" in why:
            out.append({"action": "PAUSE", "ad_id": ad, "scope_id": sc, "reason": why})
    if r.plan.unallocated > 0 and not r.plan.allocations:
        out.append({"action": "HOLD_UNALLOCATED", "usd": r.plan.unallocated})
    if any(c["status"] == "proposed" for c in r.rec.comparisons):
        out.append({"action": "TEST"})
    if r.rec.creative:
        out.append({"action": "IMPROVE_CREATIVE"})
    return out


# ------------------------------------------------------------------------ routes
@app.get("/api/health")
def health():
    return {"ok": True, "ready": _state["ready"], "loaded": _state["loaded"], "total": _state["total"],
            "dataset": str(config.DATASET_DIR)}


@app.get("/api/overview")
def overview():
    return {**ds().overview(), "state": _state}


@app.get("/api/requests")
def requests(q: str = "", campaign: str = "", objective: str = "", limit: int = 100, offset: int = 0):
    df = ds().requests
    if campaign:
        df = df[df["campaign_id"] == campaign]
    if objective:
        df = df[df["objective"] == objective]
    if q:
        df = df[df["question"].str.contains(q, case=False, regex=False) | df["case_id"].str.contains(q, case=False, regex=False)]
    rows = df.iloc[offset: offset + limit]
    out = []
    for _, r in rows.iterrows():
        brief = ds().brief(r.campaign_id) or {}
        out.append({"case_id": r.case_id, "campaign_id": r.campaign_id, "client": brief.get("title"), "as_of": r.as_of,
                    "budget_usd": r.budget_usd, "objective": r.objective, "question": r.question})
    return {"total": int(len(df)), "items": out}


@app.get("/api/requests/{case_id}")
def request_detail(case_id: str):
    return run_dict(get_run(case_id))


class AskBody(BaseModel):
    case_id: str
    question: str


@app.post("/api/ask")
def ask(body: AskBody):
    r = get_run(body.case_id)
    q = body.question.lower()
    rec = r.rec
    pairs = r.plan.excluded
    ans, src = [], []
    if any(k in q for k in ("why", "exclude", "not fund", "skip", "pause")):
        if pairs:
            ans.append("Excluded or not funded: " + "; ".join(f"{k[0]} in {rec_region(k[1])}: {v}" for k, v in pairs.items()) + ".")
        else:
            ans.append("Every candidate with evidence was funded or had spend room.")
    if any(k in q for k in ("budget", "allocate", "spend", "unallocated", "how much", "fund")):
        ans.append(f"Allocated {sum(a['allocation_usd'] for a in rec.allocations)} of {r.request['budget_usd']} "
                   f"(unallocated {rec.unallocated}): " + ", ".join(f"{a['ad_variant_id']}@{a['scope']['scope_id']} ${a['allocation_usd']}" for a in rec.allocations) + ".")
    if any(k in q for k in ("evidence", "source", "proof", "confidence", "uncertain", "missing")):
        miss = [f"{p.ad_id}@{p.scope_id}: {p.sec_status}" for p in r.pairs.values() if p.sec_status != "confirmed" or p.outcome_status != "confirmed"]
        ans.append(f"{len(rec.evidence)} evidence records back this plan. " + (f"Not settled at the cutoff: {', '.join(miss)}. These could change the plan once reports settle." if miss else "All funded evidence is settled at the cutoff."))
    if any(k in q for k in ("creative", "copy", "video", "image", "test")):
        ans.append("Creative: " + (" | ".join(f"{c['ad_variant_id']} {c['element']} at {c['reference']}" for c in rec.creative) or "no creative change recommended.")
                   + (" Tests: " + "; ".join(c["status"] for c in rec.comparisons) if rec.comparisons else ""))
    if not ans:
        ans.append(rec.rationale)
    return {"answer": " ".join(ans), "model_used": None, "basis": "deterministic retrieval from the computed plan"}


def rec_region(scope_id: str) -> str:
    s = ds().scope(scope_id) or {}
    return s.get("region") or scope_id


class SimBody(BaseModel):
    case_id: str
    budget_usd: float
    min_outcomes: Optional[int] = None


@app.post("/api/simulate")
def simulate(body: SimBody):
    r = get_run(body.case_id)
    req = {**r.request, "budget_usd": body.budget_usd}
    rules = copy.copy(r.rules)
    if body.min_outcomes is not None:
        rules.min_outcomes = body.min_outcomes
    plan = optimize(req, rules, r.pairs)
    return {"budget_usd": body.budget_usd, "unallocated": plan.unallocated, "mode": plan.mode,
            "allocations": [a.__dict__ for a in plan.allocations],
            "excluded": {f"{k[0]}|{k[1]}": v for k, v in plan.excluded.items()},
            "ranking": [{"ad_id": a, "scope_id": s, "efficiency": e} for a, s, e in plan.ranking]}


@app.get("/api/campaigns")
def campaigns():
    d = ds()
    out = []
    for cid, b in sorted(d.briefs.items()):
        ads = d.campaign_ads(cid)
        reqs = d.requests[d.requests["campaign_id"] == cid]
        out.append({"campaign_id": cid, "title": b["title"], "total_budget_usd": b["total_budget_usd"],
                    "testing_allowance_usd": b["testing_allowance_usd"], "ads": int(len(ads)),
                    "own_ads": int((ads["ad_source"] == "campaign").sum()), "requests": int(len(reqs))})
    return out


@app.get("/api/campaigns/{campaign_id}")
def campaign(campaign_id: str):
    d = ds()
    b = d.brief(campaign_id)
    if not b:
        raise HTTPException(404, "unknown campaign")
    ads = d.campaign_ads(campaign_id)
    return {"brief": b, "ads": [{k: (None if v != v else v) for k, v in row.items()} for row in ads.to_dict("records")]}


@app.get("/api/ads/{ad_id}")
def ad(ad_id: str, ocr: bool = False, at_ms: Optional[int] = None):
    from .creative import CreativeAgent
    info = CreativeAgent(ds()).inspect_ad(ad_id, ocr=ocr, at_ms=at_ms)
    if not info.get("found"):
        raise HTTPException(404, "unknown ad")
    return info


@app.get("/api/ads/{ad_id}/segments")
def ad_segments(ad_id: str, case_id: str):
    from .creative import CreativeAgent
    r = get_run(case_id)
    dids = [f.delivery_id for p in r.pairs.values() if p.ad_id == ad_id for f in p.deliveries]
    segs = CreativeAgent(ds()).segments_for_deliveries(dids, str(r.request["as_of"]))
    return {"ad_id": ad_id, "case_id": case_id, "segments": segs}


@app.get("/api/media")
def media(path: str):
    p = ds().media_file(path)
    if p is None or ds().root.resolve() not in p.resolve().parents:
        raise HTTPException(404, "media not found")
    return FileResponse(p)


@app.get("/api/analytics")
def analytics():
    with _lock:
        runs = list(_runs.values())
    by_obj: dict[str, dict] = {}
    by_camp: dict[str, dict] = {}
    for r in runs:
        req = r.request
        alloc = sum(a["allocation_usd"] for a in r.rec.allocations)
        for key, tab in ((req["objective"], by_obj), (req["campaign_id"], by_camp)):
            t = tab.setdefault(key, {"cases": 0, "budget": 0.0, "allocated": 0.0, "held": 0, "tests": 0})
            t["cases"] += 1
            t["budget"] += float(req["budget_usd"])
            t["allocated"] += alloc
            t["held"] += 0 if r.rec.allocations else 1
            t["tests"] += sum(1 for c in r.rec.comparisons if c["status"] == "proposed")
    d = ds()
    for cid, v in by_camp.items():
        v["title"] = (d.brief(cid) or {}).get("title") or cid
    tb = sum(v["budget"] for v in by_obj.values())
    ta = sum(v["allocated"] for v in by_obj.values())
    return {"cases_planned": len(runs), "total_budget": tb, "total_allocated": ta, "total_unallocated": tb - ta,
            "by_objective": by_obj, "by_campaign": by_camp,
            "held_cases": sum(v["held"] for v in by_obj.values())}


@app.get("/api/evaluation")
def evaluation():
    with _lock:
        runs = [_runs[c] for c in ds().request_ids() if c in _runs]
    ev = evaluate_runs(ds(), runs)
    samples = [run_case(ds(), ds().get_request(c)) for c in ds().sample_requests["case_id"]]
    return {**ev, "sample_regression": score_against_samples(ds(), samples), "partial": len(runs) < _state["total"]}


@app.post("/api/generate")
def generate():
    with _lock:
        runs = [_runs[c] for c in ds().request_ids() if c in _runs]
    if len(runs) < len(ds().request_ids()):
        raise HTTPException(409, "agent is still planning all cases; retry shortly")
    n = write_csv([r.rec for r in runs], config.OUTPUT_PATH)
    return {"rows": n, "path": str(config.OUTPUT_PATH), "validation": validate_csv(config.OUTPUT_PATH, ds(), ds().request_ids())}


@app.get("/api/output/download")
def download():
    if not Path(config.OUTPUT_PATH).exists():
        raise HTTPException(404, "output.csv not generated yet")
    return FileResponse(config.OUTPUT_PATH, filename="output.csv", media_type="text/csv")


class SettingsBody(BaseModel):
    provider: str = ""
    model: str = ""
    api_key: str = ""


@app.get("/api/settings")
def get_settings():
    return {"llm": llm.status(), "dataset": str(config.DATASET_DIR), "output_path": str(config.OUTPUT_PATH),
            "tools": {"tesseract": bool(__import__("shutil").which("tesseract")), "ffmpeg": bool(__import__("shutil").which("ffmpeg"))}}


@app.post("/api/settings")
def set_settings(b: SettingsBody):
    config.LLM_PROVIDER = b.provider.lower()
    config.LLM_MODEL = b.model
    llm.provider = config.LLM_PROVIDER
    if b.provider.lower() == "gemini":
        config.GEMINI_API_KEY = b.api_key
    elif b.provider.lower() == "anthropic":
        config.ANTHROPIC_API_KEY = b.api_key
    return {"llm": llm.status(), "note": "Keys are held in memory only and never written to disk."}


_dist = next((p for p in (config.PROJECT_DIR / "dist", config.PROJECT_DIR / "frontend" / "dist") if p.exists()), None)
if _dist is not None:
    app.mount("/", StaticFiles(directory=_dist, html=True), name="ui")
