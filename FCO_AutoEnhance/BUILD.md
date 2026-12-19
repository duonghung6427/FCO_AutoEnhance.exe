# Hướng dẫn build

## 1. Build tự động bằng GitHub Actions (khuyến nghị)

1. Tạo repository GitHub và đẩy toàn bộ thư mục dự án này lên nhánh `main`.
2. Vào tab **Actions → "Build FCO Auto Enhance (Windows)" → Run workflow** (hoặc workflow tự chạy khi push).
3. Workflow (trên `windows-latest`, Python 3.12) thực hiện lần lượt:
   cài dependency → unit test → `pyinstaller fco_autoenhance.spec` (onedir, manifest `requireAdministrator`) →
   dựng thư mục `FCO_AutoEnhance_Release` → **smoke test 1:** chạy `FCO_AutoEnhance.exe --selftest` (phải thoát mã 0) →
   **smoke test 2:** mở GUI 20 giây, kiểm tra vẫn chạy và có log khởi động → nén `FCO_AutoEnhance.zip` → upload artifact.
4. Tải artifact **FCO_AutoEnhance** ở cuối trang kết quả lần chạy (GitHub bọc thêm một lớp zip; bên trong là `FCO_AutoEnhance.zip`).
   Artifact **smoke-test-reports** chứa `selftest_report.txt/json` và log để kiểm tra kết quả đánh giá WGC/PrintWindow/PostMessage trên runner.

Nếu bước nào thất bại, workflow dừng và **không** tạo artifact `FCO_AutoEnhance`; xem log của bước đó và artifact `smoke-test-reports`.

## 2. Build thủ công trên Windows 11 64-bit

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-build.txt
set QT_QPA_PLATFORM=offscreen
python -m unittest discover -s tests -t . -v
pyinstaller --noconfirm --clean fco_autoenhance.spec
dist\FCO_AutoEnhance\FCO_AutoEnhance.exe --selftest
```

## 3. Chạy từ source (phát triển)

```bat
python main.py            :: chạy ứng dụng (nên mở terminal bằng quyền Administrator)
python main.py --selftest :: tự kiểm tra
```

## 4. Cấu trúc

| Đường dẫn | Vai trò |
|---|---|
| `main.py` | Điểm vào, tham số `--selftest` |
| `src/win32api.py` | Binding Win32 bằng ctypes (có `argtypes/restype`) |
| `src/privilege.py` | Elevation + Integrity Level, đánh giá tương thích quyền |
| `src/window_manager.py` | Dò `fczf.exe`, cửa sổ, trạng thái che/thu nhỏ |
| `src/screen_capture.py` | Backend WGC / PrintWindow / Màn hình + điều phối theo trạng thái |
| `src/layout.py`, `src/vision.py` | Mốc neo đa tỉ lệ, ánh xạ ROI, overlay |
| `src/card_recognition.py`, `src/ocr_engine.py` | Nhận diện giao diện + OCR có độ tin cậy thật |
| `src/input_controller.py` | PostMessage + xác nhận phản hồi |
| `src/workflow.py` | Vòng lặp tự động và điều kiện dừng |
| `src/monitor.py` | Luồng nền: dò game, preview, nhận diện |
| `src/diagnostics.py`, `src/selftest.py` | Chẩn đoán trên máy có game; tự kiểm tra bản build |
| `tools/make_templates.py` | Sinh template mốc neo từ ảnh tham chiếu |
| `assets/references`, `assets/templates` | Ảnh tham chiếu và template |

Cập nhật template khi có ảnh tham chiếu mới: thay ảnh trong `assets/references` rồi chạy `python tools/make_templates.py`.
