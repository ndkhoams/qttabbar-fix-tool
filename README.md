# QTTabBar Fix Tool (Windows 11)

Công cụ chẩn đoán và sửa lỗi tự động cho **QTTabBar (ver 1043)** trên **Windows 11**, đóng gói thành 1 file `.exe` chạy trực tiếp (hỗ trợ cả giao diện GUI và dòng lệnh CLI).

## Hai nhóm lỗi được xử lý

### 1. Mở Control Panel bị tắt hết cửa sổ File Explorer đang mở
- Đặt các bit cấu hình trong `HKCU\Software\Quizo\QTTabBar\Config`:
  - `NoFolderVerbs = 1` (ngăn QTTabBar gắn static verb vào không gian `Folder` / Control Panel)
  - `CaptureWindow = 1`, `CaptureWindowByShellExeHook = 0`
- Xóa giá trị mặc định của `HKCU\Software\Classes\Folder\shell` (`(Default) = ""`) để `control.exe` không bị hijack vào cửa sổ Explorer đang mở.
- Khôi phục bộ verb mở thư mục vào tab dưới `HKCU\Software\Classes\Directory\shell` (`QTTabBar.openInTab`, `QTTabBar.openNewTab`, `QTTabBar.openInView`, `opennewwindow`, `QTTabBar.openNewWindow`, `QTTabBar.separator`), giữ nguyên các mục chuột phải bên thứ ba và dọn subkey lồng thừa nếu có.
- Xóa khóa `NoCapturing` nếu tồn tại để tránh crash `0xC0000005` trong `control.exe`.

### 2. Mất thanh Tab QTTabBar phía trên trên Windows 11
- Đảm bảo `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced\SeparateProcess = 1`.
- Đảm bảo `TabBarEnabled = 1`, `BandLayout\{d2bf470e-ed1c-487f-a333-2bd8835eb6ce} = 1`, `BottomTabBarEnabled = 0`, `TabBarPriority = 0`, `DisableManageBandLayout = 0`.
- Khôi phục đăng ký DeskBand QTTabBar trong `HKCU\Software\Microsoft\Internet Explorer\Toolbar\ShellBrowser` (`{D2BF470E-ED1C-487F-A333-2BD8835EB6CE}` và `ITBar7Layout`).
- Kiểm tra và khởi động lại `QT_Explorer_Taskbar.exe` (nếu đã cài).
- Kiểm tra dịch vụ **Windhawk** và các mod:
  - `local@qttabbar-top-bar-fix` (kèm sẵn mã nguồn `.wh.cpp` nhúng trong tool để khôi phục nếu mất)
  - `explorer-frame-classic` (`explorerStyle = classicRibbonUI`)
  - Khi cần thao tác với `HKLM` / dịch vụ Windhawk, giao diện có nút **Sửa kèm quyền Admin (Windhawk)** để xin UAC tự động.

## An toàn & Khởi động lại Explorer
- Tự động sao lưu registry trước khi sửa vào `%LOCALAPPDATA%\QTTabBarFixTool\backups\<timestamp>\`.
- Hỗ trợ 3 chế độ sau khi sửa:
  - Khởi động lại các cửa sổ thư mục (giữ nguyên Taskbar và tự mở lại các thư mục đang mở)
  - Khởi động lại toàn bộ `explorer.exe`
  - Chỉ ghi cấu hình, không khởi động lại Explorer

## Cách sử dụng

### Giao diện đồ họa (GUI)
Tải `QTTabBar_Fix_Tool.exe` tại trang [Releases](../../releases) và chạy trực tiếp.

### Dòng lệnh (CLI)
```bat
QTTabBar_Fix_Tool.exe --check
QTTabBar_Fix_Tool.exe --apply --restart-mode folders
QTTabBar_Fix_Tool.exe --apply --restart-mode full
```

## Build từ mã nguồn
Yêu cầu Python 3.11+ trên Windows (không cần cài thư viện runtime bên ngoài):

```bat
pip install -r requirements.txt
python -m PyInstaller --noconfirm --onefile --windowed --name QTTabBar_Fix_Tool qttabbar_fix_tool.py
```

File kết quả nằm tại `dist\QTTabBar_Fix_Tool.exe`.
