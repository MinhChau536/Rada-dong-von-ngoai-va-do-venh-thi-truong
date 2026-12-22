"""
Bản tin & cảnh báo theo lịch (bước B10.3): 11:35 bản tin giữa phiên + Snapshot; 15:15 bản tin cuối phiên + Closing;
cảnh báo từ alerts.dispatch() (cooldown, giới hạn ngày); báo sự cố dữ liệu.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Dict, Optional

import pandas as pd
from src.analytics import alerts
from src.bot import messages as M
from src.bot.telegram_api import send_document, send_message
from src.common.logging import get_logger
from src.common.timeutil import now_vn
from src.reports import closing, context, snapshot
from src.data import database as db

log = get_logger(__name__)
INCIDENT_QUIET_SEC = 1800          # 30 phút giữa hai tin sự cố cùng loại
_INCIDENT_SENT: Dict[str, float] = {}


def midday_brief() -> Dict:
    ld = snapshot.live_session()                 # trong phiên: dùng số liệu tạm tính của hôm nay
    if ld is not None:
        from src.data import live
        from src.common.config import db_path as main_db
        ctx = context.build(ld, live.LIVE_DB, watch_path=main_db()) or context.build()
    else:
        ctx = context.build()
    txt, kb = M.market(ctx, with_buttons=True)
    pdf = snapshot.build()
    ok = send_message("🕦 <b>BẢN TIN GIỮA PHIÊN</b>\n\n" + txt, html=True, keyboard=kb)
    if pdf:
        send_document(pdf, "Market Snapshot – số liệu trong phiên, chưa hoàn tất")
    return {"sent": ok, "pdf": str(pdf) if pdf else None}


def closing_brief() -> Dict:
    from html import escape
    pdf, reason = closing.build()
    ctx = context.build()
    txt, kb = M.diagnosis(ctx, with_buttons=True)
    ok = send_message("🔔 <b>BẢN TIN CUỐI PHIÊN</b>\n\n" + txt, html=True, keyboard=kb)
    if pdf is None:
        send_message(f"⚠️ Chưa xuất Closing Report: {escape(reason)}", html=True)
    else:
        send_document(pdf, "Closing Report")
    return {"sent": ok, "pdf": str(pdf) if pdf else None, "reason": reason}


def run_alerts(system: Optional[Dict] = None, now: Optional[datetime] = None) -> int:
    ctx = alerts.context_for(context.latest_date())
    if ctx is None:
        return 0
    if system is None:                                       # trạng thái nguồn SSI do bộ ghi/backfill cập nhật
        st = db.query_df("SELECT status, message, last_error FROM source_status WHERE source = 'SSI'")
        if not st.empty and st["status"].iloc[0] in ("error", "degraded"):
            le = st["last_error"].iloc[0]
            system = {"status": st["status"].iloc[0], "message": st["message"].iloc[0],
                      "since": "?" if le is None or pd.isna(le) else f"{pd.Timestamp(le):%H:%M}"}
    al = alerts.evaluate(ctx["day"], ctx["leaders"], ctx["flow"], ctx["wl"], system, lead_set=ctx.get("lead_set"))
    out = alerts.dispatch(al, (now or now_vn()).replace(tzinfo=None), mode="live", sender=send_message)
    return int((out["status"] == "sent").sum()) if not out.empty else 0


def data_incident(message: str) -> None:
    """Báo sự cố dữ liệu, nhưng chặn lặp: cùng một loại sự cố chỉ nhắn tối đa INCIDENT_QUIET_SEC một lần (số trong
    tin không tính là khác loại), để một lần đứt luồng kéo dài không biến thành chuỗi tin giống hệt nhau."""
    key = re.sub(r"\d+", "#", message)
    t = time.monotonic()
    if t - _INCIDENT_SENT.get(key, -INCIDENT_QUIET_SEC * 2) < INCIDENT_QUIET_SEC:
        log.info("Bỏ tin sự cố trùng (đã nhắn trong %d phút): %s", INCIDENT_QUIET_SEC // 60, message)
        return
    _INCIDENT_SENT[key] = t
    send_message(f"🛠 Sự cố dữ liệu: {message}")
