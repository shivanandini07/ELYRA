import csv
import json

import pytest

from elyra.budget import optimize
from elyra.constraints import effective_value, parse_rules
from elyra.evaluation import evaluate_runs, score_against_samples, validate_csv
from elyra.metrics import EvidenceBuilder, is_authoritative, meets
from elyra.output import COLUMNS, write_csv
from elyra.pipeline import run_all, run_case


# ---- metric unit tests -----------------------------------------------------------
def test_meets_is_exact_at_the_boundary():
    assert meets(1, 10, "<=", 10.0) is True
    assert meets(11, 100, "<=", 10.0) is False
    assert meets(92, 100, ">=", 92.0) is True
    assert meets(91, 100, ">=", 92.0) is False


def test_zero_denominator_is_unknown_not_zero():
    assert meets(0, 0, "<=", 10.0) is None


def test_placeholder_reports_are_not_authoritative():
    assert not is_authoritative("Dashboard placeholder. The signed report controls the decision.")
    assert is_authoritative("Signed qualifying outcome report")


# ---- constraint parsing -------------------------------------------------------------
def test_parse_min_outcomes_and_shared_cap():
    q = ("Require at least 9 confirmed outcomes before funding an unproven option. The shared cap covers ad_135 and ad_136 together. "
         "The shared cap published and effective on 2026-09-29 was $133. The shared cap published and effective on 2026-10-05 is $110.")
    r = parse_rules(q, "2026-10-06")
    assert r.min_outcomes == 9
    assert r.shared_caps[0]["ads"] == ["ad_135", "ad_136"]
    assert effective_value(r.shared_caps[0]["terms"], "2026-10-01") == ("2026-09-29", 133.0)
    assert effective_value(r.shared_caps[0]["terms"], "2026-10-06") == ("2026-10-05", 110.0)


def test_parse_test_price():
    r = parse_rules("A useful comparison requires at least $20 of media per arm plus a one-time $6 setup fee.", "2026-01-10")
    assert (r.test_media_per_arm, r.test_setup_fee) == (20.0, 6.0)


# ---- retrieval + decisions (needs dataset) -----------------------------------------
def test_regression_against_37_sample_plans(ds):
    runs = run_all(ds, list(ds.sample_requests["case_id"]))
    res = score_against_samples(ds, runs)
    assert res["allocation_matches"] == res["cases"] == 37, res["mismatched"]


def test_no_reports_after_cutoff_are_used(ds):
    req = ds.get_request(ds.request_ids()[0])
    for p in EvidenceBuilder(ds).pair_facts(req).values():
        for f in p.deliveries:
            assert f.date <= str(req["as_of"])
            if f.outcome_reported_on:
                assert f.outcome_reported_on <= str(req["as_of"])


def test_never_funds_pending_failing_or_ineligible(ds):
    for cid in ds.request_ids()[:120]:
        req = ds.get_request(cid)
        pairs = EvidenceBuilder(ds).pair_facts(req)
        plan = optimize(req, parse_rules(req["question"], str(req["as_of"])), pairs)
        for a in plan.allocations:
            p = pairs[(a.ad_id, a.scope_id)]
            assert p.eligible and p.outcome_status == "confirmed" and p.meets_limit is True


def test_budget_and_caps_hold_for_every_request(ds):
    runs = run_all(ds)
    ev = evaluate_runs(ds, runs)
    assert ev["passed"], ev["failures"][:3]


def test_output_csv_contract(ds, tmp_path):
    runs = run_all(ds, ds.request_ids()[:25])
    out = tmp_path / "output.csv"
    write_csv([r.rec for r in runs], out)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert list(rows[0].keys()) == COLUMNS
    for r in rows:
        for c in COLUMNS:
            if c.endswith("_json"):
                assert isinstance(json.loads(r[c]), list)
    assert validate_csv(out, ds, ds.request_ids()[:25])["valid"]


def test_deterministic_rerun(ds):
    a = run_case(ds, ds.get_request(ds.request_ids()[5])).rec.allocations
    b = run_case(ds, ds.get_request(ds.request_ids()[5])).rec.allocations
    assert a == b


def test_api_smoke(ds):
    from fastapi.testclient import TestClient
    from elyra.api import app
    c = TestClient(app)
    assert c.get("/api/health").json()["ok"]
    cid = ds.request_ids()[0]
    d = c.get(f"/api/requests/{cid}").json()
    assert d["recommendation"]["rationale"]
    assert c.post("/api/ask", json={"case_id": cid, "question": "why was anything excluded?"}).json()["answer"]
    assert c.post("/api/simulate", json={"case_id": cid, "budget_usd": 50}).json()["unallocated"] >= 0
