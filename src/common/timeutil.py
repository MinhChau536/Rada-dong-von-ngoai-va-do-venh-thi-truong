"""Tiện ích thời gian – mọi mốc chuẩn hóa theo Asia/Ho_Chi_Minh (mục 4 của đề)."""
from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pandas as pd

from src.common.config import get

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def now_vn() -> datetime:
    return datetime.now(VN_TZ)


def today_vn() -> date:
    return now_vn().date()


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def in_session(ts: datetime | None = None) -> bool:
    """Đang trong giờ giao dịch (thứ 2–6, 9:00–15:00 giờ VN; không xét ngày lễ)."""
    ts = ts or now_vn()
    if ts.weekday() >= 5:
        return False
    return _t(get("session.open", "09:00")) <= ts.time() <= _t(get("session.close", "15:00"))


def in_break(ts: datetime | None = None) -> bool:
    """Giờ nghỉ trưa (11:30–13:00): sàn không khớp lệnh nào nên luồng im lặng là bình thường, không phải mất
    kết nối. Thiếu kiểm tra này thì bộ ghi coi cả giờ nghỉ là đứt luồng và tự thoát giữa phiên (gặp 08/12/2026
    lúc 12:49: thoát sau 49 phút im lặng, kéo theo một lượt đẩy xoá mất ảnh chụp trực tiếp của phiên)."""
    ts = ts or now_vn()
    return _t(get("session.break_start", "11:30")) <= ts.time() < _t(get("session.break_end", "13:00"))


def in_matching(ts: datetime | None = None) -> bool:
    """Đang trong giờ KHỚP LỆNH: trong phiên và không phải giờ nghỉ trưa."""
    return in_session(ts) and not in_break(ts)


def in_recorder_window(ts: datetime | None = None) -> bool:
    ts = ts or now_vn()
    if ts.weekday() >= 5:
        return False
    return _t(get("session.recorder_start", "08:55")) <= ts.time() <= _t(get("session.recorder_end", "15:05"))


def consecutive_weekdays(previous, current) -> bool:
    """True when two dates have no intervening weekday; exchange holidays are deliberately not inferred."""
    previous, current = pd.Timestamp(previous).normalize(), pd.Timestamp(current).normalize()
    if pd.isna(previous) or pd.isna(current) or current <= previous:
        return False
    return pd.bdate_range(previous + pd.Timedelta(days=1), current - pd.Timedelta(days=1)).empty


def parse_ssi_date(s) -> pd.Timestamp:
    """SSI FastConnect V3 trả tradingDate dạng 'yyyy/mm/dd' (nến phút: 'yyyy/mm/dd HH:MM:SS'); bản cũ 'dd/mm/yyyy'."""
    txt = str(s or "").strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        ts = pd.to_datetime(txt, format=fmt, errors="coerce")
        if not pd.isna(ts):
            return ts
    return pd.NaT


def fmt_ssi_date(d) -> str:
    """Định dạng dd/mm/yyyy (tệp mẫu kiểm thử)."""
    return pd.Timestamp(d).strftime("%d/%m/%Y")


def fmt_v3_date(d) -> str:
    """Tham số ngày của SSI FastConnect V3: 'yyyy/mm/dd'."""
    return pd.Timestamp(d).strftime("%Y/%m/%d")


def fmt_vn_date(d) -> str:
    return "—" if d is None or pd.isna(d) else pd.Timestamp(d).strftime("%d/%m/%Y")
