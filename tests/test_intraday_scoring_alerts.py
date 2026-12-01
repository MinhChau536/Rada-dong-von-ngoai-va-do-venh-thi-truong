"""Chuỗi trong phiên (intraday_flow), chấm điểm ngành/cổ phiếu, độ sâu thị trường, cảnh báo web ↔ bot."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

NL = chr(10)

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


def test_alert_prefs_migrate_old_two_switches():
    """Bản cũ lưu hai công tắc web/bot riêng → chuyển sang một công tắc chính + kênh nhận."""
    from src.app.components import web_alerts as wa
    for saved, want in [({"web": True, "bot": True}, ("both", True)), ({"web": False, "bot": True}, ("bot", True)),
                        ({"web": True, "bot": False}, ("web", True)), ({"web": False, "bot": False}, ("web", False)),
                        ({}, ("web", False)), ({"on": True, "channel": "bot"}, ("bot", True)),
                        ({"on": True, "channel": "xxx"}, ("web", True))]:
        pf = wa.migrate(saved)
        assert (pf["channel"], pf["on"]) == want, saved
        assert wa.via_web(pf) is (pf["on"] and pf["channel"] in ("web", "both"))
        assert wa.via_bot(pf) is (pf["on"] and pf["channel"] in ("bot", "both"))
    assert wa.migrate({"level": "Cao", "market": False})["level"] == "Cao"      # giữ các lựa chọn khác


def test_alert_bell_opens_and_closes_panel():
    """Nút 🔔 ở góc phải danh mục: bấm mở bảng cảnh báo (đúng MỘT công tắc chính), bấm lần nữa đóng lại."""
    import os

    from streamlit.testing.v1 import AppTest
    sig = ("{'key': 'r4:FPT', 'kind': 'watch', 'prio': 'high', 'icon': '*', "
           "'text': 'FPT giảm sàn', 'why': 'mã nằm sàn'}")
    src = NL.join([                                   # kịch bản nhỏ: không đụng kho dữ liệu, không gọi SSI
        "import sys; sys.path.insert(0, r%r)" % os.getcwd(),
        "import pandas as pd",
        "from src.app.components import web_alerts as wa",
        "wa.compute = lambda *a, **k: [%s]" % sig,
        "wa.n_signals = lambda *a, **k: 1",
        "d, wl = pd.Timestamp('2026-11-30'), ['FPT']",
        "if wa.bell(d, wl):",
        "    wa.panel(d, wl)",
    ])
    at = AppTest.from_string(src, default_timeout=120).run()
    bell = [b for b in at.button if "Cảnh báo" in b.label]
    assert len(bell) == 1 and not at.toggle and not at.exception     # đóng: chỉ có nút, chưa có công tắc
    at = bell[0].click().run()
    assert [x.label for x in at.toggle] == ["Bật cảnh báo"]          # mở: đúng MỘT công tắc chính
    assert any("Cài đặt mở rộng" in e.label for e in at.get("expander"))
    assert "FPT giảm sàn" in " ".join(str(m.value) for m in at.markdown) and not at.exception
    at = [b for b in at.button if "Cảnh báo" in b.label][0].click().run()
    assert not at.toggle and not at.exception                         # bấm lần nữa: đóng lại


def test_watchlist_page_puts_bell_in_portfolio_header():
    """Nút cảnh báo nằm ở cột phải của tiêu đề mục danh mục; bảng chỉ hiện khi bấm."""
    src = Path("src/app/views/p5_watchlist.py").read_text(encoding="utf-8")
    assert "web_alerts.bell(date, wl)" in src and "if opened:" in src
    assert "web_alerts.panel(date, wl)" in src
    assert src.index("h1, h2 = st.columns") < src.index("web_alerts.bell")
