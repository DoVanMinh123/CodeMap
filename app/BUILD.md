# Build app CodeMap

Cho người duy trì công cụ. Người dùng app đọc [README.md](README.md).

## Cách làm

App = trang web của skill (`iw-code-map/assets/web`) trong cửa sổ **WebView2** (thư viện **pywebview**), chạy chung **một server** với skill (`iw-code-map/scripts/server.py`). Không có code riêng cho app ngoài vỏ cửa sổ:

| File | Việc |
| --- | --- |
| `app.py` | Mở server trong cùng tiến trình (cổng 8780 trở lên, `app_mode=True`), mở lại project lần trước nếu `map.db` đã sẵn, mở cửa sổ. `Api.pick_folder` (hộp chọn thư mục) và `Api.open_url` (link VS Code / web mở ra ngoài) cho trang gọi qua `window.pywebview.api`. |
| `cli.py` | `codemap-cli.exe`: mọi lệnh của `codemap.py`; `--run <bước>` chạy một bước làm tiến trình riêng (`unity_wiring` khi dựng, `mcp_map` cho Hỏi AI). |
| `codemap.spec` | PyInstaller: hai exe chung một thư mục; trong `_internal/` có web, luật chat, mã nguồn indexer (để mã băm khớp với skill → dùng lại bản đồ cũ được) và indexer self-contained. |
| `installer.iss` | Inno Setup: cài cho riêng người dùng (`%LOCALAPPDATA%\Programs\CodeMap`), không cần admin. |
| `build.ps1` | Làm cả 5 bước bên dưới. |
| `make_icon.py` | Vẽ lại `codemap.ico` (cần Pillow). |

Phần dùng chung với skill nằm ở `iw-code-map/scripts/runtime.py`: chỗ của asset/indexer, cách chạy bước con (`python x.py` hay `codemap-cli.exe --run x`), và tắt cửa sổ console của tiến trình con khi chạy trong app.

## Build

Máy build cần: Python 3.11+, .NET SDK 10, mạng lần đầu.

```powershell
powershell -File app\build.ps1 -Version 1.0.0
```

1. Tạo `app\.venv`, cài `requirements-build.txt` (PyInstaller, pywebview).
2. `dotnet publish` indexer self-contained một file → `app\build\indexer\CodeMapIndexer.exe` (~43 MB).
3. Ghi `version.txt` + thông tin phiên bản cho exe.
4. PyInstaller → `app\dist\CodeMap\` (~75 MB), chạy thử `codemap-cli.exe home`.
5. Inno Setup → `app\dist\CodeMap-Setup-<version>.exe`. Chưa có Inno Setup thì script tải và cài riêng vào `app\.tools\InnoSetup` (không cài vào hệ thống). Bỏ bước này: `-SkipInstaller`.

Máy chặn chạy script PowerShell thì thêm `-ExecutionPolicy Bypass` (chỉ cho lần chạy này).

## Kiểm tra trước khi phát hành

- Bản đồ app dựng phải **giống hệt** bản skill dựng (trừ `generated` và các số giây): dựng cùng project bằng `codemap-cli.exe build` và `python codemap.py build` với hai `IW_CODEMAP_HOME` khác nhau, so `map.json`.
- Mở app: chọn project → Dựng → Toàn cảnh hiện; nút cam Dựng lại chạy; Hỏi AI gọi được công cụ `map_*`.
- Không cửa sổ console đen nào bật lên khi dựng / hỏi AI.
- Thử điều khiển trang trong app: đặt `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9223` trước khi mở app, rồi dùng DevTools protocol ở `http://127.0.0.1:9223/json`.

## Lưu ý

- `js_api` của pywebview đưa **mọi thuộc tính công khai** của object cho trang và đi sâu vào từng object: thuộc tính phải bắt đầu bằng `_` (để `window` công khai từng làm app ăn hơn 1,4 GB RAM).
- pywebview mặc định `private_mode=True` (mất localStorage mỗi lần mở) và `text_select=False` (không bôi chọn code được): app đặt ngược lại. Cài đặt trang lưu theo địa chỉ, nên app luôn thử cổng 8780 trước.
- App chưa ký số: Windows SmartScreen cảnh báo lần đầu. Có chứng chỉ ký code thì ký `CodeMap.exe`, `codemap-cli.exe`, `CodeMapIndexer.exe` và bộ cài (`signtool`).
- Gỡ app không xóa bản đồ (`%USERPROFILE%\.iw-code-map` hoặc thư mục đã chọn) và `%USERPROFILE%\.iw-code-map-app.json` (danh sách project gần đây).
- License đi kèm: Python (PSF), pywebview / bottle / proxy_tools (BSD), pythonnet (MIT), .NET runtime + Roslyn (MIT), thư viện web trong `assets/web/vendor` (MIT). Không chép code GitNexus.
