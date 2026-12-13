"""Recommendation Agent + Evidence and Uncertainty Agent.

Turns evidence (`PairFact`s), the optimizer's `Plan`, the request's explicit rules and the
creative inspection into the eight `output.csv` columns. Every statement is derived from a
retrieved record; each record used is registered in the evidence log with a short claim.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from .budget import Plan, contribution_for, net_value, primary_value
from .constraints import Rules, MONTHS
from .creative import CreativeAgent, seg_range
from .data import Dataset
from .metrics import PairFact, meets, r2

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def d_fmt(iso: Optional[str]) -> str:
    if not iso:
        return "an unknown date"
    y, m, d = (int(x) for x in iso[:10].split("-"))
    return f"{MON[m - 1]} {d}"


def money(x: float) -> str:
    return f"${x:,.0f}" if abs(x - round(x)) < 0.005 else f"${x:,.2f}"


def human(s: str) -> str:
    return s.replace("_", " ")


def metric_label(name: str) -> str:
    s = human(name)
    return s[:1].upper() + s[1:]


def clean(x):
    """JSON-friendly rounding for ints stored as floats."""
    if isinstance(x, float) and x == int(x) and abs(x) < 1e12:
        return int(x)
    return x


class EvidenceLog:
    def __init__(self):
        self._items: list[dict] = []
        self._seen: set[str] = set()

    def add(self, source_id: str, detail: str) -> None:
        key = f"{source_id}|{detail}"
        if key in self._seen:
            return
        self._seen.add(key)
        self._items.append({"source_id": source_id, "detail": detail})

    def items(self) -> list[dict]:
        return list(self._items)

    def ids(self) -> set[str]:
        return {i["source_id"] for i in self._items}


@dataclass
class Recommendation:
    case_id: str
    allocations: list[dict]
    unallocated: float
    decision_metrics: list[dict]
    creative: list[dict]
    comparisons: list[dict]
    evidence: list[dict]
    rationale: str
    trace: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class Recommender:
    def __init__(self, ds: Dataset):
        self.ds = ds
        self.creative = CreativeAgent(ds)

    # ------------------------------------------------------------------ helpers
    def region(self, scope_id: str) -> str:
        s = self.ds.scope(scope_id) or {}
        return s.get("region") or s.get("country") or scope_id

    def objective_phrase(self, req: dict) -> str:
        ev = human(req["success_event"])
        o = req["objective"]
        if o == "net_value":
            return f"Maximize net value from {ev}"
        if o == "max_confirmed_outcomes":
            return f"Maximize confirmed results for {ev}"
        return f"Lower cost per {ev}"

    # ------------------------------------------------------------------ decision metrics
    def decision_metrics(self, req, rules, plan: Plan, pairs: dict, log: EvidenceLog) -> list[dict]:
        op = req.get("secondary_operator") or "<="
        limit = clean(req.get("secondary_limit_pct"))
        out = []
        funded = {(a.ad_id, a.scope_id) for a in plan.allocations}
        order = sorted(pairs.items(), key=lambda kv: (kv[0] not in funded, kv[1].scope_id, kv[1].ad_id))
        for (ad_id, scope_id), p in order:
            if not p.eligible:
                continue
            val, name, unit = primary_value(req, rules, p)
            pstat = "confirmed" if p.outcome_status == "confirmed" and val is not None else (
                "pending" if p.outcome_status in ("pending", "partial_window") and val is None else
                ("partial_window" if p.outcome_status == "partial_window" else "unavailable"))
            if p.outcome_status == "confirmed" and val is None:
                pstat = "unavailable"  # e.g. zero outcomes -> ratio blank, never zero
            entry = {
                "ad_variant_id": ad_id, "scope": {"scope_id": scope_id},
                "spend_usd": clean(round(p.spend, 2)) if p.outcome_status in ("confirmed", "partial_window") else None,
                "qualifying_outcomes": p.outcomes,
                "primary": {"name": name, "unit": unit, "value": clean(val), "status": pstat},
                "secondary": {
                    "name": req["secondary_metric"], "unit": "percent",
                    "value": p.sec_value if p.sec_status in ("confirmed",) else None,
                    "status": p.sec_status, "limit": limit, "operator": op,
                    "meets_limit": p.meets_limit if p.sec_status == "confirmed" else None,
                },
            }
            if p.sec_status == "partial_window":
                entry["secondary"]["value"] = p.sec_value
            if req["objective"] == "net_value":
                c = contribution_for(req, rules, p)
                if c is not None:
                    entry["contribution_per_outcome_usd"] = clean(c)
            if (ad_id, scope_id) in plan.projections:
                entry.update({k: clean(v) for k, v in plan.projections[(ad_id, scope_id)].items()})
            # sensitivity / tolerance
            if p.sec_status == "confirmed" and p.sec_den:
                sens = self.sensitivity(req, rules, p)
                if sens:
                    entry["sensitivity"] = sens
            out.append(entry)
        return out

    def sensitivity(self, req, rules: Rules, p: PairFact) -> Optional[dict]:
        op = req.get("secondary_operator") or "<="
        limit = float(req["secondary_limit_pct"])
        s: dict = {}
        k = rules.stress_extra_failures
        if k:
            if op == "<=":
                n2 = p.sec_num + k
                s["scenario"] = f"{k} additional adverse event(s) in the same reviewed cohort"
            else:
                n2 = max(p.sec_num - k, 0)
                s["scenario"] = f"{k} fewer success(es) with the cohort size held fixed"
            s["numerator"] = n2
            s["denominator"] = p.sec_den
            s["value"] = r2(100.0 * n2 / p.sec_den)
            s["meets_limit"] = meets(n2, p.sec_den, op, limit)
        if rules.wants_tolerance or k:
            if op == "<=":
                s["max_tolerable_events"] = int(math.floor(limit * p.sec_den / 100.0 + 1e-9))
            else:
                s["min_required_successes"] = int(math.ceil(limit * p.sec_den / 100.0 - 1e-9))
        if p.sec_value is not None:
            s["margin_points"] = r2(limit - p.sec_value) if op == "<=" else r2(p.sec_value - limit)
        return s or None

    # ------------------------------------------------------------------ evidence refs
    def register_evidence(self, req, rules, plan, pairs, log: EvidenceLog) -> None:
        ds = self.ds
        as_of = str(req["as_of"])
        log.add(req["case_id"], f"{self.objective_phrase(req)}. The budget is {money(float(req['budget_usd']))} "
                                f"and the evidence cutoff is {d_fmt(as_of)}.")
        brief = ds.brief(req["campaign_id"])
        if brief:
            log.add(req["campaign_id"], f"Campaign brief '{brief['title']}': primary KPI, qualifying outcome and budget rules.")
        by_scope: dict[str, list[PairFact]] = {}
        for p in pairs.values():
            by_scope.setdefault(p.scope_id, []).append(p)
        for scope_id, plist in by_scope.items():
            sc = plist[0].scope
            reg = sc.get("region") or sc.get("country")
            if sc.get("eligible") == 1:
                cap = sc.get("max_spend_usd")
                log.add(scope_id, f"Eligible placement in {reg}. Spend cap {money(cap or 0)}.")
            else:
                log.add(scope_id, f"Ineligible placement in {reg} ({sc.get('audience')}); it cannot receive budget.")
            for p in sorted(plist, key=lambda x: x.ad_id):
                if not p.eligible:
                    continue
                for f in p.deliveries:
                    if f.outcome_report_id:
                        if f.outcome_status == "confirmed":
                            log.add(f.outcome_report_id, f"{reg} qualifying outcome report for {p.ad_id}")
                        else:
                            log.add(f.outcome_report_id, f"{reg} qualifying outcome for {p.ad_id} is pending. Expected {d_fmt(f.outcome_settles_on)}.")
                    if f.sec_report_id:
                        lab = metric_label(req["secondary_metric"])
                        if f.sec_status == "confirmed":
                            log.add(f.sec_report_id, f"{lab} was {f.sec_num} of {f.sec_den} over {f.sec_window_days} days.")
                        elif f.sec_status == "pending":
                            log.add(f.sec_report_id, f"{lab} is pending. Expected {d_fmt(f.sec_settles_on)}.")
                        else:
                            log.add(f.sec_report_id, f"{lab} has no usable denominator at the cutoff.")
                    elif f.outcome_status != "unavailable" or True:
                        pass
                if p.ad_limit_id:
                    cap_txt = []
                    if p.ad_cap_usd is not None:
                        cap_txt.append(f"capped at {money(p.ad_cap_usd)}")
                    if p.ad_capacity_units is not None:
                        cap_txt.append(f"{p.ad_capacity_units} units of capacity left")
                    log.add(p.ad_limit_id, f"{p.ad_id} in {reg} is " + " and ".join(cap_txt) + ".")
        for a in plan.allocations:
            p = pairs[(a.ad_id, a.scope_id)]
            for f in p.deliveries[:1]:
                log.add(f.delivery_id, f"{a.ad_id} ran in {self.region(a.scope_id)} on {d_fmt(f.date)}. "
                                       f"{money(f.spend)} spent, {f.impressions:,} impressions, {f.clicks:,} clicks.")

    # ------------------------------------------------------------------ completed A/B
    def catalog_diff(self, ad_a: Optional[dict], ad_b: Optional[dict]) -> list[str]:
        """What actually differs between two ads according to the catalog (the ground truth)."""
        if not ad_a or not ad_b:
            return []
        diffs = []
        ca, cb = (ad_a.get("ad_copy") or "").strip(), (ad_b.get("ad_copy") or "").strip()
        if ca != cb:
            diffs.append(f"ad copy (\u201c{ca[:60]}\u2026\u201d vs \u201c{cb[:60]}\u2026\u201d)" if ca and cb else
                         "ad copy (present in one arm only)")
        ta, tb = ad_a.get("cta"), ad_b.get("cta")
        if (ta or "") != (tb or ""):
            diffs.append(f"CTA label (\u201c{ta or 'none'}\u201d vs \u201c{tb or 'none'}\u201d)")
        ma, mb = ad_a.get("media_path") or "", ad_b.get("media_path") or ""
        if ma != mb:
            def kind(m):
                return "none" if not m else ("video" if m.lower().endswith((".mp4", ".mov")) else "image")
            if kind(ma) != kind(mb):
                diffs.append(f"attachment ({kind(ma)} vs {kind(mb)})")
            else:
                diffs.append(f"{kind(ma)} asset ({ma.split('/')[-1][:40]} vs {mb.split('/')[-1][:40]})")
        return diffs

    def parse_changes(self, text: str) -> list[str]:
        text = re.sub(r"The caption opens with [\u201c\"].*?[\u201d\"]\.?", "", text or "")
        text = re.sub(r"The button reads [\u201c\"].*?[\u201d\"]\.?", "", text)
        sents = re.split(r"(?<=[\.\!\?])\s+", text)
        out = []
        for s in sents:
            sl = s.lower()
            if sl.startswith("this is the") or "contains the change" in sl or sl.startswith("the ad has no cta") \
                    or sl.startswith("both arms") or "use the ad catalog" in sl:
                continue
            if s.strip():
                out.append(s.strip().rstrip("."))
        return out

    def analyzed_comparisons(self, req, rules, pairs, log: EvidenceLog) -> list[dict]:
        ds = self.ds
        seen: set[str] = set()
        out = []
        delivs = {f.delivery_id: (p, f) for p in pairs.values() for f in p.deliveries}
        as_of = str(req["as_of"])
        for did in delivs:
            ab = ds.ab_for_delivery(did)
            for _, row in ab.iterrows():
                cid = row.comparison_id
                if cid in seen or row.reported_on > as_of:
                    continue
                seen.add(cid)
                arms = ds.ab_comparison(cid)
                arm_rows = []
                for _, a in arms.iterrows():
                    pf = delivs.get(a.delivery_id)
                    if pf is None:
                        f = self._fact_for_delivery(a.delivery_id, req)
                        p = None
                    else:
                        p, f = pf
                    arm_rows.append((a, p, f))
                ads = [ds.ad(f.ad_id) for _, _, f in arm_rows]
                diffs = self.catalog_diff(ads[0], ads[1]) if len(ads) >= 2 else []
                stated = sorted({c for a, _, _ in arm_rows if a.arm_id != "arm_01" for c in self.parse_changes(a.changed_element)})
                note = ""
                if diffs:
                    varied = diffs
                elif stated:
                    varied = stated
                    note = " The two ad IDs are identical in the catalog, so the stated change cannot be verified from the catalog."
                else:
                    varied = ["no difference recorded in the catalog or the comparison record"]
                    note = " The two ad IDs are identical in the catalog and the record names no change."
                txt = (arms.iloc[0].held_fixed or "")
                m = re.search(r"(?:shared|Same) (.+?)(?:\.|$)", txt)
                held = [x.strip() for x in re.split(r",\s*(?:and\s+)?|\s+and\s+", m.group(1))] if m else []
                held = [h for h in held if h]
                parts, arm_ids = [], []
                for a, p, f in arm_rows:
                    arm_ids.append(a.arm_id)
                    parts.append(self._arm_sentence(req, a, f))
                    if f.outcome_report_id:
                        log.add(f.outcome_report_id, f"Arm {a.arm_id} qualifying outcomes for {f.ad_id} in {self.region(f.scope_id)}")
                    if f.sec_report_id and f.sec_status == "confirmed":
                        log.add(f.sec_report_id, f"{metric_label(req['secondary_metric'])} was {f.sec_num} of {f.sec_den} over {f.sec_window_days} days.")
                    elif f.sec_report_id:
                        log.add(f.sec_report_id, f"{metric_label(req['secondary_metric'])} is pending. Expected {d_fmt(f.sec_settles_on)}.")
                log.add(cid, "Completed comparison: " + "; ".join(varied)[:200])
                isolated = len(diffs) == 1
                if isolated:
                    verdict = f"Only one element differs in the catalog ({varied[0]}), so the gap can be credited to it."
                elif len(diffs) > 1:
                    verdict = "More than one element differs, so the result belongs to the whole ad, not to any single element."
                else:
                    verdict = "The record does not isolate a single element." + note
                # winner on the primary metric among arms that meet the limit
                winner = None
                ok = [(f.spend / f.outcome_count, f.ad_id) for a, p, f in arm_rows
                      if f.outcome_status == "confirmed" and f.outcome_count and f.sec_status == "confirmed"
                      and meets(f.sec_num, f.sec_den, req.get("secondary_operator") or "<=", float(req["secondary_limit_pct"]))]
                if ok:
                    winner = min(ok)[1]
                out.append({
                    "status": "analyzed", "comparison_id": cid, "arms": arm_ids, "varied": varied,
                    "held_fixed": held, "finding": " ".join(parts) + " " + verdict,
                    "isolates_single_element": isolated, "winner_ad_id": winner,
                })
        return out

    def _fact_for_delivery(self, delivery_id, req):
        from .metrics import EvidenceBuilder
        d = self.ds.deliveries.loc[delivery_id]
        return EvidenceBuilder(self.ds).delivery_fact(d, req)

    def _arm_sentence(self, req, a, f) -> str:
        parts = [f"{a.arm_id} ({f.ad_id}, {self.region(f.scope_id)}, {money(f.spend)} spend)"]
        if f.outcome_status == "confirmed":
            c = f"{f.outcome_count} qualifying outcomes"
            if f.outcome_count:
                c += f" at {money(round(f.spend / f.outcome_count, 2))} each"
            parts.append(c)
        elif f.outcome_status == "pending":
            parts.append(f"outcomes pending until {d_fmt(f.outcome_settles_on)}")
        else:
            parts.append("no outcome report by the cutoff")
        lim = req.get("secondary_limit_pct")
        op = req.get("secondary_operator") or "<="
        if f.sec_status == "confirmed" and f.sec_den:
            v = r2(100.0 * f.sec_num / f.sec_den)
            ok = meets(f.sec_num, f.sec_den, op, float(lim))
            parts.append(f"{human(req['secondary_metric'])} {v}% ({f.sec_num} of {f.sec_den}), "
                         f"{'meets' if ok else 'misses'} the {op} {clean(lim)}% limit")
        elif f.sec_status == "pending":
            parts.append(f"{human(req['secondary_metric'])} pending until {d_fmt(f.sec_settles_on)}")
        else:
            parts.append(f"{human(req['secondary_metric'])} unavailable")
        return ": ".join([parts[0], ", ".join(parts[1:])]) + "."

    # ------------------------------------------------------------------ proposed test
    def hypothesis(self, req, rules) -> str:
        q = req["question"]
        if rules.draft_question:
            return rules.draft_question.rstrip("?")
        pats = [
            r"tests? whether (.+?)(?:\.|\?|$)",
            r"A/B (?:design|test) for (.+?)(?:\.|\?|,|$)",
            r"test (?:of|for) (.+?)(?:\.|\?|,|$)",
            r"Propose a test that (.+?)(?:\.|\?|$)",
            r"Draft a controlled test of (.+?)(?:\.|\?|,|$)",
            r"sketch the (.+?) test",
            r"experiment[^.]*?(?:testing|test of) (.+?)(?:\.|\?|,|$)",
            r"Design a (?:comparison|test) (?:that )?(.+?)(?:\.|\?|$)",
        ]
        for pt in pats:
            m = re.search(pt, q, re.I)
            if m and "only if" not in m.group(1).lower():
                h = re.split(r"\s+(?:and|then)\s+(?:tell|give|find|state|say|explain|specify|calculate|show)\b|,\s", m.group(1).strip())[0]
                return h.strip()
        return "one creative change chosen from the inspected creative"

    def test_feasibility(self, req, rules, plan: Plan, pairs) -> dict:
        """Cost, budget and timing of a proposed two-arm test (only fields the request supports)."""
        res: dict = {}
        per_arm = rules.test_media_per_arm
        fee = rules.test_setup_fee
        slot_start = None
        recipients_needed = per_day = available_per_arm = review_days = None
        # scan effective limit text for signed test terms
        for p in pairs.values():
            txt = p.ad_limit_reason or ""
            m = re.search(r"media floor is \$([\d\.]+) for each arm", txt)
            if m:
                per_arm = float(m.group(1))
            m = re.search(r"(?:readout )?(?:experiment )?(?:readout )?setup is \$([\d\.]+) once", txt)
            if m:
                fee = float(m.group(1))
            m = re.search(r"test slot is (%s) (\d{1,2})" % "|".join(k.capitalize() for k in MONTHS), txt)
            if m:
                slot_start = (m.group(1), int(m.group(2)))
            m = re.search(r"Each arm must book (\d+) distinct", txt)
            if m:
                recipients_needed = int(m.group(1))
            m = re.search(r"with (\d+) available per arm", txt)
            if m:
                available_per_arm = int(m.group(1))
            m = re.search(r"(\d+) assigned per arm per day", txt)
            if m:
                per_day = int(m.group(1))
            m = re.search(r"Allow (\w+) days? after delivery", txt)
            if m:
                words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
                review_days = words.get(m.group(1).lower(), int(m.group(1)) if m.group(1).isdigit() else None)
        if per_arm is None:
            return res
        cost = 2 * per_arm + (fee or 0.0)
        avail = plan.unallocated
        res["estimated_cost_usd"] = clean(round(cost, 2))
        res["arm_cost_usd"] = clean(round(per_arm, 2))
        if fee:
            res["one_time_fee_usd"] = clean(fee)
        res["available_for_test_usd"] = clean(avail)
        res["fits_budget"] = bool(cost <= avail + 1e-9)
        if not res["fits_budget"]:
            res["shortfall_usd"] = clean(round(cost - avail, 2))
        res["max_affordable_per_arm_usd"] = clean(round(max(avail - (fee or 0.0), 0) / 2, 2))
        if recipients_needed and per_day and slot_start:
            y = int(str(req["as_of"])[:4])
            start = date(y, MONTHS[slot_start[0].lower()], slot_start[1])
            delivery_days = math.ceil(recipients_needed / per_day)
            result_day = start + timedelta(days=delivery_days + (review_days or 0))
            res["delivery_days"] = delivery_days
            res["review_days"] = review_days
            res["result_date"] = result_day.isoformat()
            res["sample_per_arm"] = recipients_needed
            if available_per_arm is not None:
                res["audience_sufficient"] = available_per_arm >= recipients_needed
            dl = self._deadline_date(req, rules)
            if dl:
                res["fits_deadline"] = result_day <= dl and res.get("audience_sufficient", True)
        else:
            dl = self._deadline_date(req, rules)
            if dl and rules.result_deadline_text:
                res["deadline"] = dl.isoformat()
        return res

    def _deadline_date(self, req, rules) -> Optional[date]:
        t = rules.result_deadline_text
        if not t:
            return None
        mon, day = t.split()
        try:
            return date(int(str(req["as_of"])[:4]), MONTHS[mon.lower()], int(day))
        except Exception:
            return None

    def proposed_comparison(self, req, rules, plan, pairs, base_pair: Optional[PairFact], seg_info) -> dict:
        hyp = self.hypothesis(req, rules)
        ad = base_pair.ad_id if base_pair else "the funded ad"
        reg = self.region(base_pair.scope_id) if base_pair else "the approved"
        sc = base_pair.scope if base_pair else {}
        chan = (sc.get("channel") or "").replace("_", " ").title()
        plat = sc.get("platform") or ""
        if plat and chan.lower().startswith(plat.lower()):
            plat = ""
        aud = " ".join(x for x in [sc.get("region"), sc.get("os"), plat, chan] if x)
        op = req.get("secondary_operator") or "<="
        lim = clean(req["secondary_limit_pct"])
        pm = {"cost_per_outcome": f"cost per {human(req['success_event'])}",
              "max_confirmed_outcomes": f"confirmed {human(req['success_event'])} volume",
              "net_value": "net contribution"}[req["objective"]]
        better = "lowers" if req["objective"] != "max_confirmed_outcomes" else "raises"
        if req["objective"] == "net_value":
            better = "raises"
        varied = ["opening shot"] if seg_info else [hyp]
        arm_b = f"{ad} with the opening moved to {seg_info['range']}" if seg_info else f"{ad} with: {hyp}"
        held = ["audience", "placement", "offer", "CTA", "delivery dates", "spend per arm"]
        if aud:
            held.insert(0, f"{aud} audience")
        sec_ok = "stays at or below" if op == "<=" else "stays at or above"
        rule = (f"Split the eligible audience at random. Switch to arm B if it {better} {pm} and "
                f"{human(req['secondary_metric'])} {sec_ok} {lim}% after both arms settle. Otherwise keep arm A.")
        out = {"status": "proposed", "comparison_id": None,
               "arms": [f"A: current {ad}", f"B: {arm_b}"],
               "varied": varied, "held_fixed": held, "decision_rule": rule}
        out.update(self.test_feasibility(req, rules, plan, pairs))
        return out

    # ------------------------------------------------------------------ creative
    def creative_recs(self, req, rules, plan, pairs, log: EvidenceLog):
        recs: list[dict] = []
        seg_info = None
        as_of = str(req["as_of"])
        funded_pairs = [pairs[(a.ad_id, a.scope_id)] for a in plan.allocations]
        # candidate base pair: funded first, else best eligible with outcomes
        base = funded_pairs[0] if funded_pairs else None
        if base is None:
            cands = [p for p in pairs.values() if p.eligible and p.outcomes]
            if cands:
                base = max(cands, key=lambda p: (p.outcomes / p.spend if p.spend else 0))
        # conditional test ("only if settled count of zero")
        cond_block = False
        if rules.conditional_test_ad:
            tgt = [p for p in pairs.values() if p.ad_id == rules.conditional_test_ad]
            zero = any(p.outcome_status == "confirmed" and p.outcomes == 0 for p in tgt)
            cond_block = not zero
            if tgt:
                base = tgt[0]
        want_creative = (rules.wants_ab_design or rules.test_requested or rules.draft_question or rules.wants_timestamp
                         or rules.wants_creative_brief) and not cond_block and not (rules.mentions_peer and not rules.wants_ab_design and not rules.test_media_per_arm)
        # peer idea
        peer_note = None
        if rules.mentions_peer and rules.reference_deliveries:
            peer_note = self.assess_references(req, rules, pairs, log)
        # video segment analysis for the base ad
        if base is not None and (rules.wants_timestamp or want_creative):
            ad_info = self.ds.ad(base.ad_id) or {}
            if str(ad_info.get("media_path") or "").lower().endswith((".mp4", ".mov")):
                dids = [f.delivery_id for p in pairs.values() if p.ad_id == base.ad_id for f in p.deliveries]
                segs = self.creative.segments_for_deliveries(dids, as_of)
                pair = self.creative.best_late_segment(segs)
                if pair:
                    opening, best = pair
                    seg_info = {"range": best["range"], "segment": best, "opening": opening}
                    log.add(best["segment_report_id"],
                            f"{best['range']} in {best['delivery_id']}: {best['playbacks_at_start']} playbacks at start, "
                            f"{best['cta_clicks']} CTA clicks ({best['cta_per_100']} per 100).")
                    log.add(opening["segment_report_id"],
                            f"Opening {opening['range']} in {opening['delivery_id']}: {opening['playbacks_at_start']} starts, "
                            f"{opening['cta_clicks']} CTA clicks ({opening['cta_per_100']} per 100).")
                    path = self.ds.media_file(ad_info.get("media_path"))
                    frame_text = None
                    if path:
                        insp = self.creative.inspect_ad(base.ad_id, ocr=True, at_ms=best["start_ms"] + 200)
                        raw = (insp.get("frame_ocr") or {}).get("text") or ""
                        words = re.findall(r"[A-Za-z]{4,}", raw)
                        frame_text = raw if len(words) >= 2 and sum(c.isalpha() or c == " " for c in raw) / max(len(raw), 1) > 0.8 else None
                    recs.append({
                        "ad_variant_id": base.ad_id, "element": "video opening",
                        "reference": best["range"],
                        "proposed_change": f"Open on the shot at {best['range']}" + (f" (on-screen text read from the frame: “{frame_text[:80]}”)" if frame_text else "") + ".",
                        "reason": (f"That segment drew {best['cta_clicks']} CTA clicks from {best['playbacks_at_start']} playbacks at its start "
                                   f"({best['cta_per_100']} per 100) versus {opening['cta_per_100']} per 100 in the opening {opening['range']}. "
                                   "Test it up front; engagement alone does not prove more qualifying outcomes."),
                        "source_id": best["segment_report_id"],
                    })
        if want_creative and base is not None and not recs:
            ad = self.ds.ad(base.ad_id) or {}
            copy = (ad.get("ad_copy") or "").strip()
            hyp = self.hypothesis(req, rules)
            line = None
            if copy:
                pieces = [x.strip() for x in re.split(r"(?<=[\.\!\?])\s+|\n+", copy) if x.strip()]
                kw = {w for w in re.findall(r"[a-z]{5,}", hyp.lower())}
                scored = sorted(pieces, key=lambda x: -len(kw & set(re.findall(r"[a-z]{5,}", x.lower()))))
                line = (scored[0] if scored and kw & set(re.findall(r"[a-z]{5,}", scored[0].lower())) else pieces[0])[:160]
            recs.append({
                "ad_variant_id": base.ad_id,
                "element": "copy" if copy else "creative",
                "reference": (line or "no copy on file for this ad"),
                "proposed_change": f"Test one change only: {hyp}.",
                "reason": "The comparison isolates a single element so a result can be credited to it. "
                          "Base allocation stays on the evidence already settled at the cutoff.",
                "source_id": base.ad_id,
            })
            if line:
                log.add(base.ad_id, f"Current copy: “{line}”. CTA: {ad.get('cta') or 'none'}.")
        if peer_note and peer_note.get("idea"):
            recs.append(peer_note["idea"])
        return recs, seg_info, base, cond_block, peer_note

    # ------------------------------------------------------------------ peer / reference assessment
    def assess_references(self, req, rules, pairs, log: EvidenceLog) -> dict:
        ds = self.ds
        notes = []
        idea = None
        for did in rules.reference_deliveries:
            d = ds.delivery(did)
            if not d:
                log.add(did, "Referenced delivery not found in the delivery report.")
                notes.append(f"{did} is not in the delivery report")
                continue
            ad = ds.ad(d["ad_id"]) or {}
            sc = ds.scope(d["scope_id"]) or {}
            outs = ds.outcome_reports(did)
            outs = outs[outs["reported_on"] <= str(req["as_of"])]
            events = sorted(set(outs["event"]))
            has_goal = req["success_event"] in events
            case_scope_ids = {p.scope_id for p in pairs.values()}
            same_audience = d["scope_id"] in case_scope_ids
            is_peer = ad.get("ad_source") == "peer"
            defs = [x for x in outs["measurement_definition"].dropna().tolist()]
            reasons = []
            if not has_goal:
                reasons.append(f"it reports {', '.join(human(e) for e in events) or 'no outcome data'}, not {human(req['success_event'])}")
            if is_peer:
                reasons.append(f"it is a peer ad ({ad.get('brand')}) with a different audience/offer ({sc.get('audience')})")
            if sc.get("eligible") == 0:
                reasons.append("its scope is ineligible for this client")
            elif not same_audience and not is_peer:
                reasons.append("its scope is not one of this request's approved placements")
            if not reasons:
                reasons.append("goal, audience and window were not shown to match")
            log.add(did, f"Reference extract: {d['ad_id']} in {sc.get('region')} on {d['delivery_date']}; "
                         f"{money(d['spend_usd'])} spent, {d['clicks']:,} clicks; reports " + (", ".join(human(e) for e in events) or "no events") + ".")
            for _, o in outs.iterrows():
                if o.report_id and o.stage in ("funnel", "outcome"):
                    log.add(o.report_id, f"{human(o.event)} {clean(o['count'])} for {did}" + (f" ({o.measurement_definition[:90]})" if isinstance(o.measurement_definition, str) else ""))
            usable = has_goal and (same_audience) and not is_peer
            notes.append({"delivery_id": did, "usable_as_benchmark": usable, "reasons": reasons})
            if is_peer and ad.get("ad_copy"):
                line = str(ad["ad_copy"]).split("\n")[0][:140]
                idea = {
                    "ad_variant_id": None, "element": "copy angle from peer creative",
                    "reference": line,
                    "proposed_change": "Borrow only the angle that the client can honestly offer, and test it against the current copy; do not copy offers or claims the client cannot match.",
                    "reason": f"Peer ad {d['ad_id']} ({ad.get('brand')}) ran a different offer and audience, so its results are an idea source, not a benchmark.",
                    "source_id": d["ad_id"],
                }
                log.add(d["ad_id"], f"Peer copy: “{line}”.")
        return {"notes": notes, "idea": idea}

    # ------------------------------------------------------------------ rationale
    def rationale(self, req, rules, plan: Plan, pairs, comps, peer_note, cond_block, seg_info) -> str:
        sents: list[str] = []
        op = req.get("secondary_operator") or "<="
        lim = clean(req["secondary_limit_pct"])
        sm = human(req["secondary_metric"])
        if not plan.allocations:
            reasons = {}
            for k, why in plan.excluded.items():
                reasons.setdefault(why, []).append(f"{k[0]} in {self.region(k[1])}")
            top = "; ".join(f"{', '.join(v[:2])} ({w})" for w, v in list(reasons.items())[:3])
            if float(req["budget_usd"]) <= 0:
                sents.append("No budget remains to allocate, so nothing is funded; the analysis below is for a future decision.")
            else:
                sents.append(f"Hold the {money(float(req['budget_usd']))}: no eligible placement clears the {sm} limit ({op} {lim}%) on settled evidence"
                             + (f" - {top}." if top else "."))
        else:
            for a in plan.allocations:
                p = pairs[(a.ad_id, a.scope_id)]
                pv, name, _ = primary_value(req, rules, p)
                if req["objective"] == "net_value":
                    prim = f"${pv:,.0f} net on {p.outcomes} outcomes" if pv is not None else "net value"
                elif req["objective"] == "max_confirmed_outcomes":
                    prim = f"{p.outcomes} confirmed outcomes on {money(p.spend)}"
                else:
                    prim = f"{money(pv)} per outcome ({p.outcomes} on {money(p.spend)})"
                sents.append(f"Fund {a.ad_id} in {self.region(a.scope_id)} with {money(a.amount)}: {prim}, "
                             f"{sm} {p.sec_value}% ({p.sec_num} of {p.sec_den}) meets {op} {lim}%.")
            if plan.mode == "single_block":
                sents.append("Only one complete signed block is booked; partial blocks are not allowed.")
            if plan.mode == "full_budget_alternative":
                pr = plan.projections.get((plan.allocations[0].ad_id, plan.allocations[0].scope_id), {})
                sents.append(f"Projected {pr.get('projected_outcomes')} whole outcomes and {money(pr.get('projected_net_value', 0))} net after incentives and the reservation price.")
        # most informative exclusions
        notable = [(k, w) for k, w in plan.excluded.items() if w in ("fails secondary limit",) or w.startswith("secondary metric") or w.startswith("only ") or w.startswith("outcome evidence")]
        shown = 0
        for (ad_id, sid), why in notable:
            p = pairs[(ad_id, sid)]
            if shown >= 2:
                break
            if why == "fails secondary limit":
                sents.append(f"{ad_id} in {self.region(sid)} misses the limit at {p.sec_value}% ({p.sec_num} of {p.sec_den}).")
            elif why.startswith("secondary metric pending"):
                f = next((f for f in p.deliveries if f.sec_settles_on), None)
                sents.append(f"{ad_id} in {self.region(sid)} is excluded: the {sm} report is still pending" + (f" until {d_fmt(f.sec_settles_on)}." if f else "."))
            elif why.startswith("secondary metric"):
                sents.append(f"{ad_id} in {self.region(sid)} is excluded: {sm} is {p.sec_status} at the cutoff.")
            else:
                sents.append(f"{ad_id} in {self.region(sid)} is excluded: {why}.")
            shown += 1
        if plan.unallocated > 0:
            capped = [k for k, v in plan.headroom.items() if v > 0]
            if plan.allocations:
                sents.append(f"{money(plan.unallocated)} stays unallocated because no other qualified placement has spend room; it is not forced into unsupported spend.")
            else:
                sents.append("Nothing is forced into unsupported spend.")
        if plan.shared_cap_used:
            for sc in plan.shared_cap_used:
                sents.append(f"The shared cap on {' and '.join(sc['ads'])} in force on {d_fmt(req['as_of'])} is {money(sc['cap'])} (effective {d_fmt(sc['effective'])}).")
        if cond_block:
            sents.append(f"No follow-up test for {rules.conditional_test_ad}: the condition (settled count of zero) is not met.")
        for c in comps:
            if c["status"] == "analyzed":
                sents.append("The completed comparison " + c["comparison_id"] + (" isolates one element." if c.get("isolates_single_element") else " changed more than one element, so credit the whole ad."))
            elif c["status"] == "proposed":
                if "fits_budget" in c:
                    sents.append(f"The test costs {money(c['estimated_cost_usd'])} against {money(c['available_for_test_usd'])} left after rollout, so it {'fits' if c['fits_budget'] else 'does not fit'}."
                                 + (f" Result by {d_fmt(c['result_date'])}" + (" meets the deadline." if c.get('fits_deadline') else " misses the deadline.") if 'result_date' in c else ""))
                else:
                    sents.append("Proposed test is a plan for later; today's allocation uses only evidence available by the cutoff.")
        if peer_note:
            for n in peer_note.get("notes", []):
                if isinstance(n, dict):
                    sents.append(f"{n['delivery_id']} is {'a usable' if n['usable_as_benchmark'] else 'not a usable'} benchmark: {n['reasons'][0]}.")
        if seg_info:
            sents.append(f"Segment {seg_info['range']} drew {seg_info['segment']['cta_per_100']} CTA clicks per 100 playbacks versus {seg_info['opening']['cta_per_100']} in the opening; test it as the opener.")
        return " ".join(sents)

    # ------------------------------------------------------------------ main entry
    def breakdown_note(self, req, pairs) -> Optional[str]:
        """Which delivery breakdown changes the answer (scope / market / placement)."""
        by_ad: dict[str, list[PairFact]] = {}
        for p in pairs.values():
            if p.eligible and p.outcomes:
                by_ad.setdefault(p.ad_id, []).append(p)
        bits = []
        for ad_id, plist in by_ad.items():
            if len(plist) < 2:
                continue
            res = [(self.region(p.scope_id), p.meets_limit, p.sec_status, p.cost_per_outcome) for p in plist]
            if len({(r[1], r[2]) for r in res}) > 1:
                bits.append(f"{ad_id} " + ", ".join(
                    f"{'passes' if m else 'fails' if m is False else sec} in {reg}" for reg, m, sec, _ in res))
        pooled_cpo = {}
        for ad_id, plist in by_ad.items():
            sp = sum(p.spend for p in plist)
            oc = sum(p.outcomes for p in plist)
            if oc:
                pooled_cpo[ad_id] = sp / oc
        if bits:
            return "The market/placement breakdown changes the answer: " + "; ".join(bits[:3]) + ". Pooled totals would hide this."
        if len(pooled_cpo) > 1:
            return "Results are judged per ad and placement, because pooled ad totals can hide scope-level differences."
        return None

    def recommend(self, req: dict, rules: Rules, plan: Plan, pairs: dict) -> Recommendation:
        log = EvidenceLog()
        self.register_evidence(req, rules, plan, pairs, log)
        creative, seg_info, base, cond_block, peer_note = self.creative_recs(req, rules, plan, pairs, log)
        comps = self.analyzed_comparisons(req, rules, pairs, log)
        # keep / adopt the winning treatment when a completed test isolates one element
        for c in comps:
            if c["status"] == "analyzed" and c.get("winner_ad_id") and c.get("isolates_single_element"):
                ad = self.ds.ad(c["winner_ad_id"]) or {}
                line = (ad.get("ad_copy") or "").split("\n")[0][:140]
                creative.append({
                    "ad_variant_id": c["winner_ad_id"], "element": c["varied"][0].split(" (")[0],
                    "reference": line or c["varied"][0],
                    "proposed_change": "Keep the winning version; the completed comparison isolates this element and it met the secondary limit.",
                    "reason": c["finding"][:240], "source_id": c["comparison_id"],
                })
        explicit_test = (rules.wants_ab_design or bool(rules.draft_question) or rules.test_media_per_arm is not None
                         or (rules.test_requested and not rules.mentions_peer) or bool(seg_info and rules.wants_timestamp))
        wants_prop = explicit_test and not cond_block
        if wants_prop and base is not None:
            comps.append(self.proposed_comparison(req, rules, plan, pairs, base, seg_info))
        dm = self.decision_metrics(req, rules, plan, pairs, log)
        rat = self.rationale(req, rules, plan, pairs, comps, peer_note, cond_block, seg_info)
        if "breakdown" in req["question"].lower() or "city name alone" in req["question"].lower():
            bn = self.breakdown_note(req, pairs)
            if bn:
                rat += " " + bn
        alloc = [{"ad_variant_id": a.ad_id, "scope": {"scope_id": a.scope_id}, "allocation_usd": a.amount} for a in plan.allocations]
        for c in comps:
            c.pop("winner_ad_id", None)
        return Recommendation(
            case_id=req["case_id"], allocations=alloc, unallocated=clean(plan.unallocated),
            decision_metrics=dm, creative=creative, comparisons=comps, evidence=log.items(),
            rationale=rat, trace=[],
            meta={"mode": plan.mode, "excluded": {f"{k[0]}|{k[1]}": v for k, v in plan.excluded.items()},
                  "peer_assessment": peer_note.get("notes") if peer_note else None},
        )
