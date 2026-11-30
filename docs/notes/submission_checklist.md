# Danh sách nộp bài & đối chiếu đề (HK1 2026–2027, Gói phần mềm ứng dụng cho tài chính 1)

Nguồn dữ liệu: **SSI FastConnect Data V3** – giảng viên cho phép dùng SSI thay/song song NEO API (đề, trang 1). Dự án dùng **cả hai**: SSI là nguồn chính, VPBankS NEO API (`src/neo_api/`) là nguồn dự phòng khi SSI đứt.
Toàn bộ "NEO API" trong đề được hiểu là "API dữ liệu cốt lõi", ở đây là SSI.

## Tệp nộp (đề mục 10)
| Thành phần | Tên tệp | Trạng thái |
|---|---|---|
| Mã nguồn | `MSSV_HoTen_NEOAPI_FinTech.zip` – README, requirements, `.env.example`, src, tests, data_sample, docs (KHÔNG có `.env`, `*.duckdb`, logs, report riêng tư) | ☐ |
| Sản phẩm chạy được | Web công khai https://ftse-flow-radar.streamlit.app · bot https://t.me/FTSERadar_bot · `streamlit run src/app/main.py` | ✅ |
| Báo cáo | `MSSV_HoTen_BaoCao.pdf` (8–12 trang, khung 10 phần – đề mục 12) | ☐ |
| Video | `MSSV_HoTen_Demo.mp4` – không lộ khóa/token/chat_id | ☐ |

## Bốn điều kiện tối thiểu (đề mục 2)
| Điều kiện | Đáp ứng |
|---|---|
| API là cốt lõi | Mọi số liệu đến từ SSI: REST (`src/ssi_api/ssi_client.py`, `src/data/backfill.py`) + **01 luồng WebSocket V3 có lưu trữ** (`src/data/recorder_ssi.py` → `raw_stream`, phiên tạm tính 2 phút/lần) |
| Lớp logic tài chính | Độ vênh D, đóng góp điểm C/CR5/ε, độ rộng & loại phiên, dòng vốn ngoại (nf, FPR, HHI, z), nghiên cứu sự kiện CAR/CAAR, DiD, cảnh báo 9 quy tắc (`src/finance`, `src/analytics`) |
| Sản phẩm chạy được | Web 10 trang · PDF Closing Report / Market Snapshot · bot Telegram chế độ khách |
| Kiểm chứng | 124 kiểm thử tự động · đối chiếu độ rộng với SSI · ε = ΔI − ΣC · quality_gate chặn báo cáo · backtest cảnh báo 60 phiên · bảng kiểm định & độ vững |

## Yêu cầu dữ liệu (đề mục 4)
| Yêu cầu | Đáp ứng |
|---|---|
| ≥ 1 WebSocket có lưu trữ hoặc ≥ 2 nhóm API | Cả hai: WebSocket V3 (indexsummary, board HOSE, room) + REST (securitiesSummary, indexSummary, OHLC, securities) |
| ≥ 3 trường kinh tế | > 15 trường: giá, KL, GTGD, mua/bán/ròng khối ngoại, room, chỉ số, số mã tăng/giảm, trần/sàn… |
| Dữ liệu theo thời gian ≥ 5–10 phiên | ~2.700 phiên lịch sử + phiên trong ngày |
| Múi giờ Asia/Ho_Chi_Minh | `src/common/timeutil.py`, mọi dấu thời gian lưu và hiển thị giờ VN |
| Chất lượng dữ liệu | thiếu/lặp/kiểu/ngày nghỉ (`build_facts.py`, `quality.py`, `data_quality_log`); phiên SSI công bố muộn tự dò và tải lại (`updater.session_gaps`); khối ngoại trong phiên ghi rõ số một phần khi bộ ghi bật muộn |
| Giới hạn tần suất | giãn cách giữa các lệnh REST, thử lại 2–4–8 s khi 429; dữ liệu trong phiên dùng WebSocket, không lặp gọi REST |
| Tái lập | `python -m src.data.rebuild_all --hash` · `data_sample/` · `test_reproducible_hash` |

## Giao diện tối thiểu (đề mục 6)
| Yêu cầu | Ở đâu |
|---|---|
| Tên, mục tiêu, người dùng | thanh bên + trang Phương pháp & giới hạn |
| Thời điểm cập nhật & trạng thái kết nối | thanh trạng thái mọi trang (● TRỰC TIẾP / tạm tính / chính thức, giờ dựng, SSI ok/degraded) |
| ≥ 3 chỉ số, ≥ 2 trực quan, bộ lọc | Tổng quan, Dẫn dắt, Khối ngoại, Watchlist (chọn phiên, chỉ số, kỳ, nhóm, mã) |
| Phân tích / cảnh báo / xếp hạng / giải thích | Chẩn đoán thị trường, cảnh báo, câu kết luận sinh từ khuôn cố định (không dùng mô hình ngôn ngữ) |
| Phương pháp & giới hạn | trang Phương pháp & giới hạn, README mục giới hạn |
| Không dữ liệu / mất kết nối / lỗi API | `components/states.py`, `safe_block`, nhãn "dữ liệu cũ", Closing Report bị chặn khi chưa có số chính thức |

## An toàn (đề mục 4, 8, 9)
| Hạng mục | Trạng thái |
|---|---|
| Không có khóa trong mã nguồn hiện tại; `.env` trong `.gitignore`; `.env.example` trống | ✅ |
| **Token Telegram cũ từng nằm trong lịch sử git (commit 14/11, 19/11) → đã /revoke trên BotFather** | ☐ (bắt buộc làm trước khi nộp) |
| Không có chức năng đặt lệnh; câu miễn trừ trên web, PDF, bot | ✅ |

## Tự chấm theo rubric (đề mục 11)
| Tiêu chí | Điểm | Bằng chứng chính | Còn yếu |
|---|---|---|---|
| 1. Vấn đề & giá trị | 15 | Câu hỏi: VN-Index có phản ánh số đông cổ phiếu không, ai kéo, khối ngoại đi cùng đến đâu | |
| 2. Khai thác API & dữ liệu | 20 | REST + WebSocket có lưu trữ, tự lấp phiên thiếu, nhãn tạm tính/chính thức | phụ thuộc máy cá nhân (IP đăng ký SSI) |
| 3. Phương pháp | 20 | công thức + ngưỡng có cơ sở (phân vị), không nhìn trước, kiểm định Holm, độ vững | nhóm đối chứng FTSE chưa ghép cặp hoàn toàn |
| 4. Kỹ thuật | 20 | mô-đun hóa, log, xử lý lỗi, 124 kiểm thử | token cũ trong lịch sử git (thu hồi) |
| 5. Sản phẩm & trải nghiệm | 10 | 10 trang, trạng thái dữ liệu minh bạch, watchlist riêng trên bản công khai | |
| 6. Kiểm thử & kiểm chứng | 10 | kiểm thử tự động, backtest cảnh báo, đối chiếu SSI | |
| 7. Tài liệu & trình bày | 5 | README, docs/notes, báo cáo | |
