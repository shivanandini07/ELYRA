"""Performance Intelligence Agent.

Reconstructs, for one request, what was *knowable at `as_of`* for every (ad, scope)
pair: spend, qualifying outcomes, the secondary-rate numerator/denominator, ad limits and
scope caps. Missing values are never treated as zero and pending reports are never
used as if they had settled.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import pandas as pd

from .data import Dataset, _none

# Reports whose own definition says they must not drive a decision.
NON_AUTHORITATIVE = (
    "dashboard placeholder",
    "provisional browser-session",
)


def is_authoritative(defn: Optional[str]) -> bool:
    if not defn:
        return True
    d = defn.lower()
    return not any(k in d for k in NON_AUTHORITATIVE)


def meets(value_num: int, value_den: int, operator: str, limit_pct: float) -> Optional[bool]:
    """Exact (integer-safe) limit check for rate = num/den*100 against limit_pct."""
    if value_den is None or value_den <= 0 or value_num is None:
        return None
    lhs = value_num * 100.0
    rhs = limit_pct * value_den
    eps = 1e-9
    if operator == "<=":
        return lhs <= rhs + eps
    if operator == ">=":
        return lhs >= rhs - eps
    if operator == "<":
        return lhs < rhs - eps
    if operator == ">":
        return lhs > rhs + eps
    return None


def r2(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    return round(float(x) + 0.0, 2)


@dataclass
class DeliveryFact:
    delivery_id: str
    ad_id: str
    scope_id: str
    date: str
    spend: float
    impressions: int
    clicks: int
    outcome_count: Optional[int] = None
    outcome_status: str = "unavailable"  # confirmed | pending | unavailable
    outcome_report_id: Optional[str] = None
    outcome_settles_on: Optional[str] = None
    outcome_reported_on: Optional[str] = None
    outcome_definition: Optional[str] = None
    sec_num: Optional[int] = None
    sec_den: Optional[int] = None
    sec_status: str = "unavailable"
    sec_report_id: Optional[str] = None
    sec_settles_on: Optional[str] = None
    sec_window_days: Optional[int] = None
    sec_other_metrics: list = field(default_factory=list)


@dataclass
class PairFact:
    """Pooled evidence for one (ad, scope) pair."""

    ad_id: str
    scope_id: str
    deliveries: list[DeliveryFact]
    scope: dict
    spend: float = 0.0              # spend of deliveries with a settled outcome
    outcomes: Optional[int] = None  # pooled settled outcomes
    outcome_status: str = "unavailable"
    sec_num: Optional[int] = None
    sec_den: Optional[int] = None
    sec_status: str = "unavailable"
    sec_value: Optional[float] = None
    meets_limit: Optional[bool] = None
    sec_window_days: Optional[int] = None
    ad_cap_usd: Optional[float] = None       # ad-specific spend limit (None = no ad limit row)
    ad_capacity_units: Optional[int] = None  # remaining outcome capacity
    ad_limit_id: Optional[str] = None
    ad_limit_reason: Optional[str] = None
    contribution_usd: Optional[float] = None  # signed per-outcome contribution found in the effective limit text
    scope_cap_usd: Optional[float] = None
    eligible: bool = False
    all_spend: float = 0.0
    notes: list[str] = field(default_factory=list)

    # derived ------------------------------------------------------------
    @property
    def cost_per_outcome(self) -> Optional[float]:
        if self.outcomes and self.outcomes > 0 and self.spend > 0:
            return self.spend / self.outcomes
        return None

    @property
    def outcomes_per_dollar(self) -> Optional[float]:
        if self.outcomes is not None and self.spend > 0:
            return self.outcomes / self.spend
        return None

    @property
    def spend_room(self) -> float:
        """Maximum additional spend permitted for this ad in this scope (before sharing)."""
        if not self.eligible:
            return 0.0
        room = float(self.scope_cap_usd or 0.0)
        if self.ad_cap_usd is not None:
            room = min(room, float(self.ad_cap_usd))
        if self.ad_capacity_units is not None and self.cost_per_outcome:
            room = min(room, self.ad_capacity_units * self.cost_per_outcome)
        return max(room, 0.0)


class EvidenceBuilder:
    """Builds `PairFact`s for a request at its `as_of` cutoff."""

    def __init__(self, ds: Dataset):
        self.ds = ds

    # ---------------------------------------------------------------- delivery level
    def _pick(self, rep: pd.DataFrame, as_of: str) -> Optional[pd.Series]:
        if rep is None or len(rep) == 0:
            return None
        rep = rep[rep["reported_on"] <= as_of]
        if "measurement_definition" in rep.columns:
            rep = rep[rep["measurement_definition"].map(lambda d: is_authoritative(_none(d)))]
        if len(rep) == 0:
            return None
        rep = rep.sort_values(["reported_on", "report_id"])
        return rep.iloc[-1]

    def delivery_fact(self, d: pd.Series, req: dict) -> DeliveryFact:
        ds = self.ds
        as_of = str(req["as_of"])
        f = DeliveryFact(
            delivery_id=d.delivery_id, ad_id=d.ad_id, scope_id=d.scope_id, date=str(d.delivery_date),
            spend=float(d.spend_usd), impressions=int(d.impressions), clicks=int(d.clicks),
        )
        o = ds.outcome_reports(d.delivery_id)
        o = o[(o["stage"] == "outcome") & (o["event"] == req["success_event"])]
        pick = self._pick(o, as_of)
        if pick is not None:
            f.outcome_report_id = pick.report_id
            f.outcome_reported_on = pick.reported_on
            f.outcome_definition = _none(pick.measurement_definition)
            if _none(pick["count"]) is None:
                f.outcome_status = "pending"
                f.outcome_settles_on = _none(pick.settles_on)
            else:
                f.outcome_status = "confirmed"
                f.outcome_count = int(pick["count"])
        s = ds.secondary_reports(d.delivery_id)
        f.sec_other_metrics = sorted(set(s["metric"])) if len(s) else []
        s = s[s["metric"] == req["secondary_metric"]] if len(s) else s
        pick = self._pick(s, as_of)
        if pick is not None:
            f.sec_report_id = pick.report_id
            f.sec_window_days = int(pick.window_days)
            if _none(pick.numerator) is None:
                f.sec_status = "pending"
                f.sec_settles_on = _none(pick.settles_on)
                f.sec_den = int(pick.denominator) if _none(pick.denominator) is not None else None
            elif int(pick.denominator) == 0:
                f.sec_status = "unavailable"
                f.sec_den = 0
            else:
                f.sec_status = "confirmed"
                f.sec_num = int(pick.numerator)
                f.sec_den = int(pick.denominator)
        return f

    # ---------------------------------------------------------------- ad limits
    def ad_limit(self, scope_id: str, ad_id: str, as_of: str) -> Optional[pd.Series]:
        lim = self.ds.ad_limits(scope_id, ad_id)
        if len(lim) == 0:
            return None
        lim = lim[(lim["effective_on"] <= as_of) & (lim["reported_on"] <= as_of)]
        if len(lim) == 0:
            return None
        lim = lim.sort_values(["effective_on", "reported_on", "limit_id"])
        return lim.iloc[-1]

    # ---------------------------------------------------------------- pair level
    def pair_facts(self, req: dict) -> dict[tuple[str, str], PairFact]:
        ds = self.ds
        op = req.get("secondary_operator") or "<="
        limit = req.get("secondary_limit_pct")
        out: dict[tuple[str, str], PairFact] = {}
        scopes = ds.case_scopes(req["case_id"])
        as_of = str(req["as_of"])
        for _, sc in scopes.iterrows():
            scope = {k: _none(v) for k, v in sc.to_dict().items()}
            deliv = ds.scope_deliveries(sc.scope_id)
            deliv = deliv[deliv["delivery_date"] <= as_of] if len(deliv) else deliv
            by_ad: dict[str, list[DeliveryFact]] = {}
            for _, d in deliv.iterrows():
                by_ad.setdefault(d.ad_id, []).append(self.delivery_fact(d, req))
            for ad_id, facts in by_ad.items():
                p = PairFact(ad_id=ad_id, scope_id=sc.scope_id, deliveries=facts, scope=scope)
                p.eligible = bool(scope.get("eligible") == 1)
                p.scope_cap_usd = scope.get("max_spend_usd")
                p.all_spend = sum(x.spend for x in facts)
                settled = [x for x in facts if x.outcome_status == "confirmed"]
                pend = [x for x in facts if x.outcome_status == "pending"]
                if settled:
                    p.outcome_status = "confirmed" if not pend else "partial_window"
                    p.outcomes = sum(x.outcome_count for x in settled)
                    p.spend = sum(x.spend for x in settled)
                elif pend:
                    p.outcome_status = "pending"
                # secondary: pool only deliveries whose outcome counted
                basis = settled if settled else facts
                sec_ok = [x for x in basis if x.sec_status == "confirmed"]
                sec_pend = [x for x in basis if x.sec_status == "pending"]
                if sec_ok and not sec_pend and len(sec_ok) == len(basis):
                    p.sec_status = "confirmed"
                elif sec_ok:
                    p.sec_status = "partial_window"
                elif sec_pend:
                    p.sec_status = "pending"
                else:
                    p.sec_status = "unavailable"
                if sec_ok:
                    p.sec_num = sum(x.sec_num for x in sec_ok)
                    p.sec_den = sum(x.sec_den for x in sec_ok)
                    p.sec_window_days = sec_ok[0].sec_window_days
                    if p.sec_den > 0:
                        p.sec_value = r2(100.0 * p.sec_num / p.sec_den)
                    if p.sec_status == "confirmed" and limit is not None:
                        p.meets_limit = meets(p.sec_num, p.sec_den, op, float(limit))
                lim = self.ad_limit(sc.scope_id, ad_id, as_of)
                if lim is not None:
                    p.ad_limit_id = lim.limit_id
                    p.ad_limit_reason = lim.reason
                    cm = re.search(r"[Cc]ontribution (?:is |of )?\$(\d+(?:\.\d+)?)", lim.reason or "")
                    if cm and "not approved" not in (lim.reason or "").lower():
                        p.contribution_usd = float(cm.group(1))
                    p.ad_cap_usd = _none(lim.max_spend_usd)
                    cap_units = _none(lim.remaining_capacity)
                    p.ad_capacity_units = int(cap_units) if cap_units is not None else None
                out[(ad_id, sc.scope_id)] = p
        return out
