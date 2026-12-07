"""
Phiên TẠM TÍNH trong giờ giao dịch – để web cập nhật theo phút (trễ ≈ 2–3 phút).

Vì sao cần: REST của SSI FastConnect V3 (securitiesSummary, indexSummary, nến 1 ngày) chỉ trả số liệu của phiên SAU KHI
đóng cửa. Trong phiên chỉ có (1) luồng WebSocket và (2) nến 1 phút. Mô-đun này dựng một "phiên hôm nay" từ trạng thái
luồng mới nhất của mọi mã HOSE rồi chạy lại CHÍNH chuỗi chỉ báo (src/analytics/pipeline.py) trên ~320 phiên gần nhất
cộng phiên hôm nay, ghi vào kho phụ data/live.duckdb. Web ghép phiên này vào sau dữ liệu lịch sử (src/app/data_access.py).

Nguồn từng trường của phiên tạm tính:
  giá mở/cao/thấp/khớp, khối lượng lũy kế, giá TB  ← luồng trade (cả sàn HOSE)
  giá trị khớp                                     ← khối lượng lũy kế × giá trung bình
  khối ngoại mua/bán (khối lượng, giá trị), room   ← luồng room (từng mã HOSE)
  tham chiếu / trần / sàn                          ← REST masterdata của chính ngày hôm nay
  chỉ số: điểm, thay đổi, số mã tăng/giảm, KL, GT   ← luồng indexsummary; mở/cao/thấp ← nến 1 phút REST
Mã chưa có tin trade từ khi bộ ghi khởi động → bổ sung bằng nến 1 phút REST (tối đa BOOT_PER_BUILD mã mỗi lượt).
Sau khi đóng cửa, bản cập nhật cuối ngày (REST) thay thế hoàn toàn phiên tạm tính.
"""
from __future__ import annotations

import os
import time
from datetime import date
from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd

from src.common.config import abs_path, get
from src.common.logging import get_logger
from src.common.timeutil import now_vn
from src.data import database as db

log = get_logger(__name__)
LIVE_DB = abs_path("data/live.duckdb")
TMP_DB = abs_path("data/live_build.duckdb")
HIST_SESSIONS = 320          # đủ cho phân vị 250 phiên, z 60 phiên, MA50
BOOT_PER_BUILD = 60          # mỗi lượt bù tối đa 60 mã – gọi nhiều hơn sẽ bị SSI trả 429 và treo vòng ghi
BOOT_WORKERS = 3             # tải song song vừa phải – 6 luồng bị SSI trả 429 (quá tần suất)
PROBE_SYMBOLS = ("VCB", "FPT", "HPG", "SSI", "MWG")
INDEX_MAP = {"VNINDEX": "VNINDEX", "VN30": "VN30", "HNXINDEX": "HNXINDEX", "HNXUPCOMINDEX": "UPCOMINDEX",
             "UPCOMINDEX": "UPCOMINDEX"}
# Tên mã khi hỏi nến SSI: UPCoM chỉ có nến dưới "HNXUPCOMINDEX", hỏi "UPCOMINDEX" trả rỗng.
REST_TICKER = {"UPCOMINDEX": "HNXUPCOMINDEX"}

_MASTER: Dict = {}
_BOOT: Dict[str, Dict] = {}


def hose_symbols() -> list:
    """Mã HOSE của phiên gần nhất trong kho (cùng tập mã mà chuỗi chỉ báo dùng)."""
    df = db.query_df("SELECT symbol FROM fact_daily_stock WHERE trade_date = (SELECT MAX(trade_date) FROM fact_daily_stock) "
                     "AND (board = 'HOSE' OR board IS NULL)")
    return sorted(df["symbol"].tolist())


def _master(today: date) -> Dict[str, Dict]:
    if _MASTER.get("date") != today:
        from src.bot.intraday import _client
        rows = _client().master_data(today, today)
        _MASTER.clear()
        _MASTER.update(date=today, rows={str(r.get("symbol", "")).upper(): r for r in rows})
    return _MASTER["rows"]


_PROBE: Dict = {}


def ssi_has_today(today: Optional[date] = None, ttl: int = 120) -> bool:
    """SSI đã phát dữ liệu của phiên hôm nay chưa? (masterdata hôm nay hoặc nến 1 phút của vài mã thanh khoản cao).

    Ngày nghỉ / SSI chưa phát dữ liệu → False: khỏi chờ phiên tạm tính vô ích. Kết quả lưu ttl giây."""
    today = today or now_vn().date()
    if _PROBE.get("date") == today and time.time() - _PROBE.get("t", 0) < ttl:
        return _PROBE["ok"]
    ok = False
    try:
        from src.bot.intraday import _client
        ok = bool(_client().master_data(today, today))
    except Exception as exc:  # noqa: BLE001
        log.warning("Kiểm tra masterdata hôm nay lỗi: %s", exc)
    if not ok:
        ok = any(not _bars(s, today).empty for s in PROBE_SYMBOLS)
    _PROBE.update(date=today, t=time.time(), ok=ok)
    return ok


def _bars(symbol: str, today: date) -> pd.DataFrame:
    from src.bot.intraday import _bars as b
    try:
        return b(symbol, today)
    except Exception as exc:  # noqa: BLE001
        log.warning("Nến 1 phút %s lỗi: %s", symbol, exc)
        return pd.DataFrame()


def _bootstrap(symbols: list, today: date) -> None:
    """Mã chưa có tin trade: lấy nến 1 phút REST của hôm nay (mỗi lượt tối đa BOOT_PER_BUILD mã)."""
    now = time.time()
    todo = [s for s in symbols if s not in _BOOT or ("close" not in _BOOT[s] and now - _BOOT[s].get("_t", 0) > 600)][:BOOT_PER_BUILD]
    if not todo:
        return
    from concurrent.futures import ThreadPoolExecutor
    # Giới hạn thời gian: SSI trả 429 kèm chờ 2-4-8 giây, gọi cho hàng trăm mã sẽ treo vòng ghi hàng chục phút
    # (lỗi 04/12/2026: kẹt 24 phút từ 09:00). Hết hạn mức thì để lượt dựng sau bù tiếp.
    deadline = time.time() + float(get("stream.bootstrap_budget_sec", 20))
    got: Dict[str, pd.DataFrame] = {}
    with ThreadPoolExecutor(max_workers=BOOT_WORKERS) as ex:     # máy khách SSI tự giữ nhịp 0,06 giây/yêu cầu
        for i in range(0, len(todo), BOOT_WORKERS):
            if time.time() > deadline:
                log.info("Bù nến 1 phút: hết hạn mức %.0f giây, còn %d mã để lượt sau", time.time() - (deadline - 20),
                         len(todo) - i)
                break
            chunk = todo[i:i + BOOT_WORKERS]
            got.update(zip(chunk, ex.map(lambda s: _bars(s, today), chunk)))
    for s, df in got.items():
        if df.empty:
            _BOOT[s] = {"_t": now}      # chưa khớp lệnh nào → thử lại sau 10 phút
            continue
        v = df["volume"].fillna(0)
        _BOOT[s] = {"open": float(df["open"].iloc[0]), "high": float(df["high"].max()), "low": float(df["low"].min()),
                    "close": float(df["close"].iloc[-1]), "vol": float(v.sum()), "tv": float((df["close"] * v).sum())}


def stock_rows(state: Dict, today: date) -> pd.DataFrame:
    """Dòng fact_daily_stock của phiên hôm nay từ trạng thái luồng."""
    syms = hose_symbols()
    trades, rooms = state.get("trade", {}), state.get("room", {})
    src_label = (state.get("_meta") or {}).get("source", "SSI")
    if src_label == "NEO":                     # SSI đứt: giá tham chiếu/trần/sàn lấy luôn từ NEO, không gọi SSI REST
        master = {s: {"refPrice": t.get("ref"), "ceiling": t.get("ceiling"), "floor": t.get("floor")}
                  for s, t in trades.items()}
    else:
        master = _master(today)
    if src_label == "SSI":
        # Chỉ bù nến REST TỪ SAU khớp lệnh mở cửa (ATO ~09:15). Trước đó chưa mã nào khớp nên gọi REST cho hàng
        # trăm mã chỉ nhận 429 kèm chờ 2-4-8 giây, làm treo vòng ghi (lỗi 04/12/2026: kẹt 24 phút từ 09:00).
        # Từ 09:15 thì mã thiếu là mã luồng chưa gửi tới (bộ ghi bật muộn, hoặc luồng đứt quãng) – REST bù đúng chỗ.
        if now_vn().strftime("%H:%M") >= get("session.open_match", "09:15"):
            _bootstrap([s for s in syms if s not in trades], today)   # NEO đã trả cả sàn – không cần bù nến 1 phút SSI
    prev = db.query_df("SELECT symbol, close, remain, room FROM fact_daily_stock WHERE trade_date = "
                       "(SELECT MAX(trade_date) FROM fact_daily_stock)").set_index("symbol")
    out = []
    for s in syms:
        m, t, r = master.get(s, {}), trades.get(s), rooms.get(s)
        row = {"trade_date": today, "symbol": s, "source": src_label, "board": m.get("board") or "HOSE",
               "ref": m.get("refPrice"), "ceiling": m.get("ceiling"), "floor": m.get("floor"),
               "vol_pt": 0.0, "tv_pt": 0.0}
        if t:
            vol = float(t.get("total_volume") or 0)
            row.update(open=t.get("open"), high=t.get("high"), low=t.get("low"), close=t.get("price"), vol=vol,
                       tv=vol * float(t.get("avg") or t.get("price") or 0))
        elif "close" in _BOOT.get(s, {}):
            row.update({k: v for k, v in _BOOT[s].items() if not k.startswith("_")})
        else:
            row.update(open=np.nan, high=np.nan, low=np.nan, close=np.nan, vol=0.0, tv=0.0)
        if r:
            row.update(fb_vol=r.get("buy_quantity"), fs_vol=r.get("sell_quantity"), fb=r.get("buy_value"),
                       fs=r.get("sell_value"), remain=r.get("current_room"), room=r.get("total_room"))
        else:
            row.update(fb_vol=0.0, fs_vol=0.0, fb=0.0, fs=0.0,
                       remain=prev["remain"].get(s, np.nan) if s in prev.index else np.nan,
                       room=prev["room"].get(s, np.nan) if s in prev.index else np.nan)
        if row.get("ref") in (None, 0) and s in prev.index:
            row["ref"] = prev["close"].get(s)
        out.append(row)
    df = pd.DataFrame(out)
    num = ["ref", "ceiling", "floor", "open", "high", "low", "close", "vol", "tv", "vol_pt", "tv_pt",
           "fb_vol", "fs_vol", "fb", "fs", "remain", "room"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    for c in ("open", "high", "low", "close"):
        df.loc[df[c] <= 0, c] = np.nan
    df["loaded_at"] = now_vn().replace(tzinfo=None)
    df["listed_share_est"] = np.nan
    return df


def _stream_band(code: str, today: date) -> Dict:
    """Mở/cao/thấp trong phiên lấy từ bản tin chỉ số đã lưu (raw_stream) – SSI không có nến ngày cho UPCoM nên
    nếu không dựng ở đây thì thẻ UPCoM thiếu dòng Thấp–Cao và ngắn hơn ba thẻ còn lại."""
    import json

    syms = [code] + (["HNXUPCOMINDEX"] if code == "UPCOMINDEX" else [])
    try:
        df = db.query_df("SELECT payload FROM raw_stream WHERE session_date = ? AND channel = 'indexsummary' "
                         "AND symbol IN (" + ",".join("?" * len(syms)) + ") ORDER BY recv_ts", [today, *syms])
    except Exception:  # noqa: BLE001 – thiếu bảng/kho bận: thẻ chỉ bớt một dòng, không làm hỏng lượt dựng
        return {}
    if df.empty or "payload" not in df.columns:
        return {}
    vals = []
    for raw in df["payload"]:
        try:
            body = json.loads(raw)
            body = body.get("data") if isinstance(body.get("data"), dict) else body
            v = float(body.get("v"))
        except (TypeError, ValueError, AttributeError):
            continue
        if v > 0:
            vals.append(v)
    return {"open": vals[0], "high": max(vals), "low": min(vals)} if vals else {}


def _rest_index_row(std: str, today: date) -> Optional[Dict]:
    """Dòng chỉ số dựng từ nến 1 phút REST, cho chỉ số vắng mặt trên kênh indexsummary.

    07/12/2026: SSI trả "Subscribed to 4 topic(s)" nhưng chỉ phát VNINDEX và HNXINDEX; VN30 và UPCoM im
    suốt phiên. Thiếu nguồn thay thế thì thẻ chỉ số bỏ trống, nên lấy nến REST – cùng số liệu SSI, chỉ khác
    đường truyền. Số mã tăng/giảm không có trong nến; các thẻ không hiển thị mục đó nên để trống.
    """
    bars = _bars(REST_TICKER.get(std, std), today)
    if bars.empty:
        return None
    prev = db.query_df("SELECT value FROM fact_daily_index WHERE index_code = ? AND trade_date < ? "
                       "ORDER BY trade_date DESC LIMIT 1", [std, today])
    base = float(prev["value"].iat[0]) if not prev.empty and pd.notna(prev["value"].iat[0]) else np.nan
    val = float(bars["close"].iloc[-1])
    chg = val - base if pd.notna(base) else np.nan
    pct = chg / base * 100 if pd.notna(base) and base else np.nan
    vol, tv = float(bars["volume"].sum()), float(bars["value"].sum())
    log.info("Chỉ số %s không có trên luồng – dựng từ nến 1 phút REST (%d nến)", std, len(bars))
    return {"trade_date": today, "index_code": std, "source": "SSI-REST", "value": val, "change": chg,
            "ratio_change": pct, "reported_change": chg, "reported_ratio_change": pct,
            "advances": np.nan, "declines": np.nan, "no_changes": np.nan, "ceilings": np.nan, "floors": np.nan,
            "vol": vol, "tv": tv, "total_vol": vol, "total_tv": tv,
            "stream_value": np.nan, "stream_change": np.nan,
            "open": float(bars["open"].iloc[0]), "high": float(bars["high"].max()),
            "low": float(bars["low"].min())}


def index_rows(state: Dict, today: date) -> pd.DataFrame:
    out = []
    src_label = (state.get("_meta") or {}).get("source", "SSI")
    for code, d in state.get("indexsummary", {}).items():
        std = INDEX_MAP.get(code)
        if not std:
            continue
        f = lambda k: pd.to_numeric(d.get(k), errors="coerce")  # noqa: E731
        bars = _bars(REST_TICKER.get(std, std), today) if src_label != "NEO" else pd.DataFrame()
        if src_label == "NEO":
            total_vol, total_tv = f("tq"), f("tv")
        else:
            tq, tv, tqp, tvp = f("tq"), f("tv"), f("tqp"), f("tvp")
            total_vol = tq + tqp if pd.notna(tq) and pd.notna(tqp) else np.nan
            total_tv = tv + tvp if pd.notna(tv) and pd.notna(tvp) else np.nan
        row = {"trade_date": today, "index_code": std, "source": src_label, "value": f("v"), "change": f("c"),
               "ratio_change": f("cr"), "reported_change": f("c"), "reported_ratio_change": f("cr"),
               "advances": f("adv"), "declines": f("dec"), "no_changes": f("nc"),
               "ceilings": f("ce"), "floors": f("fl"), "vol": f("tq"), "tv": f("tv"),
               "total_vol": total_vol, "total_tv": total_tv,
               "stream_value": f("v") if src_label != "NEO" else np.nan,
               "stream_change": f("c") if src_label != "NEO" else np.nan,
               "open": float(bars["open"].iloc[0]) if not bars.empty else np.nan,
               "high": float(bars["high"].max()) if not bars.empty else np.nan,
               "low": float(bars["low"].min()) if not bars.empty else np.nan}
        if bars.empty and std.upper() in {str(x).upper() for x in (get("index.stream_authoritative") or [])}:
            row.update(_stream_band(std, today))        # UPCoM: dựng Thấp–Cao từ luồng để thẻ đủ như các chỉ số khác
        out.append(row)
    if src_label != "NEO":                      # chỉ số SSI nhận đăng ký nhưng không phát → dựng từ nến REST
        have = {r["index_code"] for r in out}
        for std in dict.fromkeys(INDEX_MAP.values()):
            if std not in have:
                row = _rest_index_row(std, today)
                if row:
                    out.append(row)
    df = pd.DataFrame(out)
    if not df.empty:
        for c in ("advances", "declines", "no_changes", "ceilings", "floors"):
            df[c] = df[c].astype("Int64")
        df["loaded_at"] = now_vn().replace(tzinfo=None)
    return df


def _at(day: pd.Timestamp, key: str, dflt: str) -> pd.Timestamp:
    """Mốc giờ trong ngày lấy từ cấu hình phiên, ví dụ session.break_start → 11:30 hôm nay."""
    hh, mm = (get(key, dflt) + ":00").split(":")[:2]
    return day.normalize() + pd.Timedelta(hours=int(hh), minutes=int(mm))


def _age_sec(ts: pd.Timestamp) -> float:
    """Tuổi tin cuối tính theo THỜI GIAN GIAO DỊCH: trừ giờ nghỉ trưa và phần sau 15:00.

    Nghỉ trưa 11:30–13:00 sàn không có lệnh khớp nào; nếu đếm cả quãng này thì đúng 10 phút sau
    khi nghỉ, phiên trực tiếp bị coi là hỏng và web lùi về phiên hôm trước (lỗi đã gặp 04/12).
    """
    n = pd.Timestamp(now_vn().replace(tzinfo=None))
    ref = min(n, _at(n, "session.close", "15:00"))
    b0, b1 = _at(n, "session.break_start", "11:30"), _at(n, "session.break_end", "13:00")
    rest = max(pd.Timedelta(0), min(ref, b1) - max(ts, b0))   # phần giờ nghỉ nằm giữa tin cuối và bây giờ
    return max(((ref - ts) - rest).total_seconds(), 0.0)


def tick_age(state: Dict) -> Optional[float]:
    """Số giây kể từ lệnh khớp cuối cùng trong luồng (None nếu chưa có tin nào)."""
    last = max((str(t.get("trading_time", "")) for t in state.get("trade", {}).values()), default="")
    if len(last) < 19:
        return None
    try:
        ts = pd.Timestamp(last[:19].replace("/", "-"))
    except ValueError:
        return None
    return _age_sec(ts)


def stale(state: Dict) -> Optional[float]:
    """Tuổi tin cuối nếu luồng đã ngừng quá lâu (máy ngủ, mất mạng) – số liệu không còn phản ánh thị trường."""
    age = tick_age(state)
    lim = float(get("stream.max_tick_age_sec", 300))
    return age if age is not None and age > lim else None


def build(state: Dict) -> Optional[Dict]:
    """Dựng kho phụ data/live.duckdb cho phiên hôm nay. Trả thông tin tóm tắt hoặc None nếu chưa đủ dữ liệu."""
    from src.analytics import pipeline
    age = stale(state)
    if age is not None:            # luồng đã ngừng (vd. máy ngủ) → KHÔNG dựng phiên tạm tính từ số liệu cũ
        log.warning("Luồng ngừng %.0f phút (lệnh khớp cuối đã cũ) – bỏ lượt dựng phiên tạm tính", age / 60)
        return None
    t0 = time.time()
    today = now_vn().date()
    main_last = db.query_df("SELECT MAX(trade_date) d FROM fact_daily_stock")["d"].iat[0]
    if main_last is not None and pd.Timestamp(main_last).date() >= today:
        return None                                          # kho chính đã có phiên hôm nay (cập nhật cuối ngày)
    idx = index_rows(state, today)
    if idx.empty or "VNINDEX" not in set(idx["index_code"]):
        log.info("Chưa có indexsummary VNINDEX trong luồng – chưa dựng phiên tạm tính")
        return None
    srows = stock_rows(state, today)
    n_traded = int(srows["close"].notna().sum())
    if n_traded < 50:
        return None
    hist_dates = db.query_df("SELECT DISTINCT trade_date FROM fact_daily_stock ORDER BY trade_date DESC LIMIT ?",
                             [HIST_SESSIONS])["trade_date"]
    start = pd.Timestamp(hist_dates.min())
    hist = db.query_df("SELECT * FROM fact_daily_stock WHERE trade_date >= ?", [start])
    ihist = db.query_df("SELECT * FROM fact_daily_index WHERE trade_date >= ?", [start - pd.Timedelta(days=10)])
    sec = db.query_df("SELECT * FROM dim_securities")
    uni = db.query_df("SELECT * FROM dim_universe")
    for p in (TMP_DB, TMP_DB.with_suffix(".duckdb.wal")):
        if p.exists():
            p.unlink()
    db.init_schema(TMP_DB)
    stock = pd.concat([hist, srows[[c for c in hist.columns if c in srows.columns]]], ignore_index=True)
    index = pd.concat([ihist, idx[[c for c in ihist.columns if c in idx.columns]]], ignore_index=True)
    with db.connect(path=TMP_DB) as con:
        for name, df in (("fact_daily_stock", stock), ("fact_daily_index", index), ("dim_securities", sec),
                         ("dim_universe", uni)):
            con.execute(f"DELETE FROM {name}")
            con.register("_df", df)
            cols = ", ".join(df.columns)
            con.execute(f"INSERT INTO {name} ({cols}) SELECT {cols} FROM _df")
            con.unregister("_df")
    pipeline.compute(path=TMP_DB, write=True)
    last_trade = max((str(t.get("trading_time", "")) for t in state.get("trade", {}).values()), default="")
    started = str((state.get("_meta") or {}).get("started") or "")
    # luồng room chỉ gửi tin khi mã có giao dịch khối ngoại: bộ ghi chạy từ trước 09:00 → mã chưa có tin = 0 THẬT;
    # bật giữa phiên → giao dịch khối ngoại trước lúc bật bị thiếu (KHÔNG phải 0) → giao diện ghi rõ là số một phần
    foreign_full = bool(started) and started[11:16] <= "09:00"
    info = {"session_date": pd.Timestamp(today), "built_at": now_vn().replace(tzinfo=None), "n_symbols": len(srows),
            "stream_since": started[:19], "foreign_full": foreign_full,
            "source": (state.get("_meta") or {}).get("source", "SSI"),
            "n_traded": n_traded, "n_room": len(state.get("room", {})), "last_tick": last_trade[:19],
            "seconds": round(time.time() - t0, 1)}
    db.replace_table("live_meta", pd.DataFrame([info]), TMP_DB)
    try:                                                     # chuỗi trong phiên: điểm cũ (kho phụ trước) + điểm của lượt này
        from src.data import intraday_flow as itf
        pts = pd.concat([itf.carry(LIVE_DB, today),
                         itf.build_point(TMP_DB, today, info["built_at"], foreign_full, info["source"])], ignore_index=True)
        db.replace_table("intraday_flow", pts.drop_duplicates(["trade_date", "ts"], keep="last"), TMP_DB)
    except Exception as exc:  # noqa: BLE001 – không để chuỗi phụ làm hỏng lượt dựng
        log.warning("Không ghi được chuỗi trong phiên: %s", exc)
    _swap()
    log.info("Phiên tạm tính %s: %d/%d mã có giao dịch, room %d mã, tick cuối %s (%.1f giây)", today, n_traded,
             len(srows), info["n_room"], info["last_tick"], info["seconds"])
    return info


def _jsonnum(o):
    if o is pd.NA or o is None:
        return None
    if isinstance(o, np.integer):
        return int(o)
    return float(o)


WS_SOURCE = "SSI-WS"     # nguồn tạm tính trong raw_*: ưu tiên THẤP hơn "SSI" (REST) – bản chính thức tự thay thế


def promote(state: Dict) -> Optional[Dict]:  # noqa: C901
    """Sau ATC (≈ 15:05): ghi phiên hôm nay từ trạng thái luồng WebSocket vào raw_daily_stock / raw_daily_index của KHO
    CHÍNH (source = 'SSI-WS', payload cùng tên trường với securitiesSummary / indexSummary của SSI REST) để chuỗi xử lý
    tính đủ mọi kết quả trước 15:15 mà không phải chờ SSI công bố số liệu cuối ngày qua REST.
    Khi SSI REST có số liệu chính thức (source = 'SSI'), build_facts giữ bản 'SSI' (ưu tiên cao hơn) → số tạm tính bị thay."""
    import json
    from src.ssi_api.ssi_client import enrich_stock
    today = now_vn().date()
    src_w = "NEO" if (state.get("_meta") or {}).get("source") == "NEO" else WS_SOURCE   # chốt từ NEO khi SSI đứt
    # Chỉ chốt khi luồng còn sống tới sau ATC: lệnh khớp cuối cùng phải sau 14:44 (máy ngủ / mất mạng giữa phiên → giá cũ,
    # KHÔNG ghi vào kho chính; chờ bản REST chính thức)
    last = max((str(t.get("trading_time", "")) for t in state.get("trade", {}).values()), default="")
    if last[:10].replace("/", "-") != today.isoformat() or last[11:16] < "14:44":
        log.warning("Luồng WebSocket ngừng từ %s (máy ngủ hoặc mất kết nối) – không chốt phiên từ luồng, chờ SSI REST",
                    last[11:19] or "đầu phiên")
        return None
    idx = index_rows(state, today)
    srows = stock_rows(state, today)
    if idx.empty or "VNINDEX" not in set(idx["index_code"]) or int(srows["close"].notna().sum()) < 50:
        log.info("Không đủ dữ liệu luồng để chốt phiên %s (nghỉ lễ hoặc bộ ghi chạy quá muộn)", today)
        return None
    master = _master(today)
    ts = now_vn().replace(tzinfo=None)
    day_s = today.strftime("%Y/%m/%d")
    recs = []
    for r in srows[srows["close"].notna()].itertuples():
        m = master.get(r.symbol) or {"refPrice": r.ref, "ceiling": r.ceiling, "floor": r.floor, "board": r.board}
        ref = float(m.get("refPrice") or r.ref or np.nan)
        payload = {"tradingDate": day_s, "symbol": r.symbol, "open": r.open, "high": r.high, "low": r.low, "close": r.close,
                   "priceChange": r.close - ref if ref == ref else None,
                   "priceChangePercentage": (r.close / ref - 1) * 100 if ref and ref == ref else None,
                   "totalMatch": r.vol, "totalMatchValue": r.tv, "totalDeal": 0, "totalDealValue": 0,
                   "totalForeignBuy": r.fb_vol, "totalForeignSell": r.fs_vol, "totalForeignBuyValue": r.fb,
                   "totalForeignSellValue": r.fs, "remainForeignRoom": r.remain, "totalForeignRoom": r.room,
                   "_provisional": "websocket"}
        payload = {k: (None if isinstance(v, float) and v != v else v) for k, v in payload.items()}
        recs.append({"trade_date": today, "symbol": r.symbol, "source": src_w, "loaded_at": ts,
                     "payload": json.dumps(enrich_stock(payload, m), ensure_ascii=False, default=_jsonnum)})
    irecs = []
    for r in idx.itertuples():
        payload = {"tradingDate": day_s, "indexId": r.index_code, "indexValue": r.value, "indexChange": r.change,
                   "indexChangePercentage": r.ratio_change, "totalAdvanceStock": r.advances, "totalDeclineStock": r.declines,
                   "totalNoChangeStock": r.no_changes, "totalCeilingStock": r.ceilings, "totalFloorStock": r.floors,
                   "totalMatch": r.vol, "totalMatchValue": r.tv, "totalTrade": r.total_vol, "totalTradeValue": r.total_tv,
                   "open": r.open, "high": r.high, "low": r.low,
                   "_provisional": "websocket"}
        payload = {k: (None if v is pd.NA or (isinstance(v, float) and v != v) else v) for k, v in payload.items()}
        irecs.append({"trade_date": today, "index_code": r.index_code, "source": src_w, "loaded_at": ts,
                      "payload": json.dumps(payload, ensure_ascii=False, default=_jsonnum)})
    db.upsert("raw_daily_stock", pd.DataFrame(recs))
    db.upsert("raw_daily_index", pd.DataFrame(irecs))
    log.info("Chốt phiên %s từ luồng WebSocket: %d mã, %d chỉ số (nguồn %s – chờ SSI REST thay bằng số chính thức)",
             today, len(recs), len(irecs), WS_SOURCE)
    return {"stocks": len(recs), "indexes": len(irecs)}


def _swap() -> None:
    """Thay data/live.duckdb bằng bản vừa dựng (thử lại nếu web đang đọc tệp)."""
    for i in range(20):
        try:
            os.replace(TMP_DB, LIVE_DB)
            return
        except PermissionError:
            time.sleep(0.25 * (i + 1))
    log.warning("Không thay được data/live.duckdb (tệp đang bị khóa) – giữ bản cũ")


def meta(path: Path = LIVE_DB) -> Optional[Dict]:
    """Thông tin phiên tạm tính nếu còn hiệu lực (cùng ngày hôm nay và mới hơn kho chính)."""
    if not path.exists():
        return None
    try:
        m = db.query_df("SELECT * FROM live_meta", path=path)
    except Exception:  # noqa: BLE001
        return None
    if m.empty:
        return None
    r = m.iloc[0].to_dict()
    if pd.Timestamp(r["session_date"]).date() != now_vn().date():
        return None
    main_last = db.query_df("SELECT MAX(trade_date) d FROM indicator_daily")["d"].iat[0]
    if main_last is not None and pd.Timestamp(main_last) >= pd.Timestamp(r["session_date"]):
        return None
    tick = str(r.get("last_tick") or "")                 # tin cuối quá cũ → không còn là số liệu trực tiếp
    if len(tick) >= 19:
        try:
            age = _age_sec(pd.Timestamp(tick[:19].replace("/", "-")))
        except ValueError:
            age = 0.0
        if age > float(get("stream.max_live_age_sec", 600)):
            return None
    return r
