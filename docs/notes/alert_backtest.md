# Chạy lại cảnh báo trên dữ liệu lịch sử (bước B8.4)

- Số phiên: **60**; mỗi phiên đánh giá 4 lần (10:00, 10:15, 11:00, 14:45).
- Số lượt kích hoạt thô: 688; số cảnh báo duy nhất/ngày trước lọc: 2.87.
- Bị chặn do trùng/cooldown: 372; bị chặn do giới hạn ngày: 192.
- Cảnh báo thị trường được giữ: trung bình **2.07/ngày**, tối đa 4/ngày (ngưỡng ≤ 2 thị trường + 2 watchlist).

| Loại | Số lượng |
|---|---|
| wl_leader | 60 |
| wl_foreign | 39 |
| index_concentrated | 12 |
| wl_deviation | 7 |
| foreign_market | 4 |
| index_big_move | 2 |

_Tạo tự động bởi `src/analytics/alerts.py::backtest` – chạy lại khi đổi ngưỡng trong settings.yaml._

## Giá trị dự báo (B8.4b) – toàn bộ lịch sử

2723 phiên (2016-01-04 → 2026-11-30). Lợi suất VN-Index sau tín hiệu, nhân hướng tín hiệu (+1 khi chỉ số tăng / khối ngoại mua ròng). Lũy kế 5 phiên chồng lấp – p tham khảo.

| Quy tắc | Kỳ | n tín hiệu | TB sau tín hiệu (%) | TB phiên thường (%) | Tỷ lệ cùng hướng | p Welch | p MW |
|---|---|---|---|---|---|---|---|
| 1. Chỉ số do ít mã dẫn dắt | t+1 | 103 | 0.007 | 0.049 | 52.4% | 0.720 | 0.333 |
| 1. Chỉ số do ít mã dẫn dắt | t+1…t+5 | 102 | 0.046 | 0.211 | 54.9% | 0.518 | 0.375 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | t+1 | 292 | 0.286 | 0.017 | 66.4% | 0.001 | 0.000 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | t+1…t+5 | 287 | 0.674 | 0.146 | 66.2% | 0.006 | 0.000 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | ΔD phiên t+1 | 292 | -0.939 | – | 87.3% | – | 0.000 |
| 3. Khối ngoại toàn sàn bất thường (|z| ≥ 2) | t+1 | 142 | 0.157 | 0.047 | 56.3% | 0.360 | 0.927 |
| 3. Khối ngoại toàn sàn bất thường (|z| ≥ 2) | t+1…t+5 | 138 | 0.065 | 0.199 | 55.1% | 0.608 | 0.441 |
| 3a. Khối ngoại MUA ròng mạnh (z ≥ 2) | t+1 | 61 | 0.223 | 0.042 | 67.2% | 0.294 | 0.071 |
| 3a. Khối ngoại MUA ròng mạnh (z ≥ 2) | t+1…t+5 | 59 | 0.404 | 0.199 | 64.4% | 0.639 | 0.441 |
| 3b. Khối ngoại BÁN ròng mạnh (z ≤ −2) | t+1 | 81 | 0.107 | 0.051 | 48.1% | 0.732 | 0.141 |
| 3b. Khối ngoại BÁN ròng mạnh (z ≤ −2) | t+1…t+5 | 79 | -0.188 | 0.204 | 48.1% | 0.211 | 0.091 |

_Tạo tự động bởi `src/analytics/alerts.py::predictive`._
