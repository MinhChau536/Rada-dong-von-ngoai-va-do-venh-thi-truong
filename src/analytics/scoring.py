"""
Chấm điểm cổ phiếu và ngành HOSE (0–100) theo quy tắc – MÔ TẢ trạng thái, không dự báo, không khuyến nghị.

Mỗi mã được xếp hạng phần trăm (percentile) so với toàn bộ mã HOSE đủ thanh khoản trong cùng phiên, theo 4 trụ cột
trọng số BẰNG NHAU (không tinh chỉnh để kết quả "đẹp"):

  1. Xu hướng giá      : lợi suất 20 phiên và khoảng cách giá so với MA20
  2. Động lượng ngắn   : lợi suất 5 phiên
  3. Dòng vốn ngoại    : giá trị ròng khối ngoại 20 phiên / GTGD 20 phiên (nf20)
  4. Mức chú ý         : khối lượng phiên so với trung bình 20 phiên (trong phiên: quy về cùng thời điểm)

Điểm mã = trung bình 4 trụ cột × 100. Điểm ngành = trung vị điểm các mã trong ngành (≥ 3 mã).
Lọc: mã hợp lệ và GTGD trung vị 20 phiên ≥ 1 tỷ đồng (tránh mã thanh khoản quá thấp làm nhiễu xếp hạng).
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

PILLARS = {"trend": "Xu hướng giá", "mom": "Động lượng ngắn", "flow": "Dòng vốn ngoại", "attn": "Mức chú ý"}
MIN_TV = 1e9
BANDS = [(0, 20, "Rất yếu"), (20, 40, "Yếu"), (40, 60, "Trung tính"), (60, 80, "Mạnh"), (80, 101, "Rất mạnh")]


def _pr(s: pd.Series) -> pd.Series:
    return s.rank(pct=True, method="average")


def band(score: float) -> str:
    for lo, hi, lab in BANDS:
        if lo <= score < hi:
            return lab
    return "—"


def score_stocks(day: pd.DataFrame, rng: pd.DataFrame, frac: Optional[float] = None) -> pd.DataFrame:
    """day = indicator_stock_daily của phiên; rng = 20 phiên gần nhất (gồm phiên này). Trả bảng điểm, sắp giảm dần."""
    if day is None or day.empty:
        return pd.DataFrame()
    v = day[day["is_valid"].fillna(False)].copy()
    agg = rng.groupby("symbol").agg(nf_sum=("net_flow", "sum"), tv_sum=("tv", "sum"), tv_med=("tv", "median"))
    v = v.join(agg, on="symbol")
    v = v[v["tv_med"] >= MIN_TV]
    if len(v) < 20:
        return pd.DataFrame()
    v["nf20"] = v["nf_sum"] / v["tv_sum"].replace(0, np.nan)
    v["gap_ma20"] = v["close"] / v["ma20"] - 1
    vr = v["vol_ratio"] / frac if frac else v["vol_ratio"]
    v["trend"] = (_pr(v["ret_20d"]).fillna(.5) + _pr(v["gap_ma20"]).fillna(.5)) / 2
    v["mom"] = _pr(v["ret_5d"]).fillna(.5)
    v["flow"] = _pr(v["nf20"]).fillna(.5)
    v["attn"] = _pr(vr).fillna(.5)
    v["score"] = v[list(PILLARS)].mean(axis=1) * 100
    v["band"] = v["score"].map(band)
    v["rank"] = v["score"].rank(ascending=False, method="min").astype(int)
    cols = ["rank", "symbol", "sector", "score", "band", "trend", "mom", "flow", "attn", "ret", "ret_5d", "ret_20d", "nf20",
            "close"]
    return v.sort_values("score", ascending=False)[cols].reset_index(drop=True)


def score_sectors(scores: pd.DataFrame, min_n: int = 3) -> pd.DataFrame:
    if scores is None or scores.empty:
        return pd.DataFrame()
    g = scores.dropna(subset=["sector"]).groupby("sector").agg(score=("score", "median"), n=("symbol", "size"),
                                                                 strong=("score", lambda s: int((s >= 60).sum())),
                                                                 best=("symbol", "first"))
    g = g[g["n"] >= min_n].sort_values("score", ascending=False).reset_index()
    g["rank"] = np.arange(1, len(g) + 1)
    g["band"] = g["score"].map(band)
    return g


def summary(scores: pd.DataFrame) -> Dict:
    if scores is None or scores.empty:
        return {"available": False}
    counts = {lab: int((scores["band"] == lab).sum()) for _, _, lab in BANDS}
    return {"available": True, "n": len(scores), "counts": counts, "median": float(scores["score"].median())}
