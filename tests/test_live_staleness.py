"""Luồng ngừng (máy ngủ, mất mạng): không dựng phiên tạm tính từ số liệu cũ, giao diện thôi coi là TRỰC TIẾP,
và dọn dữ liệu trong phiên sau khi phiên đã có số chính thức."""
from datetime import datetime

import pandas as pd
import pytest

from src.data import live


def _state(tick: str):
    return {"trade": {"FPT": {"trading_time": tick, "price": 1}}, "indexsummary": {"VNINDEX": {"v": 1}}}


def _at(monkeypatch, hhmm: str):
    monkeypatch.setattr(live, "now_vn", lambda: datetime(2026, 12, 3, int(hhmm[:2]), int(hhmm[3:])))


def test_tick_age_measured_against_close_after_session(monkeypatch):
    _at(monkeypatch, "15:35")                      # sau giờ đóng cửa: so với 15:00, không so với bây giờ
    assert live.tick_age(_state("2026/12/03 14:55:00")) == pytest.approx(300, abs=1)
    _at(monkeypatch, "10:30")                      # trong phiên: so với bây giờ
    assert live.tick_age(_state("2026/12/03 10:25:00")) == pytest.approx(300, abs=1)


def test_stale_stream_blocks_build(monkeypatch):
    """Lỗi 03/12/2026: máy ngủ 92 phút, bộ ghi vẫn dựng và đẩy phiên từ lệnh khớp lúc 14:04."""
    _at(monkeypatch, "15:35")
    assert live.stale(_state("2026/12/03 14:04:42")) == pytest.approx(3356, abs=60)
    monkeypatch.setattr(live.db, "query_df", lambda *a, **k: (_ for _ in ()).throw(AssertionError("không được đụng kho")))
    assert live.build(_state("2026/12/03 14:04:42")) is None          # dừng trước khi làm việc nặng
    assert live.stale(_state("2026/12/03 14:58:00")) is None          # tin sát giờ đóng cửa: bình thường


def test_live_meta_ignores_stale_session(monkeypatch, tmp_path):
    """Phiên tạm tính có tin cuối quá cũ → giao diện không hiện 'TRỰC TIẾP' nữa (bản công khai bị kẹt 6 tiếng)."""
    p = tmp_path / "live.duckdb"
    p.write_bytes(b"x")
    rows = pd.DataFrame([{"session_date": pd.Timestamp("2026-12-03"), "built_at": pd.Timestamp("2026-12-03 15:35"),
                          "last_tick": "2026-12-03 14:04:42", "n_symbols": 367}])
    monkeypatch.setattr(live.db, "query_df", lambda sql, *a, **k: rows if "live_meta" in sql else pd.DataFrame({"d": [None]}))
    _at(monkeypatch, "15:40")
    assert live.meta(p) is None
    rows.loc[0, "last_tick"] = "2026-12-03 14:58:00"                  # tin mới → vẫn là phiên tạm tính hợp lệ
    assert live.meta(p) is not None


def test_prune_intraday_keeps_recent_sessions(monkeypatch, tmp_path):
    from src.data import updater
    sql = []
    days = pd.DataFrame({"session_date": pd.to_datetime(["2026-12-03", "2026-12-02", "2026-12-01", "2026-11-30"])})
    monkeypatch.setattr(updater.db, "table_exists", lambda *a, **k: True)
    monkeypatch.setattr(updater.db, "query_df", lambda s, *a, **k: days if "DISTINCT" in s else pd.DataFrame({"n": [5]}))
    monkeypatch.setattr(updater.db, "execute", lambda s, *a, **k: sql.append(s))
    monkeypatch.setattr(live, "LIVE_DB", tmp_path / "live.duckdb")
    monkeypatch.setattr(live, "TMP_DB", tmp_path / "live_tmp.duckdb")
    (tmp_path / "live.duckdb").write_bytes(b"x")
    out = updater.prune_intraday(keep_sessions=3)
    assert out["stream_sessions_removed"] == 1 and "2026-11-30" in sql[0]     # chỉ xóa phiên cũ nhất
    assert "2026-12-03" not in sql[0] and "live.duckdb" in out["files_removed"]
    assert any("CHECKPOINT" in s for s in sql)
