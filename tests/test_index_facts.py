import json

import pandas as pd
import pytest

from src.data import database as db
from src.data.build_facts import build_daily_index
from src.data.quality import _index_change_consistency_rows, _index_source_conflict_rows
from src.data import live


def test_daily_index_keeps_reported_and_total_activity(tmp_path):
    path = tmp_path / "index.duckdb"
    db.init_schema(path)
    rows = [
        {"trade_date": "2026-11-30", "index_code": "UPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"indexValue": "119.71", "indexChange": "1.47", "indexChangePercentage": "1.24",
                                "totalMatch": "1000", "totalMatchValue": "5000000",
                                "totalTrade": "1200", "totalTradeValue": "6000000"})},
        {"trade_date": "2026-12-01", "index_code": "UPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"indexValue": "119.61", "indexChange": "0.78", "indexChangePercentage": "0.66",
                                "totalMatch": "2000", "totalMatchValue": "8000000",
                                "totalTrade": "2500", "totalTradeValue": "10000000"})},
        {"trade_date": "2026-12-02", "index_code": "UPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"indexValue": "119.44", "indexChange": "-0.09", "indexChangePercentage": "-0.08",
                                "totalMatch": "3000", "totalMatchValue": "9000000",
                                "totalTrade": "3500", "totalTradeValue": "11000000"})},
    ]
    raw = pd.DataFrame(rows)
    raw["loaded_at"] = pd.Timestamp("2026-12-02")
    db.upsert("raw_daily_index", raw, path=path)
    stream = pd.DataFrame([
        {"recv_ts": pd.Timestamp("2026-12-01 15:05"), "session_date": pd.Timestamp("2026-12-01").date(),
         "channel": "indexsummary", "symbol": "HNXUPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"data": {"v": "119.57", "c": "0.74"}})},
        {"recv_ts": pd.Timestamp("2026-12-02 13:15"), "session_date": pd.Timestamp("2026-12-02").date(),
         "channel": "indexsummary", "symbol": "HNXUPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"data": {"v": "119.30", "c": "-0.31"}})},
    ])
    with db.connect(path=path) as con:
        con.register("_stream", stream)
        con.execute("INSERT INTO raw_stream BY NAME SELECT * FROM _stream")

    facts = build_daily_index(path=path).set_index("trade_date")
    day = facts.loc[pd.Timestamp("2026-12-01").date()]
    assert day["reported_change"] == pytest.approx(0.78)
    # Điểm giữ nguyên số SSI báo; bản tin WebSocket chỉ lưu để đối chiếu, không ghi đè (luồng có thể đứt sớm)
    assert day["value"] == pytest.approx(119.61)
    assert day["change"] == pytest.approx(-0.10)
    assert day["vol"] == pytest.approx(2000)
    assert day["total_vol"] == pytest.approx(2500)
    assert day["total_tv"] == pytest.approx(10_000_000)
    assert day["stream_value"] == pytest.approx(119.57)
    assert day["stream_change"] == pytest.approx(0.74)
    assert pd.isna(facts.loc[pd.Timestamp("2026-12-02").date(), "stream_value"])


def test_live_index_rows_separates_matched_and_negotiated_activity(monkeypatch):
    monkeypatch.setattr(live, "_bars", lambda *_: pd.DataFrame(), raising=False)
    state = {"_meta": {"source": "SSI"}, "indexsummary": {
        "UPCOMINDEX": {"v": "119.75", "c": "0.22", "cr": "0.18",
                       "tq": "100", "tqp": "20", "tv": "1000000", "tvp": "200000"}
    }}

    row = live.index_rows(state, pd.Timestamp("2026-12-02").date()).iloc[0]
    assert row["vol"] == pytest.approx(100)
    assert row["total_vol"] == pytest.approx(120)
    assert row["total_tv"] == pytest.approx(1_200_000)


def test_schema_adds_new_fields_to_existing_index_table(tmp_path):
    path = tmp_path / "legacy-index.duckdb"
    with db.connect(path=path) as con:
        con.execute("""CREATE TABLE fact_daily_index (
            trade_date DATE NOT NULL, index_code VARCHAR NOT NULL, source VARCHAR NOT NULL,
            value DOUBLE, change DOUBLE, ratio_change DOUBLE, open DOUBLE, high DOUBLE, low DOUBLE,
            advances INTEGER, declines INTEGER, no_changes INTEGER, ceilings INTEGER, floors INTEGER,
            vol DOUBLE, tv DOUBLE, loaded_at TIMESTAMP, PRIMARY KEY (trade_date, index_code)
        )""")

    db.init_schema(path)
    columns = set(db.query_df("SELECT column_name FROM information_schema.columns "
                              "WHERE table_name = 'fact_daily_index'", path=path)["column_name"])
    assert {"total_vol", "total_tv", "reported_change", "reported_ratio_change",
            "stream_value", "stream_change"} <= columns


def test_index_change_quality_flags_conflicting_reported_change():
    rows = _index_change_consistency_rows(pd.DataFrame([
        {"trade_date": pd.Timestamp("2026-11-30"), "index_code": "UPCOMINDEX", "value": 119.71,
         "reported_change": 1.47},
        {"trade_date": pd.Timestamp("2026-12-01"), "index_code": "UPCOMINDEX", "value": 119.61,
         "reported_change": 0.78},
        {"trade_date": pd.Timestamp("2026-12-02"), "index_code": "UPCOMINDEX", "value": 119.44,
         "reported_change": -0.09},
    ]))
    assert [row["value"] for row in rows] == pytest.approx([0.88, 0.08])


def test_index_change_quality_skips_missing_weekday_and_flags_source_conflict():
    rows = _index_change_consistency_rows(pd.DataFrame([
        {"trade_date": pd.Timestamp("2026-11-23"), "index_code": "UPCOMINDEX", "value": 120.42,
         "reported_change": 1.28},
        {"trade_date": pd.Timestamp("2026-11-25"), "index_code": "UPCOMINDEX", "value": 119.25,
         "reported_change": 0.08},
        {"trade_date": pd.Timestamp("2026-11-26"), "index_code": "UPCOMINDEX", "value": 118.26,
         "reported_change": -1.56},
    ]))
    assert [pd.Timestamp(row["trade_date"]).date() for row in rows] == [pd.Timestamp("2026-11-26").date()]
    assert rows[0]["value"] == pytest.approx(0.57)

    conflict = _index_source_conflict_rows(pd.DataFrame([
        {"trade_date": pd.Timestamp("2026-11-30"), "index_code": "UPCOMINDEX",
         "value": 119.71, "stream_value": 118.83},
    ]))
    assert conflict[0]["value"] == pytest.approx(0.88)


def test_upcom_band_comes_from_daily_candle_not_from_stream(tmp_path):
    """UPCoM: mở/cao/thấp và điểm đóng cửa lấy từ nến ngày (SSI chỉ có nến dưới tên HNXUPCOMINDEX).

    Cách cũ ưu tiên bản tin WebSocket cuối phiên; phiên nào luồng đứt sớm thì điểm bị kẹt ở lúc đứt
    (04/12/2026 lệch 0,84 điểm vì luồng rớt lúc 13:43). Nến ngày khớp tuyệt đối giá đóng cửa ở VN-Index,
    VN30 và HNX-Index nên dùng nến, không dùng luồng.
    """
    path = tmp_path / "idx2.duckdb"
    db.init_schema(path)
    raw = pd.DataFrame([
        {"trade_date": "2026-12-03", "index_code": "UPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"indexValue": "119.75", "indexChange": "0",
                                "open": "119.39", "high": "120.70", "low": "119.11", "close": "119.75"})},
        {"trade_date": "2026-12-03", "index_code": "VNINDEX", "source": "SSI",
         "payload": json.dumps({"indexValue": "1649.74", "indexChange": "-20"})},
    ])
    raw["loaded_at"] = pd.Timestamp("2026-12-03")
    db.upsert("raw_daily_index", raw, path=path)
    stream = pd.DataFrame([                       # luồng đứt sớm, trị số 120.34 KHÔNG được phép ghi đè nến
        {"recv_ts": pd.Timestamp("2026-12-03 14:50"), "session_date": pd.Timestamp("2026-12-03").date(),
         "channel": "indexsummary", "symbol": "HNXUPCOMINDEX", "source": "SSI",
         "payload": json.dumps({"data": {"v": "120.34", "c": "0.59"}})},
    ])
    with db.connect(path=path) as con:
        con.register("_s2", stream)
        con.execute("INSERT INTO raw_stream BY NAME SELECT * FROM _s2")
    facts = build_daily_index(path=path).set_index("index_code")
    assert facts.loc["UPCOMINDEX", "value"] == pytest.approx(119.75)        # nến, không phải luồng
    assert facts.loc["UPCOMINDEX", "high"] == pytest.approx(120.70)         # thẻ chỉ số có đủ Thấp–Cao
    assert facts.loc["UPCOMINDEX", "low"] == pytest.approx(119.11)
    assert facts.loc["VNINDEX", "value"] == pytest.approx(1649.74)
