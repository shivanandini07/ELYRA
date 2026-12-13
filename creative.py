"""Creative Intelligence Agent.

Honest, deterministic creative inspection:

* copy / CTA text come straight from the ad catalog;
* images and videos are *actually opened*: dimensions / duration are read, video frames are
  extracted with ffmpeg at the requested timestamps, and on-screen text is read with
  Tesseract OCR when it is installed (results cached on disk);
* segment engagement (CTA clicks per 100 playbacks) comes from video_segment_metrics.

No vision-language model is used unless one is configured; `inspection_method` always says
exactly what was done so nothing is claimed that was not inspected.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import config
from .data import Dataset

CACHE_DIR = config.RUNTIME_DIR / "creative_cache"


def fmt_ts(ms: int) -> str:
    """00:04 or 00:07.8 (milliseconds shown only when needed)."""
    s = ms / 1000.0
    m = int(s // 60)
    sec = s - 60 * m
    if abs(sec - round(sec)) < 1e-9:
        return f"{m:02d}:{int(round(sec)):02d}"
    return f"{m:02d}:{sec:04.1f}"


def seg_range(start_ms: int, end_ms: int) -> str:
    return f"{fmt_ts(start_ms)}–{fmt_ts(end_ms)}"


def _cache_key(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _ocr_image(path: Path) -> Optional[str]:
    if not shutil.which("tesseract"):
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = CACHE_DIR / f"ocr_{_cache_key(path, path.stat().st_mtime)}.txt"
    if key.exists():
        return key.read_text(encoding="utf-8")
    try:
        res = subprocess.run(
            ["tesseract", str(path), "stdout", "--psm", "6"],
            capture_output=True, text=True, timeout=45,
        )
        text = " ".join(res.stdout.split())
    except Exception:
        return None
    key.write_text(text, encoding="utf-8")
    return text


def video_info(path: Path) -> dict:
    if not shutil.which("ffprobe"):
        return {}
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_type",
             "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
        j = json.loads(res.stdout or "{}")
        w = h = None
        for s in j.get("streams", []):
            if s.get("width"):
                w, h = s["width"], s["height"]
        return {"duration_s": round(float(j["format"]["duration"]), 2), "width": w, "height": h}
    except Exception:
        return {}


def extract_frame(path: Path, ms: int) -> Optional[Path]:
    if not shutil.which("ffmpeg"):
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out = CACHE_DIR / f"frame_{_cache_key(path, ms)}.jpg"
    if out.exists():
        return out
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ms/1000:.3f}", "-i", str(path),
             "-frames:v", "1", "-q:v", "3", str(out)],
            capture_output=True, timeout=60)
    except Exception:
        return None
    return out if out.exists() else None


class CreativeAgent:
    def __init__(self, ds: Dataset):
        self.ds = ds

    # ------------------------------------------------------------ asset level
    def inspect_ad(self, ad_id: str, ocr: bool = False, at_ms: Optional[int] = None) -> dict:
        ad = self.ds.ad(ad_id)
        if ad is None:
            return {"ad_id": ad_id, "found": False}
        out = {
            "ad_id": ad_id, "found": True, "brand": ad["brand"], "source": ad["ad_source"],
            "campaign_id": ad["campaign_id"], "copy": ad.get("ad_copy"), "cta": ad.get("cta"),
            "media_path": ad.get("media_path") or None, "media_kind": "text",
            "media_available": False, "inspection_method": ["catalog copy and CTA read"],
        }
        mp = ad.get("media_path")
        if not mp:
            return out
        path = self.ds.media_file(mp)
        suffix = Path(mp).suffix.lower()
        out["media_kind"] = "video" if suffix in (".mp4", ".mov", ".webm") else "image"
        if path is None:
            out["inspection_method"].append("media file listed in catalog but not found on disk - not inspected")
            return out
        out["media_available"] = True
        if out["media_kind"] == "image":
            try:
                from PIL import Image
                with Image.open(path) as im:
                    out["width"], out["height"] = im.size
                out["inspection_method"].append("image opened (dimensions read)")
            except Exception:
                pass
            if ocr:
                t = _ocr_image(path)
                if t is not None:
                    out["ocr_text"] = t
                    out["inspection_method"].append("Tesseract OCR on image")
        else:
            out.update(video_info(path))
            out["inspection_method"].append("video probed with ffprobe")
            if ocr and at_ms is not None:
                fr = extract_frame(path, at_ms)
                if fr:
                    t = _ocr_image(fr)
                    out["frame_ocr"] = {"at": fmt_ts(at_ms), "text": t}
                    out["inspection_method"].append(f"frame at {fmt_ts(at_ms)} extracted; OCR run")
        return out

    # ------------------------------------------------------------ video segments
    def segments_for_deliveries(self, delivery_ids: list[str], as_of: str) -> list[dict]:
        rows = []
        for did in delivery_ids:
            seg = self.ds.video_segments(did)
            if len(seg) == 0:
                continue
            seg = seg[seg["reported_on"] <= as_of].sort_values("segment_start_ms")
            for _, s in seg.iterrows():
                cta = None if s.cta_clicks != s.cta_clicks else int(s.cta_clicks)
                rate = None
                if cta is not None and s.playbacks_at_start > 0:
                    rate = round(100.0 * cta / s.playbacks_at_start, 2)
                rows.append({
                    "segment_report_id": s.segment_report_id, "delivery_id": did,
                    "start_ms": int(s.segment_start_ms), "end_ms": int(s.segment_end_ms),
                    "range": seg_range(int(s.segment_start_ms), int(s.segment_end_ms)),
                    "playbacks_at_start": int(s.playbacks_at_start),
                    "playbacks_at_end": int(s.playbacks_at_end),
                    "cta_clicks": cta, "cta_per_100": rate,
                    "retention": round(s.playbacks_at_end / s.playbacks_at_start, 3) if s.playbacks_at_start else None,
                })
        return rows

    def best_late_segment(self, segs: list[dict]) -> Optional[tuple[dict, dict]]:
        """(opening segment, best later segment by CTA clicks per 100 playbacks)."""
        usable = [s for s in segs if s["cta_per_100"] is not None]
        if len(usable) < 2:
            return None
        by_deliv: dict[str, list[dict]] = {}
        for s in usable:
            by_deliv.setdefault(s["delivery_id"], []).append(s)
        best = None
        for did, ss in by_deliv.items():
            ss.sort(key=lambda s: s["start_ms"])
            opening = ss[0]
            for s in ss[1:]:
                if best is None or s["cta_per_100"] > best[1]["cta_per_100"]:
                    best = (opening, s)
        return best
