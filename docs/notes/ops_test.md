# Kiểm thử vận hành (bước B12.4)

Tự động trong `tests/test_operations.py` (không cần mạng – HTTP và đồng hồ giả):

| Kịch bản | Kiểm thử | Kết quả mong đợi |
|---|---|---|
| Mất mạng | `test_ssi_gives_up_after_retries_and_network_error` | Thử lại 3 lần (chờ 2–4–8 s), ném SSIError, không treo |
| Token hết hạn | `test_token_refresh_on_401` | Lấy lại token, gọi tiếp |
| SSI trả rỗng | `test_ssi_no_content_and_throttle` | Trả danh sách rỗng (ngày nghỉ), giãn cách 1,2 s |
| Vượt hạn mức 429 | `test_ssi_retry_backoff_on_429` | Chờ 2 s, 4 s rồi thành công |
| Khóa sai | `test_auth_error_not_retried` | Báo lỗi xác thực ngay, không thử lại vô ích |
| Luồng im lặng > 120 s | `Recorder.check_silence` (recorder_ssi) | `source_status` = degraded, thanh trạng thái báo; có tin lại → ok |
| Bot: người lạ / khách | `tests/test_bot_guest.py` | Khách được trả lời, không sửa danh mục chung, giới hạn tần suất |
| Cảnh báo | `tests/test_alerts_rules.py` | Biến động ≥ P95 có cảnh báo; watchlist không chiếm suất thị trường |
| Giao diện khi lỗi | `safe_block` + `states.py` | Khối lỗi hiện cảnh báo, trang không dừng; không hiện số cũ như số mới |
| Cả hai nguồn lỗi | Trang 7 + thanh trạng thái | Chấm đỏ, cảnh báo dữ liệu cũ > 5 phút; Closing Report bị chặn bởi `quality_gate` |
