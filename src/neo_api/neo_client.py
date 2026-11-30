"""
VPBankS NEO API – nguồn DỰ PHÒNG cho số liệu trong phiên khi SSI FastConnect đứt (ưu tiên SSI).

Theo tài liệu chính thức https://neoinvest.vpbanks.com.vn/neo-openapi/docs (đọc ngày 30/11/2026):
  • Xác thực: POST https://external.vpbanks.com.vn/auth/token {"username","password"} → data.access_token (JWT, hạn 10.800 giây
    = 3 giờ), data.refresh_token. Mọi yêu cầu kèm header Authorization: Bearer <JWT>, x-device, x-devicetype.
  • IP whitelist bắt buộc (chỉ IP đã đăng ký với VPBankS) – giống SSI, máy chủ đám mây không gọi được.
  • Giới hạn 5 yêu cầu/giây mỗi máy khách.
  • Dữ liệu dùng: GET /stock/stockDetail?marketCode=HOSE (cả sàn trong 1 trang 1000 mã: giá, KL, GTGD, khối ngoại mua/bán,
    room) và GET /market/marketIndexDetail?indexCode=ALL (giá trị chỉ số, thay đổi, số mã tăng/giảm/đứng/trần/sàn).
  • NEO chỉ có số liệu PHIÊN HIỆN TẠI (không có lịch sử) → lịch sử vẫn lấy từ SSI REST; NEO chỉ thay SSI cho phiên trong ngày.

Khóa trong .env: NEO_USERNAME + NEO_PASSWORD (tự lấy/làm mới token) hoặc NEO_ACCESS_TOKEN (dán JWT, sống 3 giờ).
Chỉ dùng API dữ liệu thị trường – KHÔNG gọi bất kỳ API tài khoản/đặt lệnh nào.
"""
from __future__ import annotations

import base64
import json
import threading
import time
from typing import Dict, List, Optional

import requests

from src.common.config import env, get
from src.common.logging import get_logger
from src.common.timeutil import now_vn

log = get_logger(__name__)

HEADERS = {"x-device": "ftse-flow-radar", "x-devicetype": "Chrome", "Accept": "application/json"}


class NEOError(RuntimeError):
    pass


class NEOAuthError(NEOError):
    pass


def _real(v: Optional[str]) -> bool:
    return bool(v) and not str(v).startswith("your_")


def configured() -> bool:
    """Có đủ thông tin để gọi NEO (tài khoản hoặc token)."""
    return (_real(env("NEO_USERNAME")) and _real(env("NEO_PASSWORD"))) or _real(env("NEO_ACCESS_TOKEN"))


def _jwt_exp(token: str) -> float:
    """Hạn của JWT (epoch giây) đọc từ phần payload; 0 nếu không đọc được (không kiểm chữ ký – chỉ để biết khi nào hết hạn)."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return float(json.loads(base64.urlsafe_b64decode(part)).get("exp", 0))
    except Exception:  # noqa: BLE001
        return 0.0


class NEOClient:
    name = "NEO"

    def __init__(self, session: Optional[requests.Session] = None, sleep=time.sleep):
        self.base = str(get("neo.base_url", "https://neoapi.vpbanks.com.vn/neo-api")).rstrip("/")
        self.auth_url = str(get("neo.auth_url", "https://external.vpbanks.com.vn/auth/token"))
        self.user, self.pwd = env("NEO_USERNAME"), env("NEO_PASSWORD")
        self.http = session or requests.Session()
        self.min_interval = 1.0 / float(get("neo.max_rps", 5))
        self.timeout = float(get("neo.timeout_sec", 20))
        self._sleep = sleep
        self._last = 0.0
        self._lock = threading.Lock()
        tok = env("NEO_ACCESS_TOKEN")
        self.jwt: Optional[str] = tok.strip().strip('"').strip("'") if _real(tok) else None
        self.jwt_exp = _jwt_exp(self.jwt) if self.jwt else 0.0

    # ── xác thực ──────────────────────────────────────────────────────────────
    def _has_login(self) -> bool:
        return _real(self.user) and _real(self.pwd)

    def login(self) -> str:
        if not self._has_login():
            raise NEOAuthError("Thiếu NEO_USERNAME / NEO_PASSWORD trong .env")
        r = self.http.post(self.auth_url, json={"username": self.user, "password": self.pwd},
                           headers={"Content-Type": "application/json"}, timeout=self.timeout)
        body = _json(r)
        data = (body or {}).get("data") or {}
        tok = data.get("access_token")
        if r.status_code != 200 or not tok:
            raise NEOAuthError(f"Đăng nhập NEO thất bại: HTTP {r.status_code} {(body or {}).get('message', '')}".strip())
        self.jwt = tok
        self.jwt_exp = time.time() + float(data.get("expires_in") or 10800)
        log.info("Đã lấy token NEO (hạn %d phút)", int((self.jwt_exp - time.time()) / 60))
        return tok

    def token(self) -> str:
        """Token còn hạn ≥ 2 phút; hết hạn thì đăng nhập lại (nếu có tài khoản), ngược lại báo lỗi rõ ràng."""
        if self.jwt and (self.jwt_exp == 0 or self.jwt_exp - time.time() > 120):
            return self.jwt
        if self._has_login():
            return self.login()
        raise NEOAuthError("NEO_ACCESS_TOKEN đã hết hạn (token chỉ sống 3 giờ) – dán token mới hoặc điền NEO_USERNAME/NEO_PASSWORD")

    # ── gọi API ───────────────────────────────────────────────────────────────
    def _throttle(self) -> None:
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()

    def get(self, path: str, params: Optional[Dict] = None, _retried: bool = False):
        self._throttle()
        hdr = {**HEADERS, "Authorization": f"Bearer {self.token()}"}
        try:
            r = self.http.get(f"{self.base}/{path.lstrip('/')}", params=params or {}, headers=hdr, timeout=self.timeout)
        except requests.RequestException as exc:
            raise NEOError(f"Mất kết nối NEO: {type(exc).__name__}") from exc
        body = _json(r)
        if r.status_code == 401:
            msg = (body or {}).get("message", "")
            if not _retried and self._has_login() and "ip" not in str(msg).lower():
                self.jwt = None                            # token hết hạn/bị thu hồi → đăng nhập lại một lần
                return self.get(path, params, _retried=True)
            raise NEOAuthError(f"NEO từ chối (401): {msg or 'token sai/hết hạn hoặc IP chưa đăng ký'}")
        if r.status_code == 429:
            self._sleep(1.0)
            if not _retried:
                return self.get(path, params, _retried=True)
        if r.status_code != 200 or body is None:
            raise NEOError(f"NEO lỗi HTTP {r.status_code}: {str((body or {}).get('message', ''))[:120]}")
        if body.get("status") not in (1, "1", True, None):
            raise NEOError(f"NEO trả lỗi {body.get('code')}: {str(body.get('message', ''))[:120]}")
        return body.get("data")

    def stock_detail(self, market: str = "HOSE", page_size: int = 1000) -> List[Dict]:
        out: List[Dict] = []
        for page in range(1, 6):                               # HOSE ~ 400 mã/1 trang; chặn vòng lặp vô hạn
            rows = _rows(self.get("/stock/stockDetail", {"marketCode": market, "stockType": "ST", "pageNo": page,
                                                         "pageSize": page_size}))
            out.extend(rows)
            if len(rows) < page_size:
                break
        return out

    def index_detail(self, code: str = "ALL") -> List[Dict]:
        return _rows(self.get("/market/marketIndexDetail", {"indexCode": code}))

    # ── chuyển sang trạng thái giống luồng SSI (src/data/live.build dùng lại nguyên chuỗi xử lý) ───────────────
    def snapshot_state(self, ref_prices: Optional[Dict[str, float]] = None) -> Dict[str, Dict]:
        return to_state(self.stock_detail("HOSE"), self.index_detail("ALL"), ref_prices)


def _json(r) -> Optional[Dict]:
    try:
        return r.json()
    except ValueError:
        return None


def _rows(data) -> List[Dict]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("content", "list", "items", "data", "records"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def _f(v) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None                                           # giá mua/bán có thể là "ATO"/"ATC"


INDEX_CODES = {"VNINDEX": "VNINDEX", "VN30": "VN30", "HNXINDEX": "HNXINDEX", "HNX": "HNXINDEX",
               "UPCOMINDEX": "UPCOMINDEX", "UPCOM": "UPCOMINDEX", "HNXUPCOMINDEX": "UPCOMINDEX"}


def to_state(stocks: List[Dict], indexes: List[Dict], ref_prices: Optional[Dict[str, float]] = None) -> Dict[str, Dict]:
    """stockDetail + marketIndexDetail của NEO → {"trade", "room", "indexsummary", "_meta"} cùng tên trường với trạng thái
    luồng SSI mà live.build/promote đọc. Số liệu NEO là LŨY KẾ TRONG NGÀY (khối ngoại đủ cả phiên, không thiếu như luồng
    bật muộn). Giá: nếu NEO trả theo nghìn đồng trong khi giá tham chiếu SSI theo đồng → nhân 1.000."""
    ts = now_vn().strftime("%Y-%m-%d %H:%M:%S")
    trade, room, idx = {}, {}, {}
    for s in stocks:
        sym = str(s.get("symbol") or "").strip().upper()
        if not sym or (s.get("stockType") and s.get("stockType") != "ST"):
            continue
        k = 1.0
        ref = _f(s.get("refPrice"))
        sref = (ref_prices or {}).get(sym)
        if ref and sref and sref > 1000 and ref < 1000:
            k = 1000.0
        px = lambda key: (lambda v: v * k if v else v)(_f(s.get(key)))  # noqa: E731
        vol, val = _f(s.get("totalTradingVolume")) or 0.0, _f(s.get("totalTradingValue")) or 0.0
        close = px("closePrice")
        if close:
            trade[sym] = {"symbol": sym, "price": close, "open": px("openPrice"), "high": px("highPrice"),
                          "low": px("lowPrice"), "total_volume": vol,
                          "ref": px("refPrice"), "ceiling": px("ceilingPrice"), "floor": px("floorPrice"),
                          "avg": (val / vol) if vol else close, "trading_time": ts}
        if any(s.get(x) is not None for x in ("foreignBuyValue", "foreignSellValue", "foreignRemain")):
            room[sym] = {"buy_quantity": _f(s.get("foreignBuyVolume")) or 0.0, "sell_quantity": _f(s.get("foreignSellVolume")) or 0.0,
                         "buy_value": _f(s.get("foreignBuyValue")) or 0.0, "sell_value": _f(s.get("foreignSellValue")) or 0.0,
                         "current_room": _f(s.get("foreignRemain")), "total_room": _f(s.get("foreignRoom"))}
    for d in indexes:
        code = INDEX_CODES.get(str(d.get("indexCode") or "").upper())
        if not code:
            continue
        idx[code] = {"v": _f(d.get("indexValue")), "c": _f(d.get("indexChange")), "cr": _f(d.get("indexPercentChange")),
                     "adv": _f(d.get("advances")), "dec": _f(d.get("declines")), "nc": _f(d.get("noChange")),
                     "ce": _f(d.get("numberOfCe")), "fl": _f(d.get("numberOfFl")),
                     "tq": _f(d.get("totalVolume")), "tv": _f(d.get("totalValue"))}
    return {"trade": trade, "room": room, "indexsummary": idx,
            "_meta": {"started": now_vn().strftime("%Y-%m-%dT08:00:00"), "source": "NEO"}}


def check() -> int:
    """`python -m src.neo_api.neo_client`: kiểm tra kết nối NEO bằng khóa trong .env (không in token)."""
    if not configured():
        print("Chưa cấu hình NEO: điền NEO_ACCESS_TOKEN (hoặc NEO_USERNAME + NEO_PASSWORD) vào .env rồi lưu.")
        return 1
    c = NEOClient()
    try:
        tok = c.token()
        exp = _jwt_exp(tok) or c.jwt_exp
        if exp:
            print(f"Token hợp lệ tới {time.strftime('%H:%M %d/%m/%Y', time.localtime(exp))} "
                  f"(còn {int((exp - time.time()) / 60)} phút)")
        ix = {d.get("indexCode"): d for d in c.index_detail("ALL")}
        v = ix.get("VNINDEX", {})
        print(f"VN-Index: {v.get('indexValue')} ({v.get('indexChange')}, {v.get('indexPercentChange')}%) · phiên: "
              f"{v.get('marketStatus')} · lúc {v.get('indexTime')} · tăng/giảm/đứng {v.get('advances')}/{v.get('declines')}/"
              f"{v.get('noChange')}")
        st = c.stock_detail("HOSE")
        nf = sum((float(s.get('foreignBuyValue') or 0) - float(s.get('foreignSellValue') or 0)) for s in st)
        print(f"Cổ phiếu HOSE: {len(st)} mã · khối ngoại ròng toàn sàn {nf / 1e9:,.1f} tỷ (theo đơn vị NEO trả về)")
        if st:
            x = st[0]
            print(f"Mẫu {x.get('symbol')}: giá {x.get('closePrice')} · tham chiếu {x.get('refPrice')} · "
                  f"KL {x.get('totalTradingVolume')} · ngày {x.get('tradingDate')}")
        print("NEO sẵn sàng làm nguồn dự phòng.")
        return 0
    except NEOError as exc:
        print(f"Lỗi NEO: {exc}")
        return 2


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(check())
