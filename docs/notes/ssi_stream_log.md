# Nhật ký luồng SSI FastConnect WebSocket V3

Bộ ghi `python -m src.data.recorder_ssi` (Task Scheduler 08:50 các ngày giao dịch) mở **một kết nối WebSocket V3**
(`wss://stream.ssi.com.vn/ws/v3`, SDK chính thức `ssi-sdk`) và đăng ký các kênh:

| Kênh | Nội dung | Dùng cho |
|---|---|---|
| `subscribe_index_summary` / `subscribe_index_trade` | VN-Index, VN30, HNX, UPCoM: giá trị, % thay đổi, số mã tăng/giảm | phiên tạm tính, cảnh báo trong phiên |
| `subscribe_board(HOSE)` | khớp lệnh từng mã | giá, khối lượng, GTGD tạm tính cả sàn |
| `subscribe_symbol_room` | khối ngoại mua/bán, room còn lại từng mã HOSE | khối ngoại trong phiên |

Lưu trữ: tin nguyên văn của các mã theo dõi vào bảng `raw_stream` (DuckDB, giờ Asia/Ho_Chi_Minh); trạng thái mới
nhất của cả sàn được dựng thành **phiên tạm tính** mỗi ~2 phút (`data/live.duckdb`), chốt phiên lúc 15:05 và thay bằng
số chính thức SSI REST khi SSI công bố. Mất kết nối > 120 giây → `source_status` chuyển "degraded" và giao diện báo.

Thống kê từng phiên (số tin theo kênh, giờ tin đầu/cuối, khoảng mất kết nối) xem ở trang **Kiểm chứng & dữ liệu**.
