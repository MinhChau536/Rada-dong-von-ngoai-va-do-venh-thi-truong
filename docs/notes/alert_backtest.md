# Chạy lại cảnh báo trên dữ liệu lịch sử (bước B8.4)

- Số phiên: **60**; mỗi phiên đánh giá 4 lần (10:00, 10:15, 11:00, 14:45).
- Số lượt kích hoạt thô: 692; số cảnh báo duy nhất/ngày trước lọc: 2.88.
- Bị chặn do trùng/cooldown: 369; bị chặn do giới hạn ngày: 200.
- Cảnh báo thị trường được giữ: trung bình **2.05/ngày**, tối đa 4/ngày (ngưỡng ≤ 2 thị trường + 2 watchlist).

| Loại | Số lượng |
|---|---|
| wl_leader | 59 |
| wl_foreign | 40 |
| index_concentrated | 11 |
| wl_deviation | 7 |
| foreign_market | 4 |
| index_big_move | 2 |

_Tạo tự động bởi `src/analytics/alerts.py::backtest` – chạy lại khi đổi ngưỡng trong settings.yaml._

## Giá trị dự báo (B8.4b) – toàn bộ lịch sử

2727 phiên (2016-01-04 → 2026-12-04). Lợi suất VN-Index sau tín hiệu, nhân hướng tín hiệu (+1 khi chỉ số tăng / khối ngoại mua ròng). Lũy kế 5 phiên chồng lấp – p tham khảo.

| Quy tắc | Kỳ | n tín hiệu | TB sau tín hiệu (%) | TB phiên thường (%) | Tỷ lệ cùng hướng | p Welch | p MW |
|---|---|---|---|---|---|---|---|
| 1. Chỉ số do ít mã dẫn dắt | t+1 | 101 | 0.001 | 0.045 | 52.5% | 0.717 | 0.326 |
| 1. Chỉ số do ít mã dẫn dắt | t+1…t+5 | 100 | 0.059 | 0.206 | 55.0% | 0.570 | 0.445 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | t+1 | 291 | 0.269 | 0.015 | 65.6% | 0.002 | 0.000 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | t+1…t+5 | 283 | 0.699 | 0.139 | 66.8% | 0.004 | 0.000 |
| 2. Độ vênh cao (D ≥ P90 250 phiên) | ΔD phiên t+1 | 291 | -0.921 | – | 87.3% | – | 0.000 |
| 3. Khối ngoại toàn sàn bất thường (|z| ≥ 2) | t+1 | 142 | 0.136 | 0.043 | 56.3% | 0.432 | 0.898 |
| 3. Khối ngoại toàn sàn bất thường (|z| ≥ 2) | t+1…t+5 | 139 | 0.051 | 0.195 | 54.7% | 0.580 | 0.403 |
| 3a. Khối ngoại MUA ròng mạnh (z ≥ 2) | t+1 | 61 | 0.208 | 0.039 | 67.2% | 0.326 | 0.095 |
| 3a. Khối ngoại MUA ròng mạnh (z ≥ 2) | t+1…t+5 | 59 | 0.389 | 0.195 | 62.7% | 0.659 | 0.478 |
| 3b. Khối ngoại BÁN ròng mạnh (z ≤ −2) | t+1 | 81 | 0.083 | 0.046 | 48.1% | 0.825 | 0.099 |
| 3b. Khối ngoại BÁN ròng mạnh (z ≤ −2) | t+1…t+5 | 80 | -0.199 | 0.199 | 48.8% | 0.201 | 0.085 |

_Tạo tự động bởi `src/analytics/alerts.py::predictive`._
