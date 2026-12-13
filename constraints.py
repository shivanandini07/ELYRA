"""Client Intelligence Agent (part 2): turns the free-text request into explicit, auditable rules.

Only rules that are literally present in the request text are extracted - nothing is invented.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], 1)}


@dataclass
class Rules:
    min_outcomes: Optional[int] = None
    shared_caps: list[dict] = field(default_factory=list)       # {ads:[..], terms:[(date, usd)]}
    contribution_terms: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    full_budget_alternatives: bool = False
    block_alternatives: bool = False
    test_media_per_arm: Optional[float] = None
    test_setup_fee: Optional[float] = None
    test_requested: bool = False
    wants_ab_design: bool = False
    result_deadline_text: Optional[str] = None
    conditional_test_ad: Optional[str] = None                   # "only if ... settled count of zero"
    reference_deliveries: list[str] = field(default_factory=list)
    mentions_peer: bool = False
    stress_extra_failures: Optional[int] = None
    wants_tolerance: bool = False
    draft_question: Optional[str] = None
    wants_creative_brief: bool = False
    wants_timestamp: bool = False
    notes: list[str] = field(default_factory=list)


def _money(s: str) -> float:
    return float(s.replace(",", ""))


def parse_rules(q: str, as_of: str) -> Rules:
    r = Rules()
    ql = q.lower()

    m = re.search(r"at least (\d+) confirmed outcomes", q)
    if m:
        r.min_outcomes = int(m.group(1))

    # shared caps -----------------------------------------------------------------
    m = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", q)
    if m:
        terms = []
        for dm in re.finditer(r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$([\d,\.]+)", q):
            terms.append((dm.group(1), _money(dm.group(2))))
        r.shared_caps.append({"ads": [m.group(1), m.group(2)], "terms": sorted(terms)})

    # contribution terms (net value) ----------------------------------------------
    for dm in re.finditer(
        r"contribution terms published and effective on (\d{4}-\d{2}-\d{2}) (?:are|is|were|was) (.+?)\.(?:\s|$)", q):
        date, body = dm.group(1), dm.group(2)
        for am in re.finditer(r"\$(\d+(?:\.\d+)?)\s+(?:per [a-z ]+ )?for (ad_\d+)", body):
            r.contribution_terms.setdefault(am.group(2), []).append((date, float(am.group(1))))
        for am in re.finditer(r"(ad_\d+)[^$]*?\$(\d+(?:\.\d+)?)", body):
            r.contribution_terms.setdefault(am.group(1), []).append((date, float(am.group(2))))
        # "$22 per qualifying unit for ad_09 and $25 for ad_11"
        for am in re.finditer(r"\$(\d+(?:\.\d+)?)(?: per [a-z ]+?)? for (ad_\d+)", body):
            r.contribution_terms.setdefault(am.group(2), []).append((date, float(am.group(1))))
    for k, v in list(r.contribution_terms.items()):
        r.contribution_terms[k] = sorted(set(v))

    r.full_budget_alternatives = "full-budget alternatives" in ql
    r.block_alternatives = "book at most one complete block" in ql

    # tests -----------------------------------------------------------------------
    m = re.search(r"at least \$([\d,\.]+) of media per arm", q)
    if m:
        r.test_media_per_arm = _money(m.group(1))
    m = re.search(r"one-time \$([\d,\.]+) setup fee", q)
    if m:
        r.test_setup_fee = _money(m.group(1))
    m = re.search(r"\$([\d,\.]+)-per-arm", q)
    if m and r.test_media_per_arm is None:
        r.test_media_per_arm = _money(m.group(1))
    m = re.search(r"\$([\d,\.]+) of media for each arm", q)
    if m and r.test_media_per_arm is None:
        r.test_media_per_arm = _money(m.group(1))
    r.test_requested = bool(re.search(
        r"\ba/b\b|experiment|follow-up (?:creative )?(?:a/b )?test|controlled test|test (?:of|for|whether)|"
        r"propose a test|design a (?:test|comparison)|recommend a (?:text-only )?(?:a/b )?(?:test|comparison)|"
        r"how would you test|clean next test|next test|two-arm|trial|isolate", ql))
    r.wants_ab_design = bool(re.search(
        r"design a|a/b (?:design|test)|controlled test|two-arm|propose one follow-up|recommend a comparison|"
        r"recommend a (?:text-only )?a/b|follow-up a/b|clean next test|next test|how would you test|isolate", ql))
    m = re.search(r"(?:by|before|on) ((?:%s) \d{1,2})" % "|".join(m.capitalize() for m in MONTHS), q)
    if m and ("deadline" in ql or "result" in ql or "settle" in ql):
        r.result_deadline_text = m.group(1)
    m = re.search(r"recommend a follow-up creative test for (ad_\d+) only if the current cohort has a settled count of zero", q, re.I)
    if m:
        r.conditional_test_ad = m.group(1)

    r.reference_deliveries = re.findall(r"\bdelivery_\d+\b", q)
    r.mentions_peer = any(k in ql for k in ("peer", "competitor", "meesho", "dunkin", "benchmark", "reference extract"))

    # sensitivity / tolerance ------------------------------------------------------
    if re.search(r"\b(second|another|one more|additional|one extra)\b.*(failure|return|substitution|uninstall|late|cancel|rejection|reversal|misroute)", ql) \
            or "if one" in ql or "one fewer" in ql or "reversed" in ql or "stress-test" in ql:
        r.stress_extra_failures = 1
    r.wants_tolerance = "largest number" in ql or "tolerate" in ql

    m = re.search(r"draft creative question is [‘']([^’']+)[’']", q)
    if m:
        r.draft_question = m.group(1)
    r.wants_creative_brief = "brief" in ql and "creative" in ql and ("new creative" in ql or "make" in ql)
    r.wants_timestamp = any(k in ql for k in ("timestamp", "opening", "playback", "segment"))
    return r


def effective_value(terms: list[tuple[str, float]], as_of: str) -> Optional[tuple[str, float]]:
    """Latest term whose effective date is on/before as_of."""
    ok = [t for t in terms if t[0] <= as_of]
    return ok[-1] if ok else None
