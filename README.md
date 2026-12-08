# FTSE Flow Radar 3.2

**Radar dòng vốn ngoại và độ vênh thị trường chứng khoán Việt Nam trong giai đoạn nâng hạng FTSE.** Sản phẩm gồm web Streamlit, báo cáo PDF và bot Telegram. Hệ thống cho biết mỗi phiên: VN-Index có phản ánh đúng số đông cổ phiếu không, mã nào kéo chỉ số, khối ngoại có đứng sau không, và danh mục của người dùng bị ảnh hưởng ra sao.

- **Web:** https://ftse-flow-radar.streamlit.app · **Bot:** https://t.me/FTSERadar_bot
- **Nguồn dữ liệu:** API trực tiếp từ **SSI FastConnect V3** (nguồn chính) và **VPBankS NEO API** (nguồn dự phòng khi SSI đứt). Không dùng dữ liệu giả lập.

*Đề tài nghiên cứu học thuật – không mang tính chất khuyến nghị đầu tư.*

---

## 1. Vấn đề, người dùng và giải pháp

VN-Index tính theo vốn hóa, nên vài mã lớn (họ Vingroup, ngân hàng) có thể kéo chỉ số đi ngược với phần lớn cổ phiếu. Giai đoạn nâng hạng FTSE (công bố 08/10/2025, hiệu lực 21/09/2026) làm điều này rõ hơn, vì dòng vốn ngoại dồn vào chính nhóm mã lớn đó. Bảng giá cho biết chỉ số tăng hay giảm, nhưng không trả lời được bốn câu hỏi dưới đây.

**Người dùng:** nhà đầu tư cá nhân, chuyên viên phân tích, sinh viên tài chính.

| Câu hỏi | Sản phẩm trả lời bằng | Ở đâu |
|---|---|---|
| Chỉ số có đại diện cho số đông cổ phiếu? | Độ vênh D, độ rộng, loại phiên | Tổng quan · Dẫn dắt & độ vênh |
| Mã nào tạo ra biến động? | Điểm đóng góp từng mã, CR5, chỉ số loại trừ một họ | Tổng quan · Dẫn dắt & độ vênh |
| Khối ngoại có đứng sau không? | Ròng chuẩn hóa nf, z 60 phiên, HHI, chiều giá – ngoại | Ra-đa khối ngoại |
| Danh mục của tôi bị ảnh hưởng ra sao? | Phản ứng so với thị trường, β, cảnh báo web/bot | Watchlist Impact · Bot |

Ngoài ra, sản phẩm có phần nghiên cứu sự kiện nâng hạng FTSE (27 mã so với nhóm đối chứng), chẩn đoán kỹ thuật VN-Index và xếp hạng ngành, cổ phiếu.

---

## 2. Kiến trúc sản phẩm và tính năng chính

```
SSI FastConnect V3 ─┐                                                                        ┌─► Web Streamlit (13 trang)
  REST (lịch sử,    ├─► Thu thập ─► Kho DuckDB ─► Chỉ báo tài chính ─► Phân tích, cảnh báo ─┼─► Báo cáo PDF
  cuối ngày)        │   src/ssi_api  raw → fact   src/finance          src/analytics          └─► Bot Telegram
  WebSocket (trong  │   src/data     → indicator
  phiên)            │
VPBankS NEO ────────┘  (dự phòng khi SSI đứt – src/neo_api)
```

Web, PDF và bot cùng đọc một kho chỉ báo, nên số liệu ở cả ba kênh luôn khớp nhau.

**Tính năng chính**

| Tính năng | Mô tả |
|---|---|
| Số liệu trong phiên gần thời gian thực | Bộ ghi WebSocket theo dõi cả sàn HOSE; cứ ~90 giây dựng lại phiên tạm tính và tính lại toàn bộ chỉ báo (mỗi lượt ~30–40 giây) rồi đẩy lên bản công khai. Web tự làm mới, số liệu mới trong vòng 1–2 phút. Đợt ATO 09:00–09:15 chưa có lệnh khớp nên phiên tạm tính bắt đầu từ ~09:16 |
| Chốt phiên và số chính thức | 15:05 chốt tạm từ luồng để có kết quả ngay. Khi SSI công bố số cuối ngày (thường 15:30–16:00) hệ thống tải **toàn bộ số đóng cửa**, thay bản tạm tính, rồi **dọn dữ liệu trong phiên**: xóa kho phụ và ảnh chụp tạm tính, làm gọn tin WebSocket còn 1 tin/kênh/phút (giảm ~93%) và xóa hẳn các phiên cũ hơn `retention.stream_sessions`. Phân tích vĩ mô trong ngày chạy trên số đóng cửa |
| Bản công khai tự cập nhật | Máy chủ đám mây không gọi được SSI (SSI chỉ cho IP đã đăng ký), nên máy cá nhân đẩy gói dữ liệu Parquet lên GitHub và Streamlit Cloud tự dựng lại |
| Kiểu bảng điện | Độ sâu (số mã theo mức % giá), độ rộng theo từng phút, thanh khoản so với TB20 cùng thời điểm, 10 mã đẩy lên và 10 mã kéo xuống chỉ số, cung – cầu khối ngoại trong phiên |
| Phân tích riêng của đề tài | Độ vênh D và phân vị 250 phiên, CR5, chỉ số loại trừ họ Vingroup, khối ngoại chuẩn hóa, trạng thái "khối nội hấp thụ", nghiên cứu sự kiện FTSE (CAAR, DiD), chẩn đoán 5 bước, kịch bản theo dõi |
| Xếp hạng ngành và cổ phiếu | Điểm 0–100 theo 4 trụ cột có trọng số bằng nhau; điểm ngành là trung vị điểm các mã trong ngành |
| Cảnh báo | 9 quy tắc đã kiểm định bằng backtest, cộng ngưỡng giá theo độ nhạy. Người dùng bật ở trang Watchlist, nhận **trên web** (thông báo nổi), **qua bot** hoặc cả hai |
| Báo cáo PDF | Trong phiên chỉ xuất được *Market Snapshot* (số liệu tạm tính); *Closing Report* mở sau khi phiên kết thúc và SSI công bố số đóng cửa chính thức |
| Bot Telegram | Menu tra cứu, thẻ phân tích từng mã, bản tin 11:35 và 15:15, cảnh báo tự động 2 phút/lần; ai cũng dùng được ở chế độ khách |
| Nguồn dự phòng NEO | SSI WebSocket đứt thì hệ thống lấy số liệu phiên từ VPBankS NEO. Nếu NEO cũng không gọi được, hệ thống trả lại cơ chế tự bật lại SSI |

**Công nghệ:** Python 3.12 · DuckDB · Streamlit + Plotly · fpdf2 + matplotlib · python-telegram-bot · ssi-sdk.

---

## 3. Dữ liệu và phương pháp tài chính

### Dữ liệu

| Nguồn | Endpoint / kênh | Dùng cho |
|---|---|---|
| SSI REST | `auth/token` · `securitiesByBoard` · `masterdata` · `securitiesSummary` · `indexSummary` · `ohlc` (1d, 5m, 1m) · `indexList` | Lịch sử từ 04/01/2016 (2.723 phiên, ~490 mã HOSE), số cuối ngày, giá tham chiếu, ngành ICB |
| SSI WebSocket | `trade` (cả sàn HOSE) · `room` (khối ngoại) · `indexsummary` · `trade.index` | Số liệu trong phiên; tin gốc lưu trong bảng `raw_stream` |
| VPBankS NEO (dự phòng) | `auth/token` · `stock/stockDetail` · `market/marketIndexDetail` | Thay SSI trong phiên khi SSI đứt; IP phải được VPBankS đăng ký |

**Xử lý dữ liệu:**
- JSON gốc được lưu nguyên văn (`raw_*`), sau đó chuẩn hóa sang `fact_*` rồi `indicator_*`.
- Ưu tiên nguồn: SSI REST > SSI WebSocket > NEO.
- Chuẩn hóa đơn vị và thang giá.
- Giới hạn tần suất 20 yêu cầu/giây, tự thử lại khi gặp lỗi 429/5xx.
- Có khóa chống chạy chồng.
- Thời gian lưu theo giờ Việt Nam.
- Kiểm tra chất lượng hằng ngày: độ đầy đủ ≥ 98%, độ rộng khớp SSI, sai số tái lập chỉ số ε.

### Phương pháp

| Chỉ báo | Cách tính | Ý nghĩa |
|---|---|---|
| Độ vênh **D** | r VN-Index − trung vị lợi suất cổ phiếu | Chỉ số lệch khỏi cổ phiếu điển hình bao nhiêu |
| Đóng góp **C**, **CR5**, ε | C = I(t−1)·w·r; CR5 = Σ\|C\| 5 mã lớn nhất / Σ\|C\|; ε = ΔI − ΣC | Ai kéo chỉ số; ε kiểm tra độ chính xác (trung vị ~0,3 điểm) |
| Khối ngoại | NF = mua − bán; nf = NF / GTGD; FPR; HHI; z theo 60 phiên | So sánh được giữa các mã và giữa các phiên |
| Chiều giá – ngoại | Dấu NF × dấu giá khi \|nf\| ≥ 5% và \|r\| ≥ 0,5% | Khối ngoại đứng sau hay ngược chiều giá |
| Sự kiện FTSE | CAR/CAAR (mô hình thị trường), BMP, Kolari–Pynnönen; DiD với hiệu ứng cố định; Newey–West; hiệu chỉnh Holm | Nhóm 27 mã FTSE có khác nhóm đối chứng quanh các mốc không |
| Kỹ thuật | MA20/50/200, RSI(14), MACD, cấu trúc đỉnh – đáy; biên dao động EWMA (λ = 0,94) | Mô tả xu hướng và vùng dao động bình thường |
| Xếp hạng | Xếp hạng phần trăm của xu hướng 20 phiên, động lượng 5 phiên, khối ngoại 20 phiên, khối lượng/TB20; trọng số bằng nhau | Điểm 0–100 mô tả trạng thái tương đối, không dự báo |
| Cảnh báo | Ngưỡng từ phân vị lịch sử, \|z\| ≥ 2, \|r VN-Index\| ≥ 2,5% (phân vị 95) | Ngưỡng có cơ sở thống kê, có backtest |

Phân vị, z và biên dao động chỉ dùng dữ liệu tới phiên t−1 (không nhìn trước). Tham số nằm trong `config/settings.yaml` và không chỉnh theo kết quả. Trong phiên, các đại lượng cộng dồn (GTGD, khối lượng) được so với TB20 quy về cùng thời điểm. Công thức đầy đủ có trên trang *Phương pháp & giới hạn*.

---

## 4. Giao diện sản phẩm

| Trang | Nội dung |
|---|---|
| **Tổng quan thị trường** | 4 chỉ số → tóm tắt phiên → [độ sâu \| độ rộng \| thanh khoản] → 10 mã đẩy lên / 10 mã kéo xuống → [top khối ngoại \| bản đồ thị trường] → cổ phiếu nổi bật & biến động ngành |
| **Chẩn đoán thị trường** | Xếp hạng ngành & cổ phiếu · tổng kết phiên (chẩn đoán 5 bước) · phân tích kỹ thuật · dòng tiền & cấu trúc · kịch bản theo dõi |
| **Dẫn dắt & độ vênh** | 10 mã đẩy lên / kéo xuống, bảng đóng góp, theo họ và ngành · độ vênh qua thời gian · chỉ số phụ thuộc mã lớn |
| **Ra-đa khối ngoại** | Mua bán trong phiên (cung – cầu theo thời gian, top 10, xếp hạng) · theo ngành & nhóm · diễn biến nhiều phiên |
| **Watchlist Impact** | Quản lý danh mục · 🔔 bật cảnh báo (web / bot / cả hai, độ nhạy) · hồ sơ từng mã, phơi nhiễm với nhóm dẫn dắt |
| **Báo cáo PDF · Bot Telegram** | Xuất và tải báo cáo · giới thiệu bot, tin mẫu, nút mở bot |
| **Sự kiện FTSE · Kiểm chứng · Phương pháp** | Nghiên cứu sự kiện · backtest, chất lượng dữ liệu, kết nối SSI · công thức và giới hạn |

Mọi trang đều có thanh trạng thái (giờ cập nhật, nguồn, trạng thái SSI, độ đầy đủ, nhãn TRỰC TIẾP / ĐÓNG CỬA TẠM TÍNH), bộ chọn phiên, và dòng nhắc không phải khuyến nghị đầu tư. Một khối bị lỗi chỉ báo lỗi tại chỗ, không làm treo cả trang.

---

## 5. Hạn chế

- Vốn hóa được xấp xỉ bằng số cổ phiếu niêm yết (chưa tính free-float), nên đóng góp C là ước tính; sai số được đo bằng ε.
- Chỉ tách được khối ngoại; khối nội = − khối ngoại, chưa phân biệt tổ chức và cá nhân.
- Tương quan cùng phiên không phải quan hệ nhân quả. Mẫu FTSE nhỏ (27 mã), giai đoạn sau hiệu lực còn ngắn.
- Phân tích chuyên sâu chỉ làm trên HOSE; HNX và UPCoM chỉ hiện điểm chỉ số. Hướng phát triển: thêm bộ chọn sàn.
- Số liệu trong phiên cần máy cá nhân chạy bộ ghi. Nếu bộ ghi bật giữa phiên, số khối ngoại tạm tính chỉ là một phần (giao diện có ghi rõ).
- Bản công khai cập nhật qua GitHub nên lịch sử git lớn dần.
- NEO chỉ có số liệu phiên hiện tại và phụ thuộc IP đã đăng ký; mạng IP động có thể bị VPBankS chặn.
- SSI không cung cấp định giá (P/E, P/B) hay số liệu vĩ mô.

---

## 6. Cài đặt, chạy và xử lý lỗi

**Yêu cầu:** Windows 10/11, Python 3.12, Git.

```powershell
git clone https://github.com/MinhChau536/Rada-dong-von-ngoai-va-do-venh-thi-truong.git
cd Rada-dong-von-ngoai-va-do-venh-thi-truong
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env          # rồi điền khóa vào .env
python run.py                   # cập nhật dữ liệu → bot → web tại http://localhost:8501
```

Lần chạy đầu, kho `data/ffr.duckdb` tự dựng từ `data/snapshot/` (khoảng 30 giây), nên xem được ngay cả khi chưa có khóa SSI.

**Biến môi trường `.env`** (không bao giờ đẩy lên GitHub)

| Biến | Ý nghĩa |
|---|---|
| `SSI_API_KEY`, `SSI_API_SECRET` | Khóa SSI FastConnect V3, nhóm quyền Market Data, tạo tại developers.ssi.com.vn |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_IDS` | Token bot (@BotFather) và chat_id quản trị viên (@userinfobot) |
| `NEO_USERNAME`, `NEO_PASSWORD` | Tài khoản VPBankS NEO API (không bắt buộc; hệ thống tự đăng nhập lấy token 8 giờ) |

**Chạy hằng ngày** – bình thường không cần làm gì: hai tác vụ Windows (`python tools/schedule_windows.py`) tự bật
bot lúc 08:30 và bộ ghi luồng lúc 08:50 các ngày T2–T6; bộ ghi đẩy số liệu trong phiên lên GitHub mỗi ~90 giây, sau
15:05 tự tải số đóng cửa chính thức rồi đẩy tiếp. Điều kiện duy nhất là máy có bật trong ngày. Khi cần làm tay
(máy tắt cả ngày, hoặc muốn có số ngay):

```powershell
cd "D:\ĐH- năm 3( kì 1)\PMTC 1\cuối kì _ rada vốn ngọai"
.venv\Scripts\python.exe -m src.data.updater --status   # xem kho đang tới phiên nào
.venv\Scripts\python.exe -m src.data.updater            # tải bù + tính lại + đẩy lên GitHub
```

**Lệnh thường dùng**

| Việc | Lệnh |
|---|---|
| Chỉ web / chỉ bot | `streamlit run src/app/main.py` · `python -m src.bot.bot` |
| Tải phiên mới + tính lại | `python -m src.data.updater` |
| Ghi luồng trong phiên | `python -m src.data.recorder_ssi` |
| Xuất PDF | `python -m src.reports.closing` · `python -m src.reports.snapshot` |
| Đẩy dữ liệu lên bản công khai | `python -m tools.publish_data` |
| Tự động hằng ngày (bộ ghi 08:50, bot) | `python tools/schedule_windows.py` (`--status`, `--remove`) |
| Kiểm tra kết nối NEO | `python -m src.neo_api.neo_client` |
| Kiểm thử (160 bài, không cần mạng) | `python -m pytest` |

**Deploy Streamlit Cloud:** tại share.streamlit.io chọn repo này, branch `main`, file `src/app/main.py`, Python 3.12, không cần secrets. Mỗi lần `git push`, bản công khai tự cập nhật.

**Lỗi thường gặp**

| Hiện tượng | Cách xử lý |
|---|---|
| `running scripts is disabled` khi kích hoạt `.venv` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `pip install` lỗi khi build gói | Kiểm tra đúng Python 3.12 (`python --version`); nâng pip: `python -m pip install -U pip` |
| SSI trả 401/403 | Khóa sai hoặc chưa được cấp quyền Market Data; IP máy chưa đăng ký với SSI |
| NEO đăng nhập được nhưng lấy dữ liệu báo 401 | IP hiện tại không có trong danh sách IP VPBankS đã đăng ký (IP nhà mạng có thể đổi) → cập nhật IP với VPBankS; trong lúc đó hệ thống vẫn chạy bằng SSI |
| Trong giờ giao dịch web báo "Chưa có phiên tạm tính" | Chờ 1–2 phút; xem `logs/job_recorder.log`; kiểm tra kết nối ở trang Kiểm chứng & dữ liệu |
| Sau giờ đóng cửa chưa có phiên hôm nay | SSI công bố số cuối ngày muộn, hệ thống tự tải khi có. Tải ngay: `python -m src.data.updater` |
| Bản công khai không có số trong phiên | Máy cá nhân phải đang chạy bộ ghi (`python run.py` hoặc Task Scheduler) và không có commit code chưa đẩy |
| Bot không trả lời / lỗi *Conflict* | Bot phải đang chạy trên máy tác giả; *Conflict* nghĩa là có tiến trình bot khác dùng cùng token → tắt bớt một tiến trình |
| "Đang có tiến trình cập nhật khác" | Một lần cập nhật đang chạy; khóa quá 3 giờ sẽ tự gỡ |
| Closing Report không xuất được | Trong phiên chỉ xuất được Market Snapshot; sau 15:00 cần chờ SSI công bố số đóng cửa |
| Cửa sổ `git.exe` bật lên liên tục | Đã sửa: bộ đẩy dữ liệu chạy git ở chế độ ẩn. Cập nhật mã mới (`git pull`) rồi chạy lại bộ ghi |

---

Dữ liệu thị trường thuộc SSI và VPBankS, chỉ dùng cho mục đích học thuật. Font Be Vietnam Pro theo SIL Open Font License.
