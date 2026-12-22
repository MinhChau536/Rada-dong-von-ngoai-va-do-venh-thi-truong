"""
Bộ ghi luồng WebSocket SSI FastConnect V3 (bước B1.4b, B5.9) – luồng thời gian thực DUY NHẤT của hệ thống.

    python -m src.data.recorder_ssi                 # chạy trong cửa sổ 8:55–15:05 các ngày làm việc rồi tự dừng
    python -m src.data.recorder_ssi --seconds 60    # ghi thử 60 giây (bất kể giờ) – dùng để kiểm tra kết nối

Kết nối wss://stream.ssi.com.vn/ws/v3 qua SDK chính thức `ssi-sdk` (xác thực bằng API Key/Secret, không OTP), đăng ký:
  • indexsummary.<VNINDEX|VN30|HNXINDEX|UPCOMINDEX>  – điểm, số mã tăng/giảm, GT khớp, khối ngoại toàn sàn
  • trade.index.<VNINDEX|VN30>                       – tick của chính chỉ số
  • room.<mã>  / trade.<mã>  cho VN30 + watchlist     – room & khối ngoại lũy kế; lệnh khớp kèm chiều chủ động
  • trade/quote cả sàn HOSE + room mọi mã HOSE        – chỉ giữ TRẠNG THÁI MỚI NHẤT trong bộ nhớ (không lưu từng tin),
                                                       cứ stream.live_build_sec giây dựng phiên tạm tính (src/data/live.py)
Tin của chỉ số, VN30 và watchlist lưu nguyên văn (JSON) vào raw_stream (source='SSI'); ghi theo lô. SDK tự kết nối lại (backoff có trần) và
làm mới token trước khi hết hạn. Luồng im lặng > stream.silence_sec giây trong phiên → source_status 'degraded'
+ thông báo sự cố qua Telegram; có tin trở lại → 'ok'.
"""
from __future__ import annotations

import argparse
import dataclasses
import enum
import json
import sys
import threading
import time
from typing import Any, Dict, List, Optional

import pandas as pd

from src.common.config import env, get, ssi_base_url, ssi_stream_url
from src.common.logging import get_logger
from src.common.timeutil import in_matching, in_recorder_window, in_session, now_vn
from src.data import database as db
from src.finance.domestic import active_imbalance

log = get_logger(__name__)
INDEXES = ["VNINDEX", "VN30", "HNXINDEX", "UPCOMINDEX"]

_CHANNEL = {"IndexSummaryMessage": "indexsummary", "IndexTickMessage": "trade.index", "TradeMessage": "trade",
            "ForeignRoomMessage": "room", "QuoteMessage": "quote", "IntervalMessage": "candle",
            "MarketFlagMessage": "market.flag", "MarketStatusMessage": "market", "MarketDataMessage": "market"}


def _jsonable(v: Any) -> Any:
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def to_row(msg: Any, ts=None) -> Optional[Dict]:
    """Tin từ SDK (dataclass hoặc dict) → một dòng raw_stream."""
    ts = ts or now_vn().replace(tzinfo=None)
    if dataclasses.is_dataclass(msg) and not isinstance(msg, type):
        name = type(msg).__name__
        body = _jsonable(dataclasses.asdict(msg))
    elif isinstance(msg, dict):
        if msg.get("method") or msg.get("channel") == "HEARTBEAT":       # xác nhận subscribe / heartbeat
            return None
        name = "dict"
        body = _jsonable(msg)
    else:
        return None
    channel = _CHANNEL.get(name) or str(body.get("type") or body.get("topic") or name)
    inner = body.get("data") if isinstance(body.get("data"), dict) else {}
    sym = body.get("symbol") or body.get("index") or inner.get("symbol") or inner.get("index")
    return {"recv_ts": ts, "session_date": ts.date(), "channel": channel, "symbol": (str(sym).upper() if sym else None),
            "source": "SSI", "payload": json.dumps(body, ensure_ascii=False, default=str)}


def symbols_to_watch() -> List[str]:
    vn30 = db.query_df("SELECT symbol FROM dim_universe WHERE universe='VN30'")
    if vn30.empty:
        vn30 = db.query_df("SELECT DISTINCT symbol FROM raw_index_components WHERE index_code='VN30'")
    from src.analytics.watchlist_impact import get_watchlist
    return sorted(set(vn30["symbol"].tolist() + list(get_watchlist())))


class Recorder:
    def __init__(self, flush_rows: Optional[int] = None):
        self.buf: List[Dict] = []
        self.lock = threading.Lock()
        self.flush_rows = int(flush_rows or get("stream.flush_rows", 200))
        self.silence = float(get("stream.silence_sec", 120))
        self.last_msg = time.monotonic()
        self.n = 0
        self.degraded = False
        self.keep: Optional[set] = None          # mã lưu nguyên văn vào raw_stream (None = lưu mọi tin)
        self.state: Dict[str, Dict[str, Dict]] = {"trade": {}, "room": {}, "indexsummary": {}}
        self.started = now_vn().replace(tzinfo=None)  # lúc bắt đầu nhận luồng: bật sau giờ mở cửa → khối ngoại chỉ có một phần

    def snapshot(self) -> Dict[str, Dict[str, Dict]]:
        with self.lock:
            out = {k: dict(v) for k, v in self.state.items()}
        out["_meta"] = {"started": self.started.isoformat(timespec="seconds")}
        return out

    def on_data(self, msg: Any) -> None:
        row = to_row(msg)
        if row is None:
            return
        ch, sym = row["channel"], row["symbol"]
        if ch in self.state and sym:
            try:
                body = json.loads(row["payload"])
                body = body.get("data") if ch == "indexsummary" and isinstance(body.get("data"), dict) else body
                with self.lock:
                    self.state[ch][sym] = body
            except Exception:  # noqa: BLE001
                pass
        store = self.keep is None or ch in ("indexsummary", "trade.index", "market", "market.flag") or sym in self.keep
        if ch == "quote" and self.keep is not None:
            store = False
        with self.lock:
            self.n += 1
            self.last_msg = time.monotonic()
            if store:
                self.buf.append(row)
            full = len(self.buf) >= self.flush_rows
        if full:
            self.flush()

    def flush(self) -> int:
        with self.lock:
            rows, self.buf = self.buf, []
        if rows:
            try:
                db.append("raw_stream", pd.DataFrame(rows))
            except Exception as exc:  # noqa: BLE001 – không mất tin: trả lại bộ đệm
                log.warning("Ghi raw_stream lỗi (%s) – giữ lại %d tin", exc, len(rows))
                with self.lock:
                    self.buf = rows + self.buf
                return 0
        return len(rows)

    def check_silence(self) -> None:
        quiet = time.monotonic() - self.last_msg
        if in_matching() and quiet > self.silence and not self.degraded:   # nghỉ trưa im lặng là bình thường
            self.degraded = True
            msg = f"Luồng WebSocket SSI im lặng {int(quiet)} giây trong phiên"
            log.warning(msg)
            db.set_source_status("SSI", "degraded", msg, ok=False)
            db.append("source_events", pd.DataFrame([{"ts": now_vn().replace(tzinfo=None), "from_source": "SSI",
                                                      "to_source": "SSI", "reason": msg}]))
            try:
                from src.bot.jobs import data_incident
                data_incident(msg)
            except Exception as exc:  # noqa: BLE001
                log.warning("Không gửi được thông báo sự cố: %s", exc)
        elif self.degraded and quiet < self.silence:
            self.degraded = False
            db.set_source_status("SSI", "ok", "Luồng WebSocket SSI hoạt động trở lại")


_NEO: Dict = {"client": None}


def neo_state() -> Optional[Dict]:
    """Số liệu phiên hiện tại từ VPBankS NEO (dự phòng khi SSI đứt) ở dạng trạng thái luồng; None nếu chưa cấu hình/lỗi."""
    if not bool(get("neo.enabled", True)):
        return None
    from src.neo_api import neo_client as nc
    if not nc.configured():
        return None
    try:
        c = _NEO["client"] or nc.NEOClient()
        _NEO["client"] = c
        prev = db.query_df("SELECT symbol, close FROM fact_daily_stock WHERE trade_date = "
                           "(SELECT MAX(trade_date) FROM fact_daily_stock)")
        st = c.snapshot_state(dict(zip(prev["symbol"], prev["close"])) if not prev.empty else None)
        if len(st.get("trade", {})) < 50 or "VNINDEX" not in st.get("indexsummary", {}):
            log.warning("NEO trả quá ít dữ liệu (%d mã) – chưa dùng được", len(st.get("trade", {})))
            return None
        db.set_source_status("NEO", "ok", f"NEO dự phòng: {len(st['trade'])} mã HOSE")
        return st
    except Exception as exc:  # noqa: BLE001 – dự phòng lỗi không làm dừng bộ ghi
        log.warning("Nguồn dự phòng NEO lỗi: %s", exc)
        try:
            db.set_source_status("NEO", "error", str(exc)[:200])
        except Exception:  # noqa: BLE001
            pass
        return None


def _neo_session() -> Optional[Dict]:
    """SSI WebSocket không kết nối được: dựng số tạm tính từ NEO (~2 phút/lần), 15:05 chốt phiên bằng NEO.
    NEO cũng không gọi được (vd. IP động chưa được VPBankS cấp quyền) → trả None ngay để bộ ghi dừng như cũ và
    bot/web bật lại SSI – không giữ khóa bộ ghi cả phiên chờ NEO."""
    from src.data import live
    every = float(get("stream.live_build_sec", 120))
    max_fail = int(get("neo.max_consecutive_failures", 3))
    st = neo_state()
    if not st:
        log.warning("SSI lỗi và VPBankS NEO cũng không gọi được – trả lại cho cơ chế tự bật lại SSI")
        return None
    db.set_source_status("SSI", "error", "Không kết nối được SSI WebSocket – đang dùng VPBankS NEO dự phòng")
    log.warning("SSI WebSocket không kết nối được – chuyển sang VPBankS NEO cho phiên hôm nay")
    n, last, fails = 0, None, 0
    while in_recorder_window():
        fails = 0 if st else fails + 1
        if fails >= max_fail:                     # NEO đứt liên tiếp → thôi dự phòng, để SSI được bật lại
            log.warning("VPBankS NEO lỗi %d lần liên tiếp – dừng dự phòng", fails)
            return None
        if st and in_session():
            try:
                if live.build(st):
                    n += 1
                    _publish_live()
            except Exception as exc:  # noqa: BLE001
                log.warning("Dựng phiên tạm tính từ NEO lỗi: %s", exc)
        last = st or last
        time.sleep(every)
        st = neo_state()
    if now_vn().strftime("%H:%M") >= get("session.close", "15:00"):
        st = neo_state() or last
        if st:
            close_from_stream(st)
    return {"messages": 0, "source": "NEO", "builds": n}


def _sdk():
    try:
        from ssi_sdk import Auth, Config, Stream  # type: ignore
    except ImportError:
        raise SystemExit("Chưa cài SDK chính thức của SSI: pip install ssi-sdk")
    return Auth, Config, Stream


def run(seconds: Optional[float] = None, symbols: Optional[List[str]] = None) -> Dict:
    """Ghi luồng đến hết cửa sổ ghi (hoặc `seconds` giây). Trả thống kê {messages, by_channel}."""
    Auth, Config, Stream = _sdk()
    if not (env("SSI_API_KEY") and env("SSI_API_SECRET")):
        raise SystemExit("Thiếu SSI_API_KEY / SSI_API_SECRET trong .env")
    db.init_schema()
    if seconds is None and symbols is None:
        _wait_for_window()                             # Task Scheduler/đăng nhập bật lúc 08:50 hoặc sớm hơn: chờ, không thoát
    if seconds is None and not in_recorder_window():
        log.info("Ngoài cửa sổ ghi %s–%s – không ghi luồng.", get("session.recorder_start"), get("session.recorder_end"))
        if symbols is None and now_vn().weekday() < 5 and now_vn().strftime("%H:%M") >= get("session.recorder_end", "15:05"):
            post_close_update()                       # máy bật sau giờ đóng cửa: vẫn tự lấy số liệu cuối ngày
        return {"messages": 0, "skipped": True}
    if seconds is None and not _claim_lock():
        log.info("Đã có bộ ghi luồng khác đang chạy hôm nay – thoát.")
        return {"messages": 0, "skipped": True, "reason": "running"}
    _keep_awake(True)                                  # máy không tự ngủ khi đang ghi luồng (Windows)
    syms = symbols if symbols is not None else symbols_to_watch()
    rec = Recorder()
    cfg = Config(api_key=env("SSI_API_KEY"), api_secret=env("SSI_API_SECRET"), api_url=ssi_base_url(),
                 streaming_url=ssi_stream_url(), log_level=env("LOG_LEVEL", "INFO") or "INFO")
    t_end = time.monotonic() + seconds if seconds else None
    try:
        return _run_stream(Auth, Stream, cfg, rec, syms, symbols, seconds, t_end)
    except Exception as exc:  # noqa: BLE001 – SSI đứt hẳn (xác thực/kết nối) → dự phòng NEO
        log.warning("Luồng SSI lỗi: %s", exc)
        if seconds is None and symbols is None and in_recorder_window():
            from src.neo_api import neo_client as nc
            if bool(get("neo.enabled", True)) and nc.configured():
                out = _neo_session()
                if out is not None:
                    _keep_awake(False)
                    post_close_update()
                    return out
        raise


def _run_stream(Auth, Stream, cfg, rec, syms, symbols, seconds, t_end) -> Dict:
    """Ghi luồng SSI WebSocket (phần thân cũ của run)."""
    with Auth(cfg) as auth:
        auth.authenticate()                                   # dữ liệu thị trường: không cần OTP
        with Stream(auth) as stream:
            s = stream.streaming
            s.on_data = rec.on_data
            s.connect()
            s.subscribe_index_summary(INDEXES)
            s.subscribe_index_trade(["VNINDEX", "VN30"])
            live_on = bool(get("stream.live_build", True)) and symbols is None
            hose: List[str] = []
            if live_on:
                from ssi_sdk.enums import Board  # type: ignore
                from src.data import live
                hose = live.hose_symbols()
                rec.keep = set(syms)
                s.subscribe_board([Board.HOSE])                  # trade + quote cả sàn (chỉ giữ trạng thái mới nhất)
                for i in range(0, len(hose), 100):
                    s.subscribe_symbol_room(hose[i:i + 100])     # khối ngoại & room từng mã HOSE
            elif syms:
                s.subscribe_symbol_room(syms)
                s.subscribe_symbol_trade(syms)
            db.set_source_status("SSI", "ok", f"WebSocket V3 đã kết nối · {len(hose) or len(syms)} mã")
            log.info("Đang ghi luồng SSI V3: %d chỉ số, %d mã lưu nguyên văn, %d mã HOSE theo dõi trạng thái",
                     len(INDEXES), len(syms), len(hose))
            last_flush = time.monotonic()
            every = float(get("stream.live_build_sec", 120))
            last_build = time.monotonic() - every + 20          # lượt dựng đầu tiên sau ~20 giây nhận luồng
            builder: Optional[threading.Thread] = None
            restart = False

            def _build(force: bool = False) -> None:
                try:
                    from src.data import live
                    if force or in_session():
                        state = rec.snapshot()
                        if rec.degraded:                  # SSI im lặng > silence_sec → lượt này lấy số liệu từ NEO
                            state = neo_state() or state
                        if live.build(state):
                            _publish_live()
                except Exception as exc:  # noqa: BLE001 – lượt sau thử lại
                    log.warning("Dựng phiên tạm tính lỗi: %s", exc)

            try:
                while True:
                    time.sleep(2)
                    if time.monotonic() - last_flush > 10:
                        rec.flush()
                        last_flush = time.monotonic()
                    if live_on and time.monotonic() - last_build >= every and not (builder and builder.is_alive()):
                        builder = threading.Thread(target=_build, daemon=True)
                        builder.start()
                        last_build = time.monotonic()
                    rec.check_silence()
                    quiet = time.monotonic() - rec.last_msg
                    if (t_end is None and in_matching()               # máy ngủ / mất mạng: kết nối cũ không tự sống lại
                            and quiet > float(get("stream.restart_after_sec", 420))):
                        log.warning("Luồng im lặng %.0f phút – thoát để bộ ghi được bật lại với kết nối mới", quiet / 60)
                        restart = True
                        break
                    if t_end is not None:
                        if time.monotonic() >= t_end:
                            break
                    elif not in_recorder_window():
                        break
            except KeyboardInterrupt:
                log.info("Dừng theo yêu cầu")
            finally:
                rec.flush()
                if live_on and t_end is None and not restart:   # lượt dựng cuối với giá chốt sau ATC
                    if builder and builder.is_alive():
                        builder.join(timeout=120)
                    _build(force=True)
                    if now_vn().strftime("%H:%M") >= get("session.close", "15:00"):
                        state = rec.snapshot()
                        if rec.degraded:                  # SSI im lặng tới cuối phiên → chốt bằng NEO nếu có
                            state = neo_state() or state
                        close_from_stream(state)  # chốt phiên vào kho chính → đủ kết quả trước 15:15
                try:
                    s.disconnect()
                except Exception:  # noqa: BLE001
                    pass
    by = db.query_df("SELECT channel, COUNT(*) n FROM raw_stream WHERE session_date = ? GROUP BY 1",
                     [now_vn().date()])
    out = {"messages": rec.n, "by_channel": dict(zip(by.get("channel", []), by.get("n", [])))}
    log.info("Kết thúc ghi luồng: %s", out)
    _keep_awake(False)
    if seconds is None and symbols is None:
        post_close_update()
    return out


def _wait_for_window(max_wait_h: float = 4.0) -> None:
    """Ngày giao dịch, bộ ghi được bật trước giờ mở cửa sổ ghi (08:55): ngủ tới giờ rồi ghi tiếp.
    Trước đây bộ ghi thoát ngay ("ngoài cửa sổ ghi") → cả ngày không có số liệu trong phiên lẫn số đóng cửa (27/11/2026)."""
    start = str(get("session.recorder_start", "08:55"))
    t0 = time.monotonic()
    announced = False
    while now_vn().weekday() < 5 and now_vn().strftime("%H:%M") < start and time.monotonic() - t0 < max_wait_h * 3600:
        if not announced:
            log.info("Chưa tới giờ ghi luồng (%s) – chờ, không thoát", start)
            announced = True
        _keep_awake(True)
        time.sleep(20)


def _keep_awake(on: bool) -> None:
    """Giữ máy thức trong lúc ghi luồng. Máy đời mới dùng Modern Standby (S0) – chỉ ES_SYSTEM_REQUIRED là chưa đủ, nên
    kèm ES_AWAYMODE_REQUIRED và một 'power request' kiểu SYSTEM. Người dùng chủ động gập máy/bấm ngủ thì vẫn ngủ:
    lúc đó luồng dừng, bộ ghi tự thoát sau stream.restart_after_sec và được bật lại bằng kết nối mới."""
    if sys.platform != "win32":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040
    try:
        k = ctypes.windll.kernel32
        if on:
            if not k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED):
                k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)   # máy không hỗ trợ away mode
        else:
            k.SetThreadExecutionState(ES_CONTINUOUS)
    except Exception as exc:  # noqa: BLE001
        log.debug("SetThreadExecutionState bỏ qua: %s", exc)
    try:                                   # Modern Standby: power request mới thực sự giữ hệ thống chạy
        _power_request(on)
    except Exception as exc:  # noqa: BLE001
        log.debug("PowerSetRequest bỏ qua: %s", exc)


_POWER = {"h": None}


def _power_request(on: bool) -> None:
    import ctypes
    import ctypes.wintypes as wt

    k = ctypes.windll.kernel32
    if not on:
        if _POWER["h"]:
            k.PowerClearRequest(_POWER["h"], 0)      # PowerRequestSystemRequired
            k.CloseHandle(_POWER["h"])
            _POWER["h"] = None
        return
    if _POWER["h"]:
        return

    class _CTX(ctypes.Structure):
        _fields_ = [("Version", wt.ULONG), ("Flags", wt.ULONG), ("Reason", wt.LPCWSTR)]

    ctx = _CTX(0, 0x00000001, "FTSE Flow Radar đang ghi luồng SSI trong phiên")   # SIMPLE_STRING
    k.PowerCreateRequest.restype = wt.HANDLE
    h = k.PowerCreateRequest(ctypes.byref(ctx))
    if h and h != wt.HANDLE(-1).value and k.PowerSetRequest(h, 0):
        _POWER["h"] = h


def _lock_held_by_other(lock, today: str) -> bool:
    """Khóa bộ ghi đang có chủ: cùng ngày và tiến trình ghi khóa vẫn sống. pid trong khóa có thể là tiến trình CHA
    (python.exe của venv trên Windows chỉ là trình khởi chạy, tiến trình Python thật là con của nó) → coi là chính mình."""
    import os
    from src.data import autoupdate
    for _ in range(10):                      # tệp khóa vừa tạo có thể còn rỗng vài mili giây – chờ chủ ghi pid vào
        try:
            txt = lock.read_text(encoding="utf-8").strip()
        except OSError:
            return False                     # khóa biến mất giữa chừng → coi như trống, giành lại
        if "pid=" in txt:
            try:
                pid = int(txt.split("pid=")[-1])
            except ValueError:
                return False
            if pid in (os.getpid(), os.getppid()):
                return False
            return txt.startswith(today) and autoupdate._pid_alive(pid)
        time.sleep(0.2)
    return True                              # rỗng suốt 2 giây: thà bỏ lượt còn hơn chạy trùng hai bộ ghi


def _claim_lock() -> bool:
    """Giành data/.recorder.lock = 'ngày pid=…' (bộ ghi chạy từ Task Scheduler, app hoặc bot đều dùng chung một khóa).
    Tạo tệp bằng O_EXCL – thao tác nguyên tử của hệ điều hành – nên hai bộ ghi bật cùng lúc chỉ một cái giành được.
    Kiểu đọc-rồi-ghi trước đây có kẽ hở: 22/12/2026 hai bộ ghi bật cách nhau 2 giây, cả hai cùng thấy khóa của phiên
    trước nên cùng chạy, giành nhau data/live_build.duckdb (65 lượt "Dựng phiên tạm tính lỗi") và gửi trùng cảnh báo."""
    import os
    from src.data import autoupdate
    lock = autoupdate.REC_LOCK
    today = now_vn().strftime("%Y-%m-%d")
    for _ in range(2):                       # lượt 2 dành cho trường hợp vừa dọn được khóa cũ
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _lock_held_by_other(lock, today):
                return False
            try:
                lock.unlink()                # khóa cũ (khác ngày hoặc tiến trình đã tắt) → dọn rồi giành lại
            except OSError:
                pass
            continue
        except Exception as exc:  # noqa: BLE001
            log.warning("Không ghi được khóa bộ ghi: %s", exc)
            return True                      # không khóa được thì vẫn ghi, đừng để mất cả phiên vì cái khóa
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"{today} pid={os.getpid()}")
        return True
    return False


def close_from_stream(state: Dict) -> Optional[Dict]:
    """15:05: ghi phiên chốt từ luồng WebSocket vào kho chính (nguồn SSI-WS) rồi tính lại toàn bộ chỉ báo + kiểm định
    (bỏ bảng độ vững để kịp 15:15). Bản REST chính thức của SSI thay thế sau đó (post_close_update)."""
    from src.data import live, rebuild_all, updater
    t0 = time.time()
    try:
        res = live.promote(state)
        if not res:
            return None
        try:                                          # giữ chuỗi diễn biến trong phiên vào kho chính
            from src.data import intraday_flow as itf
            itf.persist_live_to_main(live.LIVE_DB, now_vn().date())
        except Exception as exc:  # noqa: BLE001
            log.warning("Không lưu được chuỗi trong phiên: %s", exc)
        with updater.update_lock():
            out = rebuild_all.main(robustness=False)
        log.info("Đã tính xong phiên %s từ số liệu chốt WebSocket trong %.0f giây (hash %s)", now_vn().date(),
                 time.time() - t0, out.get("hash"))
        _publish()                                    # bản công khai có giá đóng cửa ngay (~15:15), chưa chờ SSI REST
        return res
    except updater.Busy:
        log.warning("Đang có tiến trình cập nhật khác – bỏ qua chốt phiên từ luồng")
    except Exception as exc:  # noqa: BLE001
        log.warning("Chốt phiên từ luồng lỗi: %s", exc)
    return None


def _publish_live() -> None:
    """Đẩy số liệu tạm tính của hôm nay lên GitHub (mỗi ≥ 2 phút) – lỗi không làm dừng bộ ghi."""
    try:
        from tools.publish_data import publish_live
        r = publish_live()
        if r.get("state") not in ("wait", "disabled"):
            log.info("Đẩy số liệu trong phiên: %s", r)
    except Exception as exc:  # noqa: BLE001
        log.warning("Không đẩy được số liệu trong phiên: %s", exc)


def _publish() -> None:
    """Đẩy phần dữ liệu mới lên GitHub (tools/publish_data.py) – lỗi không làm dừng bộ ghi."""
    try:
        from tools.publish_data import auto_publish
        log.info("Đẩy dữ liệu lên GitHub: %s", auto_publish())
    except Exception as exc:  # noqa: BLE001
        log.warning("Không đẩy được dữ liệu lên GitHub: %s", exc)


def post_close_update(poll_sec: int = 90, until: str = "18:30") -> str:
    """Sau đóng cửa: hỏi SSI REST mỗi `poll_sec` giây, có số liệu chính thức của hôm nay thì tải và dựng lại ngay.

    Số liệu cuối ngày (securitiesSummary, indexSummary) SSI công bố sau giờ đóng cửa một khoảng không cố định; trong lúc
    chờ, web vẫn hiển thị phiên tạm tính với giá chốt sau ATC. Bản chính thức thay thế ngay khi dựng xong.
    """
    from src.data import updater
    from src.bot.intraday import _client
    today = now_vn().date()
    while now_vn().strftime("%H:%M") < until:
        try:
            if not updater.is_behind():
                _publish()
                return "up_to_date"
            c = _client()
            ready = bool(c.index_summary("VNINDEX", today)) and bool(c.securities_summary("FPT", today, today))
            if ready:
                log.info("SSI đã công bố số liệu cuối ngày %s – tải và dựng lại ngay", today)
                try:                                  # chạy ngay trong tiến trình này (không qua autoupdate: hàm đó
                    r = updater.update()              # thấy chính bộ ghi đang chạy nên sẽ bỏ qua)
                    log.info("Cập nhật cuối ngày xong: %s, dữ liệu tới %s", r.get("status"), r["after"]["indicators"])
                    _publish()                        # bản công khai trên mạng có phiên mới ngay
                    # SSI có thể điều chỉnh số cuối ngày sau đó → 18:05 tải lại phiên một lần (updater.refresh_recent)
                    while now_vn().strftime("%H:%M") < "18:05":
                        time.sleep(60)
                    r = updater.update()
                    log.info("Tải lại sau 18:00: %s", r.get("status"))
                    _publish()
                    return str(r.get("status"))
                except updater.Busy:                  # tiến trình khác đang cập nhật → chờ lượt sau
                    time.sleep(poll_sec)
                    continue
            log.info("SSI chưa có số liệu cuối ngày %s – thử lại sau %d giây", today, poll_sec)
        except Exception as exc:  # noqa: BLE001
            log.warning("Kiểm tra số liệu cuối ngày lỗi: %s", exc)
        time.sleep(poll_sec)
    # quá giờ chờ (máy bật muộn, hoặc SSI công bố muộn): nếu kho vẫn thiếu phiên thì thử tải một lần – buổi tối SSI
    # thường đã có số cuối ngày; trước đây hàm trả "timeout" ngay mà không tải gì
    try:
        if updater.is_behind():
            r = updater.update()
            log.info("Cập nhật cuối ngày (muộn): %s, dữ liệu tới %s", r.get("status"), r["after"]["indicators"])
            _publish()
            return str(r.get("status"))
        _publish()
        return "up_to_date"
    except Exception as exc:  # noqa: BLE001
        log.warning("Cập nhật cuối ngày (muộn) lỗi: %s", exc)
    return "timeout"


def imbalance_from_stream(session_date) -> pd.DataFrame:
    """Mất cân bằng mua/bán chủ động (BU − SD)/(BU + SD) theo mã từ kênh trade đã ghi (side B → BU, S → SD)."""
    df = db.query_df("SELECT payload FROM raw_stream WHERE channel = 'trade' AND session_date = ?", [session_date])
    rows = []
    for p in df.get("payload", []):
        try:
            c = json.loads(p)
            side = {"B": "BU", "S": "SD"}.get(str(c.get("side", "")).upper(), str(c.get("side", "")).upper())
            rows.append({"symbol": c.get("symbol"), "side": side, "vol": float(c.get("quantity") or 0)})
        except (ValueError, AttributeError, TypeError):
            continue
    return active_imbalance(pd.DataFrame(rows))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, help="Ghi thử trong N giây (bỏ qua cửa sổ giờ)")
    a = ap.parse_args()
    print(run(seconds=a.seconds))
