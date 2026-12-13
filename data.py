"""Data Retrieval Agent: read-only access to the competition dataset.

The original dataset is opened read-only and never modified. All tables are loaded
once into pandas frames and indexed for fast per-case retrieval.
"""
from __future__ import annotations

import re
import sqlite3
from functools import cached_property
from pathlib import Path

import pandas as pd

from . import config

TABLES = {
    "ads": "ads.sqlite",
    "case_scopes": "case_scopes.sqlite",
    "delivery_report": "delivery_report.sqlite",
    "outcome_reports": "outcome_reports.sqlite",
    "secondary_reports": "secondary_reports.sqlite",
    "ad_limits": "ad_limits.sqlite",
    "ab_tests": "ab_tests.sqlite",
    "video_segment_metrics": "video_segment_metrics.sqlite",
}


def _read_sqlite(path: Path, table: str) -> pd.DataFrame:
    uri = f"file:{path.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        return pd.read_sql_query(f"SELECT * FROM {table}", con)
    finally:
        con.close()


def _none(v):
    """Convert pandas missing values to None."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


class Dataset:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else config.DATASET_DIR
        if not (self.root / "marketing_requests.csv").exists():
            raise FileNotFoundError(
                f"Dataset not found at {self.root}. Set ELYRA_DATASET_DIR to the folder that "
                "contains marketing_requests.csv and the *.sqlite files."
            )
        self.t: dict[str, pd.DataFrame] = {
            name: _read_sqlite(self.root / fn, name) for name, fn in TABLES.items()
        }
        self.requests = pd.read_csv(self.root / "marketing_requests.csv")
        sample_path = self.root / "sample_marketing_requests.csv"
        self.sample_requests = pd.read_csv(sample_path) if sample_path.exists() else pd.DataFrame()
        self._index()

    # ------------------------------------------------------------------ indexing
    def _index(self) -> None:
        t = self.t
        self.ads = t["ads"].set_index("ad_id", drop=False)
        self.scopes = t["case_scopes"].set_index("scope_id", drop=False)
        self.deliveries = t["delivery_report"].set_index("delivery_id", drop=False)
        self._scopes_by_case = {k: g for k, g in t["case_scopes"].groupby("case_id", dropna=True)}
        self._deliv_by_scope = {k: g for k, g in t["delivery_report"].groupby("scope_id")}
        self._out_by_deliv = {k: g for k, g in t["outcome_reports"].groupby("delivery_id")}
        self._sec_by_deliv = {k: g for k, g in t["secondary_reports"].groupby("delivery_id")}
        self._limits_by_pair = {k: g for k, g in t["ad_limits"].groupby(["scope_id", "ad_id"])}
        self._limits_by_scope = {k: g for k, g in t["ad_limits"].groupby("scope_id")}
        self._seg_by_deliv = {k: g for k, g in t["video_segment_metrics"].groupby("delivery_id")}
        self._ab_by_deliv = {k: g for k, g in t["ab_tests"].groupby("delivery_id")}
        self._ab_by_cmp = {k: g for k, g in t["ab_tests"].groupby("comparison_id")}

    # ------------------------------------------------------------------ requests
    def request_ids(self) -> list[str]:
        return self.requests["case_id"].tolist()

    def get_request(self, case_id: str) -> dict:
        for df in (self.requests, self.sample_requests):
            if len(df) and case_id in set(df["case_id"]):
                row = df[df["case_id"] == case_id].iloc[0]
                return {k: _none(v) for k, v in row.to_dict().items()}
        raise KeyError(case_id)

    # ------------------------------------------------------------------ briefs
    @cached_property
    def briefs(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        bdir = self.root / "campaign_briefs"
        if not bdir.exists():
            return out
        for p in sorted(bdir.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            m = re.search(r"\*\*Campaign ID\*\*\s*`?(campaign_\d+)`?", text)
            cid = m.group(1) if m else None
            title = text.splitlines()[0].lstrip("# ").strip() if text else p.stem
            out_item = {"file": p.name, "slug": p.stem, "title": title, "text": text, "campaign_id": cid}
            sections: dict[str, str] = {}
            cur = None
            for line in text.splitlines():
                if line.startswith("## "):
                    cur = line[3:].strip()
                    sections[cur] = ""
                elif cur:
                    sections[cur] += line + "\n"
            out_item["sections"] = {k: v.strip() for k, v in sections.items()}
            tb = re.search(r"Total budget\*\*\s*USD\s*([\d,\.]+)", text)
            ta = re.search(r"Testing allowance\*\*\s*Up to USD\s*([\d,\.]+)", text)
            out_item["total_budget_usd"] = float(tb.group(1).replace(",", "")) if tb else None
            out_item["testing_allowance_usd"] = float(ta.group(1).replace(",", "")) if ta else None
            if cid:
                out[cid] = out_item
        return out

    def brief(self, campaign_id: str) -> dict | None:
        return self.briefs.get(campaign_id)

    # ------------------------------------------------------------------ scopes / deliveries
    def case_scopes(self, case_id: str) -> pd.DataFrame:
        return self._scopes_by_case.get(case_id, self.t["case_scopes"].iloc[0:0])

    def scope(self, scope_id: str) -> dict | None:
        if scope_id in self.scopes.index:
            return {k: _none(v) for k, v in self.scopes.loc[scope_id].to_dict().items()}
        return None

    def scope_deliveries(self, scope_id: str) -> pd.DataFrame:
        return self._deliv_by_scope.get(scope_id, self.t["delivery_report"].iloc[0:0])

    def delivery(self, delivery_id: str) -> dict | None:
        if delivery_id in self.deliveries.index:
            return {k: _none(v) for k, v in self.deliveries.loc[delivery_id].to_dict().items()}
        return None

    def outcome_reports(self, delivery_id: str) -> pd.DataFrame:
        return self._out_by_deliv.get(delivery_id, self.t["outcome_reports"].iloc[0:0])

    def secondary_reports(self, delivery_id: str) -> pd.DataFrame:
        return self._sec_by_deliv.get(delivery_id, self.t["secondary_reports"].iloc[0:0])

    def ad_limits(self, scope_id: str, ad_id: str) -> pd.DataFrame:
        return self._limits_by_pair.get((scope_id, ad_id), self.t["ad_limits"].iloc[0:0])

    def scope_limits(self, scope_id: str) -> pd.DataFrame:
        return self._limits_by_scope.get(scope_id, self.t["ad_limits"].iloc[0:0])

    def video_segments(self, delivery_id: str) -> pd.DataFrame:
        return self._seg_by_deliv.get(delivery_id, self.t["video_segment_metrics"].iloc[0:0])

    def ab_for_delivery(self, delivery_id: str) -> pd.DataFrame:
        return self._ab_by_deliv.get(delivery_id, self.t["ab_tests"].iloc[0:0])

    def ab_comparison(self, comparison_id: str) -> pd.DataFrame:
        return self._ab_by_cmp.get(comparison_id, self.t["ab_tests"].iloc[0:0])

    # ------------------------------------------------------------------ ads
    def ad(self, ad_id: str) -> dict | None:
        if ad_id in self.ads.index:
            return {k: _none(v) for k, v in self.ads.loc[ad_id].to_dict().items()}
        return None

    def campaign_ads(self, campaign_id: str) -> pd.DataFrame:
        return self.t["ads"][self.t["ads"]["campaign_id"] == campaign_id]

    def media_file(self, rel_path: str | None) -> Path | None:
        if not rel_path:
            return None
        p = self.root / rel_path
        return p if p.exists() else None

    # ------------------------------------------------------------------ peers
    def peer_deliveries(self, campaign_id: str) -> pd.DataFrame:
        """Deliveries of peer ads for a campaign (scopes without a case)."""
        peer_ads = self.t["ads"][(self.t["ads"]["campaign_id"] == campaign_id) & (self.t["ads"]["ad_source"] == "peer")]
        d = self.t["delivery_report"]
        return d[d["ad_id"].isin(peer_ads["ad_id"])]

    # ------------------------------------------------------------------ summaries (UI)
    def overview(self) -> dict:
        r = self.requests
        return {
            "requests": int(len(r)),
            "sample_requests": int(len(self.sample_requests)),
            "campaigns": int(r["campaign_id"].nunique()),
            "ads": int(len(self.t["ads"])),
            "deliveries": int(len(self.t["delivery_report"])),
            "scopes": int(len(self.t["case_scopes"])),
            "outcome_reports": int(len(self.t["outcome_reports"])),
            "secondary_reports": int(len(self.t["secondary_reports"])),
            "ab_test_rows": int(len(self.t["ab_tests"])),
            "video_segments": int(len(self.t["video_segment_metrics"])),
            "total_requested_budget_usd": float(r["budget_usd"].sum()),
        }


_DS: Dataset | None = None


def get_dataset() -> Dataset:
    global _DS
    if _DS is None:
        _DS = Dataset()
    return _DS
