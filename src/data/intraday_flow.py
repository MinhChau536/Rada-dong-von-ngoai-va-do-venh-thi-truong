"""
Chuỗi diễn biến TRONG PHIÊN của HOSE (dữ liệu thật SSI, không nội suy):

  ts → VN-Index, GTGD khớp lũy kế, số mã tăng / giảm / đứng, khối ngoại mua / bán lũy kế

Hai nguồn ghi:
  • Mỗi lượt dựng phiên tạm tính (~2 phút, src/data/live.py) thêm một điểm – có cả khối ngoại toàn sàn.
  • Tin `indexsummary` VNINDEX đã lưu nguyên văn trong raw_stream → dựng lại độ rộng, GTGD, điểm chỉ số theo phút cho
    các phiên đã ghi luồng (không có khối ngoại toàn sàn vì kênh này không gửi số đó).

Bảng `intraday_flow` nằm ở kho phụ data/live.duckdb trong phiên và được chép sang kho chính khi chốt phiên.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pandas as pd

from src.common.logging import get_logger
from src.data import database as db

log = get_logger(__name__)

COLS = ["trade_date", "ts", "vni", "tv", "n_up", "n_down", "n_unch", "fb", "fs", "foreign_full", "source"]


def build_point(path: Path, today, ts, foreign_full: bool, source: str) -> pd.DataFrame:
    """Một điểm của chuỗi từ kho phiên tạm tính vừa tính xong (đọc chỉ báo của chính lượt dựng này)."""
    d = pd.Timestamp(today)
    x = db.query_df("SELECT tv_total, FB_total, FS_total FROM indicator_daily WHERE trade_date = ?", [d], path=path)
    i = db.query_df("SELECT value, advances, declines, no_changes, tv FROM fact_daily_index "
                    "WHERE index_code = 'VNINDEX' AND trade_date = ?", [d], path=path)
    if x.empty or i.empty:
        return pd.DataFrame(columns=COLS)
    r, k = x.iloc[0], i.iloc[0]
    return pd.DataFrame([{"trade_date": d.date(), "ts": pd.Timestamp(ts).floor("s"), "vni": k["value"],
                          "tv": k["tv"] if pd.notna(k["tv"]) else r["tv_total"],
                          "n_up": k["advances"], "n_down": k["declines"], "n_unch": k["no_changes"],
                          "fb": r["FB_total"], "fs": r["FS_total"], "foreign_full": bool(foreign_full), "source": source}])


def carry(prev_db: Path, today) -> pd.DataFrame:
    """Các điểm đã có của phiên hôm nay trong kho phụ cũ (kho phụ được dựng lại mỗi lượt nên phải chép sang)."""
    if not Path(prev_db).exists():
        return pd.DataFrame(columns=COLS)
    try:
        return db.query_df("SELECT * FROM intraday_flow WHERE trade_date = ?", [pd.Timestamp(today)], path=prev_db)
    except Exception:  # noqa: BLE001 – kho phụ cũ chưa có bảng / đang bị thay
        return pd.DataFrame(columns=COLS)


def from_stream(session_date) -> pd.DataFrame:
    """Dựng lại chuỗi theo phút từ tin indexsummary VNINDEX trong raw_stream (độ rộng, GTGD, điểm chỉ số)."""
    d = pd.Timestamp(session_date)
    raw = db.query_df("SELECT recv_ts, payload FROM raw_stream WHERE session_date = ? AND channel = 'indexsummary' "
                      "AND symbol = 'VNINDEX' ORDER BY recv_ts", [d])
    rows = []
    for p in raw["payload"]:
        try:
            m = json.loads(p).get("data") or {}
            t = pd.Timestamp(str(m["t"]).replace("/", "-"))
            if t.date() != d.date():
                continue
            rows.append({"ts": t, "vni": float(m["v"]), "tv": float(m.get("tmv") or m.get("tv") or "nan"),
                         "n_up": int(m["adv"]), "n_down": int(m["dec"]), "n_unch": int(m["nc"])})
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return pd.DataFrame(columns=COLS)
    s = pd.DataFrame(rows)
    s = s[(s["ts"].dt.strftime("%H:%M") >= "09:00") & (s["ts"].dt.strftime("%H:%M") <= "15:00")]
    s = s.set_index("ts").resample("1min").last().dropna(subset=["vni"]).reset_index()
    s["trade_date"], s["fb"], s["fs"], s["foreign_full"], s["source"] = d.date(), None, None, False, "SSI-WS"
    return s[COLS]


def merge(stream: pd.DataFrame, points: pd.DataFrame) -> pd.DataFrame:
    """Điểm từ lượt dựng (có khối ngoại) ưu tiên; phút chỉ có tin chỉ số thì lấy từ raw_stream."""
    if points is None or points.empty:
        return stream
    if stream is None or stream.empty:
        return points
    pts = points.copy()
    pts["_m"] = pd.to_datetime(pts["ts"]).dt.floor("min")
    st_ = stream[~pd.to_datetime(stream["ts"]).dt.floor("min").isin(pts["_m"])]
    return pd.concat([st_, pts.drop(columns="_m")], ignore_index=True).sort_values("ts")[COLS]


def persist_live_to_main(live_db: Path, today) -> int:
    """Chốt phiên: chép chuỗi trong phiên từ kho phụ sang kho chính (kèm phần dựng từ raw_stream)."""
    s = merge(from_stream(today), carry(live_db, today))
    if s.empty:
        return 0
    db.upsert("intraday_flow", s)
    return len(s)


def backfill_from_stream() -> int:
    """Phiên đã ghi luồng nhưng chưa có chuỗi trong kho chính → dựng từ raw_stream (idempotent, chạy sau cập nhật)."""
    if not db.table_exists("raw_stream"):
        return 0
    have = set(db.query_df("SELECT DISTINCT trade_date FROM intraday_flow")["trade_date"].astype(str)) \
        if db.table_exists("intraday_flow") else set()
    days = db.query_df("SELECT DISTINCT session_date FROM raw_stream WHERE channel = 'indexsummary' AND symbol = 'VNINDEX'")
    n = 0
    for d in days["session_date"]:
        if str(pd.Timestamp(d).date()) in have:
            continue
        s = from_stream(d)
        if len(s) >= 30:                           # ít nhất nửa giờ số liệu mới đáng vẽ
            db.upsert("intraday_flow", s)
            n += len(s)
    if n:
        log.info("Dựng chuỗi trong phiên từ raw_stream: %d điểm", n)
    return n
