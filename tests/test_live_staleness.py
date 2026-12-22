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


def test_lunch_break_does_not_age_the_session(monkeypatch):
    """Lỗi 04/12/2026: nghỉ trưa 11:30-13:00 không có lệnh khớp, sau 11:40 web lùi về phiên hôm trước."""
    st = _state("2026/12/03 11:30:00")
    for hhmm in ("11:35", "12:14", "12:59"):                         # suốt giờ nghỉ: đồng hồ dừng ở 11:30
        _at(monkeypatch, hhmm)
        assert live.tick_age(st) == pytest.approx(0, abs=1) and live.stale(st) is None
    _at(monkeypatch, "13:02")                                        # mở lại phiên chiều: chỉ tính 2 phút
    assert live.tick_age(st) == pytest.approx(120, abs=1) and live.stale(st) is None
    _at(monkeypatch, "13:40")                                        # vào phiên chiều mà vẫn im → đúng là hỏng
    assert live.stale(st) == pytest.approx(2400, abs=60)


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
    official = pd.DataFrame({"trade_date": pd.to_datetime(["2026-12-03", "2026-12-02", "2026-12-01"])})

    def _q(sql, *a, **k):
        if "fact_daily_stock" in sql:
            return official                       # phiên đã có số đóng cửa chính thức
        return days if "DISTINCT" in sql else pd.DataFrame({"n": [5]})

    monkeypatch.setattr(updater.db, "query_df", _q)
    monkeypatch.setattr(updater.db, "execute", lambda s, *a, **k: sql.append(s))
    monkeypatch.setattr(live, "LIVE_DB", tmp_path / "live.duckdb")
    monkeypatch.setattr(live, "TMP_DB", tmp_path / "live_tmp.duckdb")
    from tools import snapshot as snap                      # đổi hướng cả ảnh chụp trong phiên sang thư mục tạm:
    monkeypatch.setattr(snap, "LIVE_SNAP", tmp_path / "live_snapshot")   # chưa đổi thì bài kiểm thử xóa mất
    monkeypatch.setattr(snap, "LIVE_STAMP", tmp_path / ".live_stamp")    # data/live_snapshot thật (gặp 04/12)
    (tmp_path / "live_snapshot").mkdir()
    (tmp_path / "live.duckdb").write_bytes(b"x")
    out = updater.prune_intraday(keep_sessions=3)
    drop = [q for q in sql if "DELETE" in q and "rn > 1" not in q]            # lệnh xóa hẳn phiên cũ
    thin = [q for q in sql if "rn > 1" in q]                                  # lệnh làm gọn phiên đã chốt
    assert out["stream_sessions_removed"] == 1 and "2026-11-30" in drop[0]    # chỉ xóa hẳn phiên cũ nhất
    assert "2026-12-03" not in drop[0] and "2026-12-03" in thin[0]            # phiên gần nhất chỉ làm gọn
    assert "live.duckdb" in out["files_removed"]
    assert any("CHECKPOINT" in s for s in sql)


def test_thin_stream_keeps_one_message_per_minute(tmp_path):
    """Cuối phiên: giữ mỗi kênh/mã 1 tin mỗi phút (đủ dựng lại diễn biến và làm bằng chứng luồng), xóa phần còn lại."""
    import duckdb

    from src.data import database as db, updater
    p = tmp_path / "t.duckdb"
    con = duckdb.connect(str(p))
    con.execute("CREATE TABLE raw_stream (id BIGINT, recv_ts TIMESTAMP, session_date DATE, channel VARCHAR, "
                "symbol VARCHAR, source VARCHAR, payload VARCHAR)")
    rows = [(i, f"2026-12-03 09:{i // 6:02d}:{(i % 6) * 10:02d}", "2026-12-03", "indexsummary", "VNINDEX", "SSI", "{}")
            for i in range(60)]                       # 10 phút × 6 tin/phút
    rows += [(100 + i, "2026-12-03 09:00:05", "2026-12-03", "trade", f"S{i}", "SSI", "{}") for i in range(5)]
    con.executemany("INSERT INTO raw_stream VALUES (?,?,?,?,?,?,?)", rows)
    con.close()

    import contextlib

    @contextlib.contextmanager
    def _connect(*a, **k):
        c = duckdb.connect(str(p))
        try:
            yield c
        finally:
            c.close()

    with _connect() as c:                             # chạy trực tiếp trên kho tạm, không đụng kho thật
        updater.db = type("X", (), {
            "table_exists": staticmethod(lambda *a, **k: True),
            "query_df": staticmethod(lambda s, *a, **k: c.execute(s).df()),
            "execute": staticmethod(lambda s, *a, **k: c.execute(s)),
        })
        removed = updater.thin_stream([__import__("datetime").date(2026, 12, 3)])
        left = c.execute("SELECT channel, COUNT(*) n FROM raw_stream GROUP BY 1 ORDER BY 1").fetchall()
    updater.db = db
    assert removed == 50                              # 60 tin chỉ số → giữ 10 (mỗi phút 1)
    assert dict(left) == {"indexsummary": 10, "trade": 5}     # mỗi mã một tin/phút → 5 mã giữ đủ 5


def test_rest_bootstrap_only_after_opening_match(monkeypatch):
    """Trước khớp lệnh mở cửa (09:15) chưa mã nào có giá: gọi REST cho hàng trăm mã chỉ nhận 429 và treo vòng ghi
    (lỗi 04/12/2026, kẹt 24 phút từ 09:00). Từ 09:15 trở đi mới bù các mã luồng chưa gửi tới."""
    import pandas as pd

    called = []
    monkeypatch.setattr(live, "hose_symbols", lambda: ["FPT", "VCB"])
    monkeypatch.setattr(live, "_master", lambda d: {})
    monkeypatch.setattr(live, "_bootstrap", lambda syms, today: called.append(list(syms)))
    monkeypatch.setattr(live.db, "query_df", lambda *a, **k: pd.DataFrame(columns=["symbol", "close", "remain", "room"]))
    state = {"_meta": {"source": "SSI", "started": "2026-12-04T08:50:00"},
             "trade": {"FPT": {"price": 1, "trading_time": "2026/12/04 09:20:00"}}}

    _at(monkeypatch, "09:05")                       # đang ATO – không gọi REST
    live.stock_rows(state, pd.Timestamp("2026-12-04").date())
    assert called == []

    _at(monkeypatch, "09:20")                       # đã khớp mở cửa – bù đúng mã luồng chưa gửi
    live.stock_rows(state, pd.Timestamp("2026-12-04").date())
    assert called == [["VCB"]]


def test_recorder_is_restarted_when_it_exits_mid_session(monkeypatch):
    """Lỗi 04/12/2026: luồng rớt lúc 13:43, bộ ghi tự thoát nhưng không ai bật lại → mất chuỗi tới 15:00."""
    import time as _t

    from src.data import recorder_ssi, scheduler
    calls, windows = [], [True, True, False]              # lần ba đã hết giờ ghi → dừng hẳn
    monkeypatch.setattr(scheduler, "RECORDER_RETRY", 0)
    monkeypatch.setattr(recorder_ssi, "run", lambda *a, **k: calls.append(1) or {"messages": 0})
    monkeypatch.setattr(recorder_ssi, "in_recorder_window", lambda *a, **k: windows.pop(0))
    scheduler.task_recorder()
    for _ in range(200):                                  # luồng nền: chờ tới khi chạy xong
        if len(windows) == 0:
            break
        _t.sleep(0.01)
    assert len(calls) == 3                                # thoát giữa giờ ghi thì bật lại, hết giờ mới thôi


def test_recorder_supervisor_yields_to_another_process(monkeypatch):
    """Máy đã có bộ ghi khác giữ khóa → không chen vào, không bật lại vòng vo."""
    import time as _t

    from src.data import recorder_ssi, scheduler
    calls = []
    monkeypatch.setattr(scheduler, "RECORDER_RETRY", 0)
    monkeypatch.setattr(recorder_ssi, "run",
                        lambda *a, **k: calls.append(1) or {"skipped": True, "reason": "running"})
    monkeypatch.setattr(recorder_ssi, "in_recorder_window", lambda *a, **k: True)
    scheduler.task_recorder()
    for _ in range(100):
        if calls:
            break
        _t.sleep(0.01)
    _t.sleep(0.2)
    assert len(calls) == 1


def test_recorder_does_not_quit_on_lunch_break_silence(monkeypatch):
    """Lỗi 08/12/2026 12:49: nghỉ trưa không có lệnh khớp, bộ ghi coi là đứt luồng và tự thoát giữa phiên –
    kéo theo một lượt đẩy toàn bộ xoá mất ảnh chụp trực tiếp, web lùi về phiên hôm trước."""
    from datetime import datetime as _dt

    from src.common import timeutil as tu
    cases = {"10:30": True, "11:29": True, "11:30": False, "12:49": False, "12:59": False,
             "13:00": True, "14:30": True, "15:30": False}
    for hhmm, expect in cases.items():
        monkeypatch.setattr(tu, "now_vn", lambda h=hhmm: _dt(2026, 12, 8, int(h[:2]), int(h[3:])))
        assert tu.in_matching() is expect, hhmm          # chỉ giờ khớp lệnh mới coi im lặng là bất thường
    monkeypatch.setattr(tu, "now_vn", lambda: _dt(2026, 12, 5, 10, 30))
    assert tu.in_matching() is False                      # thứ Bảy


def test_only_one_recorder_wins_the_lock_when_two_start_together(monkeypatch, tmp_path):
    """Khóa phải nguyên tử: 22/12/2026 hai bộ ghi bật cách nhau 2 giây, cả hai cùng thấy khóa của phiên trước nên
    cùng chạy – giành nhau data/live_build.duckdb (65 lượt dựng phiên hỏng) và gửi trùng cảnh báo Telegram."""
    import os

    from src.data import autoupdate, recorder_ssi as R

    me = os.getpid()
    lock = tmp_path / ".recorder.lock"
    lock.write_text("2026-12-21 pid=999999", encoding="utf-8")       # khóa cũ của phiên trước
    monkeypatch.setattr(autoupdate, "REC_LOCK", lock)
    monkeypatch.setattr(R, "now_vn", lambda: datetime(2026, 12, 22, 8, 56))
    monkeypatch.setattr(autoupdate, "_pid_alive", lambda pid: pid in (me, 4242))

    assert R._claim_lock() is True                                   # bộ ghi thứ nhất giành được
    assert lock.read_text(encoding="utf-8") == f"2026-12-22 pid={me}"

    monkeypatch.setattr(os, "getpid", lambda: 4242)                  # bộ ghi thứ hai: tiến trình khác, còn sống
    monkeypatch.setattr(os, "getppid", lambda: 4241)
    assert R._claim_lock() is False
    assert lock.read_text(encoding="utf-8") == f"2026-12-22 pid={me}"  # khóa vẫn của bộ ghi thứ nhất


def test_lock_is_reclaimed_when_the_holder_is_gone(monkeypatch, tmp_path):
    """Khóa của một tiến trình đã tắt (máy sập giữa phiên) không được chặn phiên sau."""
    import os

    from src.data import autoupdate, recorder_ssi as R

    lock = tmp_path / ".recorder.lock"
    lock.write_text("2026-12-22 pid=999999", encoding="utf-8")
    monkeypatch.setattr(autoupdate, "REC_LOCK", lock)
    monkeypatch.setattr(R, "now_vn", lambda: datetime(2026, 12, 22, 9, 10))
    monkeypatch.setattr(autoupdate, "_pid_alive", lambda pid: pid != 999999)
    assert R._claim_lock() is True
    assert lock.read_text(encoding="utf-8") == f"2026-12-22 pid={os.getpid()}"


def test_same_incident_is_not_sent_twice_in_a_row(monkeypatch):
    """Một lần đứt luồng kéo dài chỉ nhắn một tin: trước đây mỗi lượt kiểm tra im lặng lại gửi một tin gần như y hệt."""
    from src.bot import jobs

    sent = []
    monkeypatch.setattr(jobs, "send_message", lambda text: sent.append(text) or True)
    monkeypatch.setattr(jobs, "_INCIDENT_SENT", {})
    jobs.data_incident("Luồng WebSocket SSI im lặng 1806 giây trong phiên")
    jobs.data_incident("Luồng WebSocket SSI im lặng 1807 giây trong phiên")     # chỉ khác con số → cùng loại
    assert len(sent) == 1
    jobs.data_incident("Không lấy được số liệu cuối ngày")                      # loại khác → vẫn nhắn
    assert len(sent) == 2


def test_pipeline_survives_a_store_without_dim_universe(tmp_path):
    """query_df trả khung RỖNG KHÔNG CỘT khi kho thiếu bảng → phần sau phải thấy "chưa có nhóm nào", không vỡ
    vì KeyError 'universe' (65 lượt ngày 22/12/2026)."""
    from src.analytics import pipeline

    empty = tmp_path / "trong.duckdb"
    uni = pipeline._universe(empty)
    assert list(uni.columns) == ["universe", "symbol"] and uni.empty
    assert uni[uni["universe"] != "CONTROL"].empty
