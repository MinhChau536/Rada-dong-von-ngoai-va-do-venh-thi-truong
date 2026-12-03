"""
Kho DuckDB (kế thừa ý tưởng data/database.py của đồ án giữa kỳ, viết lại cho lược đồ mới – bước B1.7).

Mỗi thao tác mở một kết nối ngắn rồi đóng, để ứng dụng Streamlit, bộ ghi WebSocket và bộ lập lịch
không giữ khóa tệp lâu. Ghi bảng bằng pandas DataFrame (đăng ký tạm rồi INSERT ... BY NAME).
"""
from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path
from typing import Iterable, Iterator, Optional, Sequence

import duckdb
import pandas as pd

from src.common.config import db_path
from src.common.logging import get_logger
from src.common.timeutil import now_vn

log = get_logger(__name__)
SCHEMA_FILE = Path(__file__).with_name("schema.sql")


_RESTORE_LOCK = threading.Lock()
_PATH_LOCKS: dict = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _path_lock(p: str) -> threading.RLock:
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(str(Path(p).resolve()).lower(), threading.RLock())


def _auto_restore() -> None:
    """Máy mới clone từ GitHub: chưa có data/ffr.duckdb nhưng có data/snapshot → tự dựng lại kho (≈ 10–20 giây)."""
    from src.common.config import is_main_store
    main = Path(db_path())
    snap = Path(__file__).resolve().parents[2] / "data" / "snapshot" / "manifest.json"
    if not is_main_store() or main.exists() or not snap.exists():      # pytest/kho tạm: không đụng tới
        return
    with _RESTORE_LOCK:
        if main.exists():
            return
        log.info("Chưa có kho dữ liệu – khôi phục từ data/snapshot (dữ liệu thật SSI đã chia sẻ kèm mã nguồn)…")
        from tools import snapshot
        snapshot.restore(db=main)


_STAMP_SEEN = {"v": None}


REFRESH_STATUS = {"v": "chưa chạy"}
_LIVE_SEEN = {"v": None}


def _refresh_live(snapshot) -> bool:
    """Dựng lại data/live.duckdb khi GitHub có bản số liệu trong phiên mới hơn (data/live_snapshot/)."""
    if not hasattr(snapshot, "live_stamp"):            # module cũ còn trong bộ nhớ – lần chạy sau sẽ nạp lại
        return False
    cur = snapshot.live_stamp()
    if not cur:                       # GitHub không còn ảnh chụp trong phiên (phiên đã có số chính thức)
        from src.data import live     # → bỏ kho phụ cũ để trang thôi hiện số liệu tạm tính đã lỗi thời
        dropped = False
        for f in (Path(live.LIVE_DB), Path(str(live.LIVE_DB) + ".wal"), snapshot.LIVE_STAMP):
            try:
                if f.exists():
                    f.unlink()
                    dropped = True
            except OSError:
                pass
        if dropped:
            log.info("Đã bỏ kho phụ phiên tạm tính (GitHub chỉ còn số liệu chính thức)")
        _LIVE_SEEN["v"] = None
        return dropped
    if _LIVE_SEEN["v"] == cur:
        return False
    try:
        have = snapshot.LIVE_STAMP.read_text(encoding="utf-8") if snapshot.LIVE_STAMP.exists() else ""
        if have != cur:
            snapshot.restore_live()
        _LIVE_SEEN["v"] = cur
        return have != cur
    except Exception as exc:  # noqa: BLE001
        log.warning("Dựng số liệu trong phiên từ ảnh chụp lỗi: %s", exc)
        _LIVE_SEEN["v"] = cur
        return False


def refresh_from_snapshot() -> bool:
    """Bản công khai (Streamlit Cloud): khi GitHub có dữ liệu phiên mới (data/snapshot, data/snapshot_delta đổi) → dựng lại kho.

    Trả True nếu vừa nạp dữ liệu mới (giao diện cần xóa bộ nhớ đệm). Chỉ chạy trên máy chủ đám mây – máy cá nhân tự tải
    từ SSI nên không bao giờ bị ghi đè bởi ảnh chụp. Trạng thái lần chạy gần nhất ghi ở REFRESH_STATUS (hiển thị khi kiểm tra)."""
    import os
    from src.common.config import is_main_store
    on_cloud = Path("/mount/src").exists() or os.environ.get("FFR_SNAPSHOT_SYNC") == "1"
    if not on_cloud or not is_main_store():          # máy cá nhân: kho tải từ SSI, không bao giờ ghi đè bằng ảnh chụp
        REFRESH_STATUS["v"] = f"bỏ qua (cloud={on_cloud}, main={is_main_store()})"
        return False
    from tools import snapshot
    live_new = _refresh_live(snapshot)                # số liệu trong phiên (nhỏ, đổi mỗi ~2 phút)
    cur = snapshot.stamp()
    if _STAMP_SEEN["v"] == cur:
        return live_new
    try:
        with _RESTORE_LOCK:
            try:
                have = snapshot.STAMP.read_text(encoding="utf-8")
            except OSError:
                have = ""
            main = Path(db_path())
            if have == cur and main.exists():
                _STAMP_SEEN["v"] = cur
                REFRESH_STATUS["v"] = "đã mới"
                return False
            log.info("Có dữ liệu mới trên GitHub (%s) – dựng lại kho từ ảnh chụp…", cur)
            REFRESH_STATUS["v"] = f"đang dựng lại ({have!r} → {cur!r})"
            with _path_lock(str(main)):
                ok = snapshot.restore(db=main, force=True)
            _STAMP_SEEN["v"] = cur
            REFRESH_STATUS["v"] = f"dựng lại xong: {ok}"
            return bool(ok)
    except Exception as exc:  # noqa: BLE001 – không làm sập trang; ghi lại để kiểm tra
        log.exception("Dựng lại kho từ ảnh chụp lỗi")
        REFRESH_STATUS["v"] = f"lỗi: {exc!r}"[:300]
        _STAMP_SEEN["v"] = cur                        # không thử lại liên tục trong cùng tiến trình
        return False


def _duck_config() -> dict:
    """Bản công khai (Streamlit Cloud): giới hạn RAM và số luồng của DuckDB để app không vượt hạn mức bộ nhớ của máy chủ.
    Máy cá nhân giữ mặc định (cấu hình phải giống nhau cho mọi kết nối cùng tệp trong một tiến trình)."""
    from src.common.config import public_mode
    if not public_mode():
        return {}
    return {"memory_limit": os.getenv("FFR_DUCKDB_MEM", "400MB"), "threads": "2"}


_CFG = _duck_config()


@contextlib.contextmanager
def connect(read_only: bool = False, path: Optional[Path] = None, retries: int = 5) -> Iterator[duckdb.DuckDBPyConnection]:
    if path is None:
        _auto_restore()
    p = str(path or db_path())
    lock = _path_lock(p)
    lock.acquire()                     # trong MỘT tiến trình: các luồng mở kho lần lượt (DuckDB không cho mở cùng tệp
    try:                               # đồng thời với cấu hình khác nhau – đọc/ghi – ở hai luồng)
        last_exc: Optional[Exception] = None
        for i in range(retries):
            try:
                if read_only and not Path(p).exists():
                    read_only = False  # lần đầu: tạo tệp
                con = duckdb.connect(p, read_only=read_only, config=_CFG)
                break
            except (duckdb.IOException, duckdb.ConnectionException) as exc:  # tệp đang bị khóa → chờ ngắn rồi thử lại
                last_exc = exc
                time.sleep(0.3 * (i + 1))
        else:
            raise last_exc  # type: ignore[misc]
        try:
            yield con
        finally:
            con.close()
    finally:
        lock.release()


def init_schema(path: Optional[Path] = None) -> None:
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    with connect(path=path) as con:
        con.execute(sql)


def query_df(sql: str, params: Sequence | None = None, path: Optional[Path] = None) -> pd.DataFrame:
    with connect(read_only=True, path=path) as con:
        try:
            return con.execute(sql, params or []).df()
        except duckdb.CatalogException:
            return pd.DataFrame()


def execute(sql: str, params: Sequence | None = None, path: Optional[Path] = None) -> None:
    with connect(path=path) as con:
        con.execute(sql, params or [])


def table_exists(name: str, path: Optional[Path] = None) -> bool:
    df = query_df("SELECT 1 FROM information_schema.tables WHERE table_name = ?", [name], path=path)
    return not df.empty


def _check_columns(df: pd.DataFrame) -> None:
    """DuckDB không phân biệt hoa/thường ở tên cột → chặn trùng kiểu 'NF' và 'nf'."""
    low = [c.lower() for c in df.columns]
    dup = {c for c in df.columns if low.count(c.lower()) > 1}
    if dup:
        raise ValueError(f"Tên cột trùng khi bỏ qua hoa/thường: {sorted(dup)}")


def replace_table(name: str, df: pd.DataFrame, path: Optional[Path] = None) -> None:
    """CREATE OR REPLACE – dùng cho bảng chỉ báo tính lại toàn bộ (tái lập được)."""
    _check_columns(df)
    with connect(path=path) as con:
        if df is None or df.shape[1] == 0:          # không có kết quả (vd. chưa có mốc sự kiện trong mẫu) → bỏ bảng cũ
            con.execute(f"DROP TABLE IF EXISTS {name}")
            return
        con.register("_df", df)
        con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _df")
        con.unregister("_df")


def upsert(name: str, df: pd.DataFrame, path: Optional[Path] = None, con: duckdb.DuckDBPyConnection | None = None) -> int:
    """INSERT OR REPLACE theo khóa chính của bảng (bảng phải có PRIMARY KEY)."""
    if df is None or df.empty:
        return 0

    def _do(c):
        c.register("_df", df)
        c.execute(f"INSERT OR REPLACE INTO {name} BY NAME SELECT * FROM _df")
        c.unregister("_df")

    if con is not None:
        _do(con)
    else:
        with connect(path=path) as c:
            _do(c)
    return len(df)


def append(name: str, df: pd.DataFrame, path: Optional[Path] = None) -> int:
    if df is None or df.empty:
        return 0
    with connect(path=path) as con:
        con.register("_df", df)
        con.execute(f"INSERT INTO {name} BY NAME SELECT * FROM _df")
        con.unregister("_df")
    return len(df)


# ── Nhật ký vận hành ──────────────────────────────────────────────────────────
def log_quality(rows: Iterable[dict], path: Optional[Path] = None) -> None:
    df = pd.DataFrame(list(rows))
    if df.empty:
        return
    df["created_at"] = now_vn().replace(tzinfo=None)
    for col in ("trade_date", "check_name", "metric", "value", "status", "detail"):
        if col not in df.columns:
            df[col] = None
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    append("data_quality_log", df[["trade_date", "check_name", "metric", "value", "status", "detail", "created_at"]], path)


_INGEST_LOCK = threading.Lock()


def _ingest_append(path: Optional[Path], df: pd.DataFrame) -> None:
    append("ingest_log", df, path)


def log_ingest(source: str, endpoint: str, status: str, n_rows: int = 0, attempts: int = 1,
               elapsed_ms: float = 0.0, message: str = "", path: Optional[Path] = None) -> None:
    try:
        with _INGEST_LOCK:                                     # backfill gọi API song song nhiều luồng
            _ingest_append(path, pd.DataFrame([{
            "ts": now_vn().replace(tzinfo=None), "source": source, "endpoint": endpoint, "status": status,
            "n_rows": n_rows, "attempts": attempts, "elapsed_ms": elapsed_ms, "message": message[:500]}]))
    except Exception as exc:  # pragma: no cover - không để lỗi ghi log làm dừng tải
        log.warning("Không ghi được ingest_log: %s", exc)


def set_source_status(source: str, status: str, message: str = "", ok: bool = True, path: Optional[Path] = None) -> None:
    ts = now_vn().replace(tzinfo=None)
    prev = query_df("SELECT * FROM source_status WHERE source = ?", [source], path=path)
    last_ok = ts if ok else (prev["last_ok"].iloc[0] if not prev.empty else None)
    last_err = None if ok else ts
    if ok and not prev.empty:
        last_err = prev["last_error"].iloc[0]
    upsert("source_status", pd.DataFrame([{"source": source, "status": status, "last_ok": last_ok,
                                            "last_error": last_err, "message": message[:300], "updated_at": ts}]), path)


def get_checkpoint(job: str, path: Optional[Path] = None) -> Optional[str]:
    df = query_df("SELECT last_value FROM checkpoints WHERE job = ?", [job], path=path)
    return None if df.empty else str(df["last_value"].iloc[0])


def set_checkpoint(job: str, value: str, path: Optional[Path] = None) -> None:
    upsert("checkpoints", pd.DataFrame([{"job": job, "last_value": value,
                                          "updated_at": now_vn().replace(tzinfo=None)}]), path)
