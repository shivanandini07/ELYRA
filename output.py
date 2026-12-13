"""Output Generation: the exact competition output.csv.

Header and column order are fixed by the contract. UTF-8, LF line endings, compact
single-line JSON in the `_json` cells, `null` for pending / unknown, `0` for measured zero.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from .recommend import Recommendation

COLUMNS = [
    "case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
    "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale",
]
JSON_COLUMNS = [c for c in COLUMNS if c.endswith("_json")]


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def fmt_num(x) -> str:
    x = float(x)
    return str(int(x)) if x == int(x) else repr(round(x, 2))


def to_row(rec: Recommendation) -> dict:
    return {
        "case_id": rec.case_id,
        "allocations_json": dumps(rec.allocations),
        "unallocated_budget_usd": fmt_num(rec.unallocated),
        "decision_metrics_json": dumps(rec.decision_metrics),
        "creative_recommendations_json": dumps(rec.creative),
        "comparisons_json": dumps(rec.comparisons),
        "evidence_refs_json": dumps(rec.evidence),
        "rationale": " ".join(rec.rationale.split()),
    }


def write_csv(recs: Iterable[Recommendation], path: Path | str) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        for rec in recs:
            w.writerow(to_row(rec))
            n += 1
    return n
