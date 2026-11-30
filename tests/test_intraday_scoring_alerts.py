"""Chuỗi trong phiên (intraday_flow), chấm điểm ngành/cổ phiếu, độ sâu thị trường, cảnh báo web ↔ bot."""
import json

import numpy as np
import pandas as pd
import pytest

from src.analytics import scoring
from src.data import intraday_flow as itf


def _msg(t, v, adv, dec, nc, tmv):
    return json.dumps({"index": "VNINDEX", "data": {"t": t, "v": str(v), "adv": str(adv), "dec": str(dec), "nc": str(nc),
                                                    "tmv": str(tmv)}})


def test_from_stream_resamples_per_minute_and_drops_other_days(monkeypatch):
    raw = pd.DataFrame({"recv_ts": range(4), "payload": [
        _msg("2026/11/30 09:15:01", 1650, 100, 150, 50, 1e12), _msg("2026/11/30 09:15:40", 1651, 110, 140, 50, 1.1e12),
        _msg("2026/11/30 09:16:05", 1652, 120, 130, 50, 1.2e12), _msg("2026/11/29 09:16:05", 1, 1, 1, 1, 1)]})
    monkeypatch.setattr(itf.db, "query_df", lambda *a, **k: raw)
    s = itf.from_stream("2026-11-30")
    assert len(s) == 2 and s["vni"].tolist() == [1651, 1652]            # mỗi phút lấy bản tin cuối
    assert s["n_up"].iloc[0] == 110 and s["fb"].isna().all() and s["source"].iloc[0] == "SSI-WS"


def test_merge_prefers_build_points_with_foreign():
    st = pd.DataFrame({"trade_date": ["d"] * 2, "ts": pd.to_datetime(["2026-11-30 10:00", "2026-11-30 10:01"]),
                       "vni": [1, 2], "tv": 1, "n_up": 1, "n_down": 1, "n_unch": 1, "fb": None, "fs": None,
                       "foreign_full": False, "source": "SSI-WS"})
    pt = st.iloc[[1]].assign(ts=pd.to_datetime(["2026-11-30 10:01:30"]), vni=9, fb=5e9, fs=2e9, source="SSI")
    m = itf.merge(st, pt)
    assert m["vni"].tolist() == [1, 9] and m["fb"].iloc[-1] == 5e9


def _day(n=40, seed=0):
    rng = np.random.default_rng(seed)
    syms = [f"S{i:02d}" for i in range(n)]
    d = pd.DataFrame({"symbol": syms, "sector": ["A"] * (n // 2) + ["B"] * (n - n // 2), "is_valid": True,
                      "close": 10.0, "ma20": 10.0 * (1 + rng.normal(0, .05, n)), "ret_5d": rng.normal(0, .03, n),
                      "ret_20d": np.linspace(-.1, .1, n), "vol_ratio": rng.uniform(.5, 2, n), "ret": rng.normal(0, .01, n)})
    rngd = pd.DataFrame({"symbol": syms * 2, "net_flow": list(np.linspace(-1e9, 1e9, n)) * 2, "tv": 5e9})
    return d, rngd


def test_scores_bounded_ranked_and_sectors():
    d, r = _day()
    sc = scoring.score_stocks(d, r)
    assert len(sc) == 40 and sc["score"].between(0, 100).all() and sc["rank"].iloc[0] == 1
    assert sc["score"].is_monotonic_decreasing
    sec = scoring.score_sectors(sc)
    assert set(sec["sector"]) == {"A", "B"} and sec["rank"].tolist() == [1, 2]
    assert scoring.band(85) == "Rất mạnh" and scoring.band(10) == "Rất yếu"


def test_scores_skip_illiquid():
    d, r = _day()
    r["tv"] = 1e8                                      # GTGD trung vị < 1 tỷ → không chấm
    assert scoring.score_stocks(d, r).empty


def test_depth_counts_buckets():
    from src.app.components.widgets import depth_counts
    v = pd.DataFrame({"ret": [-.07, -.06, -.04, -.02, -.005, 0, .005, .02, .04, .06, .07],
                      "is_ceiling": [False] * 10 + [True], "is_floor": [True] + [False] * 10})
    assert depth_counts(v) == [1] * 11


def test_web_link_roundtrip_to_bot(monkeypatch, tmp_path):
    from src.app.components import web_alerts as wa
    from src.bot import monitor
    monkeypatch.setattr(wa, "get", lambda k, d=None: "FTSERadar_bot" if k == "telegram.bot_username" else d)
    link = wa.bot_link({"market": True, "watch": False, "level": "Cao"}, ["FPT", "VCB"])
    assert link == "https://t.me/FTSERadar_bot?start=al_10_C_FPT_VCB"
    monkeypatch.setattr(monitor, "STORE", tmp_path / "a.json")
    pf = monitor.apply_web_link("123", link.split("start=")[1])
    assert pf["on"] and pf["types"]["market"] and not pf["types"]["watch"] and pf["level"] == "Cao"
    assert pf["syms"] == ["FPT", "VCB"]
    assert monitor.parse_web_link("hello") is None


def test_web_link_fits_telegram_limit(monkeypatch):
    from src.app.components import web_alerts as wa
    monkeypatch.setattr(wa, "get", lambda k, d=None: "FTSERadar_bot" if k == "telegram.bot_username" else d)
    link = wa.bot_link({"market": True, "watch": True, "level": "Vừa"}, [f"AB{i}X" for i in range(30)])
    assert len(link.split("start=")[1]) <= 64
