"""Nguồn dự phòng VPBankS NEO: chuyển đổi số liệu, xác thực, dựng phiên không cần SSI REST, bộ ghi tự chuyển khi SSI đứt.
Không gọi mạng thật (phiên HTTP giả)."""
import json

import pytest

from src.neo_api import neo_client as nc


def _stock(sym, close, ref, vol=1000, val=None, fb=5e8, fs=2e8):
    return {"symbol": sym, "stockType": "ST", "closePrice": close, "refPrice": ref, "ceilingPrice": ref * 1.07,
            "floorPrice": ref * 0.93, "openPrice": ref, "highPrice": close, "lowPrice": ref, "totalTradingVolume": vol,
            "totalTradingValue": val if val is not None else close * vol, "foreignBuyVolume": 10, "foreignSellVolume": 4,
            "foreignBuyValue": fb, "foreignSellValue": fs, "foreignRemain": 1e6, "foreignRoom": 2e6}


INDEXES = [{"indexCode": "VNINDEX", "indexValue": 1653.9, "indexChange": 24.22, "indexPercentChange": 1.49, "advances": 218,
            "declines": 92, "noChange": 59, "numberOfCe": 5, "numberOfFl": 1, "totalVolume": 4.6e8, "totalValue": 1.3e13},
           {"indexCode": "VN30", "indexValue": 1753.5, "indexChange": 24.65, "indexPercentChange": 1.43}]


def test_to_state_maps_fields_and_marks_source():
    st = nc.to_state([_stock("FPT", 100500, 100000)], INDEXES)
    t, r, i = st["trade"]["FPT"], st["room"]["FPT"], st["indexsummary"]["VNINDEX"]
    assert t["price"] == 100500 and t["total_volume"] == 1000 and t["avg"] == pytest.approx(100500)
    assert t["ref"] == 100000 and t["trading_time"][:4].isdigit()
    assert r["buy_value"] == 5e8 and r["sell_value"] == 2e8 and r["total_room"] == 2e6
    assert i["v"] == 1653.9 and i["adv"] == 218 and i["cr"] == 1.49
    assert st["_meta"]["source"] == "NEO" and st["_meta"]["started"][11:16] <= "09:00"   # khối ngoại lũy kế cả ngày


def test_to_state_rescales_prices_quoted_in_thousands():
    st = nc.to_state([_stock("FPT", 100.5, 100.0)], INDEXES, ref_prices={"FPT": 100000})
    assert st["trade"]["FPT"]["price"] == pytest.approx(100500)
    assert st["trade"]["FPT"]["ref"] == pytest.approx(100000)


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._b = code, body

    def json(self):
        return self._b


class _Sess:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.responses.pop(0)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.responses.pop(0)


def _jwt(exp):
    import base64
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{b({'alg': 'none'})}.{b({'exp': exp})}.sig"


def test_token_from_env_used_as_bearer(monkeypatch):
    import time
    tok = _jwt(time.time() + 3600)
    monkeypatch.setattr(nc, "env", lambda k, d=None: {"NEO_ACCESS_TOKEN": tok}.get(k, d))
    s = _Sess([_Resp(200, {"status": 1, "data": INDEXES})])
    c = nc.NEOClient(session=s, sleep=lambda x: None)
    assert c.index_detail()[0]["indexCode"] == "VNINDEX"
    assert s.calls[0][2]["headers"]["Authorization"] == f"Bearer {tok}"
    assert s.calls[0][2]["headers"]["x-device"]                       # header bắt buộc theo tài liệu NEO


def test_expired_token_without_login_gives_clear_error(monkeypatch):
    import time
    monkeypatch.setattr(nc, "env", lambda k, d=None: {"NEO_ACCESS_TOKEN": _jwt(time.time() - 10)}.get(k, d))
    c = nc.NEOClient(session=_Sess([]), sleep=lambda x: None)
    with pytest.raises(nc.NEOAuthError, match="hết hạn"):
        c.index_detail()


def test_login_then_retry_on_401(monkeypatch):
    monkeypatch.setattr(nc, "env", lambda k, d=None: {"NEO_USERNAME": "116C000001", "NEO_PASSWORD": "x"}.get(k, d))
    s = _Sess([_Resp(200, {"status": 1, "data": {"access_token": "A1", "expires_in": 10800}}),
               _Resp(401, {"status": 0, "message": "token expired"}),
               _Resp(200, {"status": 1, "data": {"access_token": "A2", "expires_in": 10800}}),
               _Resp(200, {"status": 1, "data": {"content": [_stock("FPT", 100500, 100000)]}})])
    c = nc.NEOClient(session=s, sleep=lambda x: None)
    rows = c.stock_detail(page_size=1000)
    assert rows[0]["symbol"] == "FPT"
    assert [m for m, *_ in s.calls] == ["POST", "GET", "POST", "GET"]   # đăng nhập lại một lần khi token bị từ chối


def test_ip_not_registered_is_reported(monkeypatch):
    import time
    monkeypatch.setattr(nc, "env", lambda k, d=None: {"NEO_ACCESS_TOKEN": _jwt(time.time() + 3600)}.get(k, d))
    s = _Sess([_Resp(401, {"status": 0, "message": "Invalid role or IP address"})])
    with pytest.raises(nc.NEOAuthError, match="IP"):
        nc.NEOClient(session=s, sleep=lambda x: None).index_detail()


def test_live_rows_from_neo_do_not_call_ssi(monkeypatch):
    from src.data import live
    monkeypatch.setattr(live, "hose_symbols", lambda: ["FPT", "VCB"])
    monkeypatch.setattr(live, "_master", lambda d: (_ for _ in ()).throw(AssertionError("không được gọi SSI REST")))
    monkeypatch.setattr(live, "_bars", lambda *a: (_ for _ in ()).throw(AssertionError("không được gọi SSI REST")))
    monkeypatch.setattr(live, "_bootstrap", lambda *a: (_ for _ in ()).throw(AssertionError("không được gọi SSI REST")))
    import pandas as pd
    monkeypatch.setattr(live.db, "query_df", lambda *a, **k: pd.DataFrame(columns=["symbol", "close", "remain", "room"]))
    st = nc.to_state([_stock("FPT", 100500, 100000), _stock("VCB", 61000, 60000)], INDEXES)
    today = pd.Timestamp.today().date()
    s = live.stock_rows(st, today)
    assert set(s["source"]) == {"NEO"} and s.set_index("symbol").loc["FPT", "ref"] == 100000
    assert s.set_index("symbol").loc["FPT", "fb"] == 5e8
    ix = live.index_rows(st, today)
    assert set(ix["source"]) == {"NEO"} and "VNINDEX" in set(ix["index_code"])


def _ssi_down(monkeypatch):
    from src.data import recorder_ssi as rs

    class _Boom:
        def __init__(self, *a, **k):
            raise ConnectionError("SSI WebSocket down")

    class _Cfg:
        def __init__(self, **kw):
            pass

    monkeypatch.setattr(rs, "_sdk", lambda: (_Boom, _Cfg, object))
    for k, v in {"env": lambda k, d=None: "x", "in_recorder_window": lambda: True, "_wait_for_window": lambda *a: None,
                 "_claim_lock": lambda: True, "_keep_awake": lambda on: None, "symbols_to_watch": lambda: [],
                 "post_close_update": lambda *a, **k: "ok"}.items():
        monkeypatch.setattr(rs, k, v)
    monkeypatch.setattr(rs.db, "init_schema", lambda *a, **k: None)
    monkeypatch.setattr(nc, "configured", lambda: True)
    return rs


def test_neo_unreachable_falls_back_to_old_ssi_restart(monkeypatch):
    """NEO bị chặn IP: không giữ bộ ghi chờ NEO – lỗi SSI được ném ra để bot/web bật lại SSI như trước."""
    rs = _ssi_down(monkeypatch)
    monkeypatch.setattr(rs, "neo_state", lambda: None)
    with pytest.raises(ConnectionError):
        rs.run()


def test_neo_stops_after_consecutive_failures(monkeypatch):
    rs = _ssi_down(monkeypatch)
    seq = iter([{"trade": {}}, None, None, None, None])
    monkeypatch.setattr(rs, "neo_state", lambda: next(seq))
    monkeypatch.setattr(rs, "in_session", lambda: False)
    monkeypatch.setattr(rs.time, "sleep", lambda x: None)
    monkeypatch.setattr(rs.db, "set_source_status", lambda *a, **k: None)
    with pytest.raises(ConnectionError):
        rs.run()


def test_recorder_switches_to_neo_when_ssi_stream_fails(monkeypatch):
    from src.data import recorder_ssi as rs

    class _Boom:
        def __init__(self, *a, **k):
            raise ConnectionError("SSI WebSocket down")

    class _Cfg:
        def __init__(self, **kw):
            pass

    monkeypatch.setattr(rs, "_sdk", lambda: (_Boom, _Cfg, object))
    monkeypatch.setattr(rs, "env", lambda k, d=None: "x")
    monkeypatch.setattr(rs, "in_recorder_window", lambda: True)
    monkeypatch.setattr(rs, "_wait_for_window", lambda *a: None)
    monkeypatch.setattr(rs, "_claim_lock", lambda: True)
    monkeypatch.setattr(rs, "_keep_awake", lambda on: None)
    monkeypatch.setattr(rs, "symbols_to_watch", lambda: [])
    monkeypatch.setattr(rs, "post_close_update", lambda *a, **k: "ok")
    monkeypatch.setattr(rs.db, "init_schema", lambda *a, **k: None)
    monkeypatch.setattr(nc, "configured", lambda: True)
    monkeypatch.setattr(rs, "_neo_session", lambda: {"source": "NEO", "builds": 3})
    assert rs.run() == {"source": "NEO", "builds": 3}
