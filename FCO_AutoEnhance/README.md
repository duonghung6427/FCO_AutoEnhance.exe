# FCO Auto Enhance

Công cụ tự động hóa màn hình **Nâng cấp cầu thủ** của FC Online (`fczf.exe`): tự nhận diện game, tự capture và phân tích giao diện,
gửi click nền (không chiếm chuột thật) và chỉ ghi nhận thành công khi game thực sự phản hồi.

> **Tình trạng kiểm chứng:** logic, nhận diện trên ảnh tham chiếu và đóng gói đã được kiểm thử. **Capture/Input trên FC Online thật
> CHƯA được kiểm thử** (xem bảng ở cuối). Hãy chạy mục *Chẩn đoán* trong ứng dụng trên máy có game trước khi tin tưởng tự động hóa.

## Chạy ứng dụng (bản Windows đã đóng gói)

1. Giải nén **đầy đủ** `FCO_AutoEnhance.zip`, mở thư mục `FCO_AutoEnhance_Release`.
2. Chạy `FCO_AutoEnhance.exe` (hoặc `run.bat`). Windows sẽ hiện hộp thoại UAC: **chọn Yes** — ứng dụng cần quyền Administrator
   (manifest `requireAdministrator`) để gửi thông điệp vào game nếu game chạy quyền cao.
3. Mở FC Online (`fczf.exe`). Ứng dụng tự dò tiến trình, tự capture và hiển thị xem trước kèm khung nhận diện — **không cần bấm chụp**.
4. Vào màn hình *Nâng cấp cầu thủ → Cầu thủ đang sở hữu*, chọn thẻ và phôi như bình thường. Khi phần *Nhận diện* báo THÀNH CÔNG
   và trạng thái là "Sẵn sàng nâng cấp" thì bấm **Start**.

Không cần cài Python hay thư viện. Dữ liệu ghi (cấu hình người dùng, `logs/`, `debug/`) nằm cạnh file EXE
(hoặc `%LOCALAPPDATA%\FCO_AutoEnhance` nếu thư mục không ghi được).

`selftest.bat` chạy tự kiểm tra headless và in báo cáo (`logs\selftest_report.txt`).

## Giao diện

| Thành phần | Ý nghĩa |
|---|---|
| Kết nối game | Đã/chưa thấy cửa sổ game, kích thước, HWND |
| PID / tiến trình | PID chính, tiến trình phụ, đường dẫn đầy đủ của `fczf.exe` |
| Quyền Administrator | Quyền (Elevation + Integrity Level) của tool **và** game, kèm PID hai bên. Chỉ báo thiếu quyền khi đã **xác minh** |
| Capture | Phương pháp đang dùng (WGC/PrintWindow/Màn hình), trạng thái cửa sổ, kích thước, tuổi frame, FPS |
| Xem trước | Ảnh game tự cập nhật + khung nhận diện + độ tin cậy từng vùng |
| Kết quả nhận diện | Giao diện, trạng thái, độ tin cậy (đo từ ảnh), thành công/thất bại, ghi chú lý do |
| Start / Stop / Emergency Stop | Emergency Stop chặn input ngay lập tức. Phím nóng **F12** |
| Chẩn đoán Capture | Đo từng backend ở trạng thái hiện tại; chạy lần lượt khi game hiển thị / bị che / thu nhỏ để có bảng đánh giá |
| Kiểm tra Input | Rê chuột nền vào nút (KHÔNG click) rồi xem game có đổi hiệu ứng hover không |

## Cách hoạt động

* **Nhận diện game:** tìm đúng tên `fczf.exe`, đọc đường dẫn đầy đủ, chọn cửa sổ hợp lệ của chính PID đó. Không còn dò theo tiêu đề trên tiến trình khác.
* **Capture:** `WGC (theo HWND)` → `PrintWindow` → chụp màn hình (chỉ khi cửa sổ không bị che). Ảnh đen hoặc ảnh cũ bị từ chối.
* **Nhận diện giao diện:** tìm mốc neo (dải 3 tab) ở mọi tỉ lệ bằng template matching, suy ra tỉ lệ/vị trí, đo gạch chân tab, OCR (RapidOCR)
  các trường OVR, cấp thẻ, số phôi. Độ tin cậy là số đo thật, không phải hằng số.
* **Input:** `PostMessage` (WM_MOUSEMOVE/LBUTTONDOWN/LBUTTONUP) tới cửa sổ game; không dùng `SendInput`, không di chuyển chuột thật, không cần foreground.
  Mỗi click được **xác nhận** bằng so sánh ảnh trước/sau; không phản hồi → không tính là thành công và dừng với lý do rõ ràng.
* **An toàn:** không bao giờ click ở tab *Mua hàng loạt*; kiểm tra lại trạng thái ngay trước mỗi click; dừng khi capture lỗi liên tục, game không phản hồi,
  thiếu phôi, đạt cấp mục tiêu hoặc không tiến triển.

Phạm vi hiện tại: tool bấm nút **Tiếp theo** khi người dùng đã chọn đủ phôi (bộ đếm `a/5` ≥ số phôi cấu hình và nút đã sáng). Tool **không tự chọn phôi**.
Kết quả mỗi lần được suy ra từ thay đổi cấp thẻ (OCR) trước/sau; nếu không đọc được thì ghi là "không rõ".

## Giới hạn kỹ thuật đã biết

* **Game thu nhỏ xuống Taskbar:** không có phương pháp hợp lệ nào lấy được frame mới của cửa sổ DirectX đang thu nhỏ (WGC không có frame mới,
  PrintWindow không có nội dung) và game không xử lý chuột khi thu nhỏ. Công cụ báo rõ giới hạn này. Tùy chọn *Khôi phục cửa sổ không giành focus*
  (`SW_SHOWNOACTIVATE`) là phương án thay thế, mặc định tắt, chưa kiểm chứng.
* **Click nền bằng PostMessage** chỉ hoạt động nếu game đọc thông điệp cửa sổ. Nếu game dùng Raw Input/DirectInput/`GetCursorPos`, click sẽ không có tác dụng
  và công cụ sẽ báo "game không phản hồi". Đó là giới hạn của phương pháp, không phải lỗi che giấu.
* **UIPI:** game chạy quyền cao hơn tool → Windows chặn thông điệp. Luôn chạy tool bằng Administrator.
* **Giao diện:** mốc neo và ROI được hiệu chuẩn từ 2 ảnh tham chiếu (1024 px). Giả định UI co giãn đồng đều theo cửa sổ. Màn hình/hộp thoại sau khi bấm
  "Tiếp theo" (xác nhận, hiệu ứng, kết quả) chưa có ảnh tham chiếu; ngưỡng "nút đang sáng" (độ bão hòa màu) chưa hiệu chuẩn với nút đang bật.
* Game có cơ chế bảo vệ chặn capture (ví dụ cờ chống chụp màn hình) sẽ cho ảnh đen; công cụ phát hiện và báo lỗi thay vì chạy tiếp.

## Cấu hình

`config/user_config.json` (tạo cạnh EXE sau lần chạy đầu). ROI mặc định nằm trong code; chỉ ghi đè trong `roi_overrides`.
ROI trong file cấu hình phiên bản cũ bị bỏ qua (từng khiến click sai vị trí).

## Phát triển

Xem `BUILD.md` (chạy từ source, test, build bằng GitHub Actions) và `docs/KIEN_TRUC.md`.

## Kết quả kiểm thử

| Hạng mục | Trạng thái |
|---|---|
| Unit test logic (config, quyền, dò game, capture, input, workflow, UI offscreen) | Đã chạy, đạt (Linux) |
| Nhận diện trên 2 ảnh tham chiếu ở nhiều tỉ lệ (OCR thật), kể cả letterbox | Đã chạy, đạt (Linux) |
| Build PyInstaller onedir + chạy bản đã build (`--selftest`, mở GUI) | Đã chạy trên **Linux** để kiểm tra tài nguyên/đường dẫn |
| Build EXE Windows, manifest UAC, smoke test EXE | Do **GitHub Actions (Windows runner)** thực hiện — xem log của lần chạy |
| WGC / PrintWindow / PostMessage trên cửa sổ thử nghiệm | Chạy trong selftest trên Windows runner (INFO, không phải FC Online) |
| Binding Win32 (ctypes) trên Windows thật | Kiểm tra bởi selftest trên Windows runner |
| **Capture FC Online (hiển thị / bị che / thu nhỏ)** | **CHƯA kiểm thử** — dùng nút *Chẩn đoán Capture* |
| **Input vào FC Online (PostMessage có được game nhận không)** | **CHƯA kiểm thử** — dùng *Kiểm tra Input*, rồi thử Start với 1 lần |
| Độ chính xác nhận diện trên game thật ở độ phân giải 2560×1440 | **CHƯA kiểm thử** (chỉ có ảnh tham chiếu 1024 px) |
