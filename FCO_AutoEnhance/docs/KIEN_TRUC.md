# Kiến trúc & đánh giá kỹ thuật

## Ba lớp tách biệt
1. **Capture** (lấy ảnh) → `screen_capture.py`
2. **Nhận diện** (hiểu ảnh) → `card_recognition.py`
3. **Input** (tác động vào game) → `input_controller.py`
Lỗi ở lớp nào được báo đúng lớp đó (log ghi rõ "Capture thất bại" / "Không tìm thấy mốc neo" / "PostMessage thất bại" / "chưa được xác nhận").

## Capture theo trạng thái (lý thuyết — đo thực tế bằng nút *Chẩn đoán Capture*)
| Phương pháp | Hiển thị | Bị che | Thu nhỏ | Phụ thuộc desktop | Cần game render |
|---|---|---|---|---|---|
| WGC theo HWND | Có | Dự kiến có (nội dung từ DWM) | Không có frame mới | Không | Có |
| PrintWindow RENDERFULLCONTENT | Tùy game (DirectX hay đen) | Tùy game | Không | Không | Tùy |
| Chụp màn hình / Desktop Duplication | Có | **SAI** (lấy ảnh cửa sổ che) | Không | Có | Có |

Chụp màn hình chỉ được dùng khi kiểm tra điểm mẫu xác nhận vùng client không bị cửa sổ khác che.

## Input
| Phương pháp | Chuột thật | Foreground | Ghi chú |
|---|---|---|---|
| SendInput (bản cũ) | Di chuyển | Cần | Bị UIPI chặn; đã gỡ bỏ |
| PostMessage WM_LBUTTON* | Không | Không | Chỉ hoạt động nếu game đọc message cửa sổ; luôn xác nhận bằng so sánh ảnh |

## FOT4.exe (phân tích tĩnh, chỉ phần có bằng chứng)
Import table của launcher có `PostMessageW`, `SendMessageW`, `SetWindowsHookExW`, `keybd_event`, `BitBlt`, `GetDC`, `OpenProcess(Token)`,
`LoadLibrary/GetProcAddress/VirtualAlloc`. Đây là import của launcher; không đủ để kết luận phương pháp capture/input của các DLL nạp sau.
