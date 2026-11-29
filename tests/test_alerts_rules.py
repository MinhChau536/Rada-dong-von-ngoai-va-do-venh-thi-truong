"""Quy tắc 9 (VN-Index biến động ≥ phân vị 95) và hạn mức tách riêng cảnh báo thị trường / watchlist."""
from datetime import datetime

import pandas as pd

from src.analytics import alerts


def _day(r=-3.42, dI=-57.8, cr5=0.56, z=0.27):
    return pd.Series({"trade_date": pd.Timestamp("2026-11-26"), "r_vni_pct": r, "dI": dI, "CR5": cr5, "z_NF_total": z,
                      "NF_total": -237e9, "pct_up": 12.6, "median_ret_pct": -2.0, "session_type": "broad_down",
                      "high_divergence": False, "D_pct250": 3.6})


LEAD = pd.DataFrame({"symbol": ["VIC", "VHM", "VCB"], "C": [-25.1, -3.6, -1.8], "side": ["neg"] * 3, "rank": [1, 2, 3]})
EMPTY_HIST = pd.DataFrame(columns=["status", "ts", "alert_type", "symbol", "event_id", "priority", "rule_no"])


def test_rule9_fires_on_big_move_only():
    big = alerts.evaluate(_day(), LEAD, None, None)
    assert any(a["rule_no"] == 9 for a in big)                        # 26/11/2026: −3,42% trước đây không có cảnh báo
    calm = alerts.evaluate(_day(r=-1.2, dI=-20), LEAD, None, None)
    assert not any(a["rule_no"] == 9 for a in calm)


def test_watchlist_does_not_consume_market_quota():
    now = datetime(2026, 11, 25, 14, 45)
    d = pd.Timestamp("2026-11-25")
    watch = [alerts._a(4, "wl_foreign", s, "high", f"wl {s}", d) for s in ("FPT", "HPG", "MBB")]
    market = [alerts._a(3, "foreign_market", "", "medium", "NN bán ròng 5.179 tỷ", d)]
    out = alerts.dispatch(watch + market, now, mode="backtest", history=EMPTY_HIST)
    st = dict(zip(out["alert_type"] + out["symbol"], out["status"]))
    assert st["foreign_market"] == "simulated"                       # cảnh báo thị trường không bị watchlist chiếm suất
    assert list(out.loc[out["rule_no"] == 4, "status"]).count("simulated") == 2   # watchlist: hạn mức riêng = 2
