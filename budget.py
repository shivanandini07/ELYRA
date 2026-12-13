"""Budget Optimization Agent.

Allocation is a bounded linear problem: each eligible (ad, scope) pair that *passes* the
secondary limit on settled evidence has a spend room (scope cap shared across ads, ad
limit, shared multi-ad cap, remaining capacity) and an efficiency on the primary KPI.
Because the only supported return model is "observed outcomes per observed dollar", the
optimal policy is greedy by efficiency. Dollars that no qualified pair can absorb stay
unallocated: we never force-spend and never assume marginal returns beyond a cap.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .constraints import Rules, effective_value
from .metrics import PairFact


@dataclass
class Allocation:
    ad_id: str
    scope_id: str
    amount: int
    reason: str = ""


@dataclass
class Plan:
    allocations: list[Allocation] = field(default_factory=list)
    unallocated: float = 0.0
    ranking: list[tuple[str, str, float]] = field(default_factory=list)  # (ad, scope, efficiency)
    excluded: dict[tuple[str, str], str] = field(default_factory=dict)   # pair -> reason
    headroom: dict[tuple[str, str], float] = field(default_factory=dict)  # room left after plan
    mode: str = "greedy"
    notes: list[str] = field(default_factory=list)
    projections: dict[tuple[str, str], dict] = field(default_factory=dict)
    shared_cap_used: list[dict] = field(default_factory=list)


# ------------------------------------------------------------------ value terms
def contribution_for(req: dict, rules: Rules, p: PairFact) -> Optional[float]:
    """Signed contribution per qualifying outcome (net-value requests), honouring effective dates.

    Priority: signed terms in the effective ad-limit record > dated terms in the request text >
    the request's flat `outcome_value_usd`.
    """
    if p.contribution_usd is not None:
        return p.contribution_usd
    terms = rules.contribution_terms.get(p.ad_id)
    if terms:
        t = effective_value(terms, str(req["as_of"]))
        return t[1] if t else None
    v = req.get("outcome_value_usd")
    return float(v) if v is not None else None


def net_value(req: dict, rules: Rules, p: PairFact) -> Optional[float]:
    if p.outcomes is None:
        return None
    v = contribution_for(req, rules, p)
    if v is None:
        return None
    inc = float(req.get("incentive_cost_usd") or 0.0)
    return p.outcomes * (v - inc) - p.spend


def primary_value(req: dict, rules: Rules, p: PairFact) -> tuple[Optional[float], str, str]:
    obj = req.get("objective")
    if obj == "net_value":
        nv = net_value(req, rules, p)
        return (round(nv, 2) if nv is not None else None), "net_value", "USD"
    if obj == "max_confirmed_outcomes":
        return (float(p.outcomes) if p.outcomes is not None else None), "max_confirmed_outcomes", "count"
    c = p.cost_per_outcome
    return (round(c, 2) if c is not None else None), "cost_per_outcome", "USD"


def efficiency(req: dict, rules: Rules, p: PairFact) -> Optional[float]:
    if p.spend <= 0 or p.outcomes is None:
        return None
    if req.get("objective") == "net_value":
        nv = net_value(req, rules, p)
        return None if nv is None else nv / p.spend
    return p.outcomes / p.spend


# ------------------------------------------------------------------ qualification
def qualification(req: dict, rules: Rules, p: PairFact) -> tuple[bool, str]:
    if not p.eligible:
        return False, "scope not eligible"
    if (p.scope_cap_usd or 0) <= 0:
        return False, "scope spend cap is $0"
    if p.ad_cap_usd is not None and p.ad_cap_usd <= 0:
        return False, "ad limit is $0"
    if p.ad_capacity_units is not None and p.ad_capacity_units <= 0:
        return False, "no remaining capacity"
    if p.outcome_status != "confirmed":
        return False, f"outcome evidence {p.outcome_status}"
    if not p.outcomes:
        return False, "no qualifying outcomes"
    if rules.min_outcomes is not None and p.outcomes < rules.min_outcomes:
        return False, f"only {p.outcomes} confirmed outcomes (< {rules.min_outcomes} required)"
    if p.sec_status != "confirmed" or p.meets_limit is None:
        return False, f"secondary metric {p.sec_status}"
    if not p.meets_limit:
        return False, "fails secondary limit"
    if req.get("objective") == "net_value":
        nv = net_value(req, rules, p)
        if nv is None:
            return False, "no contribution terms in effect at the cutoff"
        if nv <= 0:
            return False, "non-positive net value"
    return True, "qualified"


def _shared_cap_for(req: dict, rules: Rules, ad_id: str) -> Optional[tuple[int, float, str]]:
    for i, sc in enumerate(rules.shared_caps):
        if ad_id in sc["ads"]:
            t = effective_value(sc["terms"], str(req["as_of"]))
            if t:
                return i, t[1], t[0]
    return None


# ------------------------------------------------------------------ optimizer
def optimize(req: dict, rules: Rules, pairs: dict[tuple[str, str], PairFact]) -> Plan:
    if rules.full_budget_alternatives:
        return optimize_full_budget(req, rules, pairs)
    if rules.block_alternatives:
        return optimize_block(req, rules, pairs)
    budget = float(req["budget_usd"])
    plan = Plan(unallocated=budget)
    cands: list[tuple[float, PairFact]] = []
    for key, p in pairs.items():
        ok, why = qualification(req, rules, p)
        if not ok:
            plan.excluded[key] = why
            continue
        eff = efficiency(req, rules, p)
        if eff is None:
            plan.excluded[key] = "no efficiency"
            continue
        cands.append((eff, p))
    cands.sort(key=lambda t: (-t[0], -(t[1].outcomes or 0), t[1].sec_value or 0, t[1].scope_id, t[1].ad_id))
    scope_used: dict[str, float] = {}
    group_used: dict[int, float] = {}
    group_cap: dict[int, tuple[float, str]] = {}
    left = budget
    for eff, p in cands:
        plan.ranking.append((p.ad_id, p.scope_id, eff))
        room = min(p.spend_room, float(p.scope_cap_usd or 0) - scope_used.get(p.scope_id, 0.0), left)
        sc = _shared_cap_for(req, rules, p.ad_id)
        if sc:
            gi, cap, eff_date = sc
            group_cap[gi] = (cap, eff_date)
            room = min(room, cap - group_used.get(gi, 0.0))
        amt = int(math.floor(room + 1e-9))
        if amt > 0:
            plan.allocations.append(Allocation(p.ad_id, p.scope_id, amt))
            scope_used[p.scope_id] = scope_used.get(p.scope_id, 0.0) + amt
            if sc:
                group_used[sc[0]] = group_used.get(sc[0], 0.0) + amt
            left -= amt
    plan.unallocated = round(left, 2)
    for gi, (cap, d) in group_cap.items():
        plan.shared_cap_used.append({"ads": rules.shared_caps[gi]["ads"], "cap": cap, "effective": d,
                                     "used": group_used.get(gi, 0.0)})
    for a in plan.allocations:
        p = pairs[(a.ad_id, a.scope_id)]
        r = min(p.spend_room, float(p.scope_cap_usd or 0) - (scope_used.get(a.scope_id, 0.0) - a.amount)) - a.amount
        plan.headroom[(a.ad_id, a.scope_id)] = max(r, 0.0)
    return plan


def optimize_full_budget(req: dict, rules: Rules, pairs: dict[tuple[str, str], PairFact]) -> Plan:
    """Use at most one reservation priced at the whole budget.

    projected outcomes = floor(budget * outcomes / historical spend);
    net = projected * (contribution - incentive) - budget. Unallocated if nothing is positive.
    """
    budget = float(req["budget_usd"])
    plan = Plan(unallocated=budget, mode="full_budget_alternative")
    inc = float(req.get("incentive_cost_usd") or 0.0)
    best = None
    for key, p in pairs.items():
        base = {**req, "objective": "cost_per_outcome"}
        ok, why = qualification(base, rules, p)
        if not ok:
            plan.excluded[key] = why
            continue
        c = contribution_for(req, rules, p)
        if c is None:
            plan.excluded[key] = "no contribution terms in effect at the cutoff"
            continue
        proj = math.floor(budget * p.outcomes / p.spend + 1e-9)
        net = proj * (c - inc) - budget
        plan.projections[key] = {"projected_outcomes": proj, "contribution": c, "incentive": inc,
                                 "projected_net_value": round(net, 2)}
        plan.ranking.append((p.ad_id, p.scope_id, net))
        if net > 0:
            if best is None or net > best[0]:
                best = (net, p, proj)
        else:
            plan.excluded[key] = "non-positive projected net value"
    plan.ranking.sort(key=lambda t: -t[2])
    if best:
        _, p, proj = best
        cap = min(p.spend_room, float(p.scope_cap_usd or budget))
        amt = int(budget) if cap + 1e-9 >= budget else 0
        if amt:
            plan.allocations.append(Allocation(p.ad_id, p.scope_id, amt, f"projected {proj} outcomes"))
            plan.unallocated = round(budget - amt, 2)
        else:
            plan.notes.append("best alternative cannot absorb the full block under its cap")
    return plan


def optimize_block(req: dict, rules: Rules, pairs: dict[tuple[str, str], PairFact]) -> Plan:
    """At most one complete signed block; no partial blocks."""
    budget = float(req["budget_usd"])
    plan = Plan(unallocated=budget, mode="single_block")
    best = None
    for key, p in pairs.items():
        ok, why = qualification(req, rules, p)
        if not ok:
            plan.excluded[key] = why
            continue
        block = p.ad_cap_usd if p.ad_cap_usd is not None else p.scope_cap_usd
        if not block or block <= 0 or block > budget + 1e-9:
            plan.excluded[key] = "signed block does not fit the budget"
            continue
        block = min(float(block), float(p.scope_cap_usd or block))
        proj = math.floor(block / p.spend * p.outcomes + 1e-9)
        plan.projections[key] = {"block_usd": block, "projected_outcomes": proj}
        plan.ranking.append((p.ad_id, p.scope_id, float(proj)))
        k = (proj, -(p.cost_per_outcome or 1e9))
        if best is None or k > best[0]:
            best = (k, p, block, proj)
    plan.ranking.sort(key=lambda t: -t[2])
    if best:
        _, p, block, proj = best
        plan.allocations.append(Allocation(p.ad_id, p.scope_id, int(block), f"projected {proj} outcomes"))
        plan.unallocated = round(budget - int(block), 2)
    return plan
