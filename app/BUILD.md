# Build app CodeMap

Cho người duy trì công cụ. Người dùng app đọc [README.md](README.md).

## Cách làm

App = trang web của skill (`iw-code-map/assets/web`) trong một cửa sổ riêng (thư viện **pywebview**; Windows dùng **WebView2**, macOS dùng WebKit có sẵn), chạy chung **một server** với skill (`iw-code-map/scripts/server.py`). Không có code riêng cho app ngoài vỏ cửa sổ:

| File | Việc |
| --- | --- |
| `app.py` | Mở server trong cùng tiến trình (cổng 8780 trở lên, `app_mode=True`), mở lại project lần trước nếu `map.db` đã sẵn, mở cửa sổ. `Api.pick_folder` (hộp chọn thư mục) và `Api.open_url` (link VS Code / web mở ra ngoài) cho trang gọi qua `window.pywebview.api`. |
| `cli.py` | `codemap-cli.exe`: mọi lệnh của `codemap.py`; `--run <bước>` chạy một bước làm tiến trình riêng (`unity_wiring` khi dựng, `mcp_map` cho Hỏi AI); `mcp` = server MCP cho Claude Code / Codex (`mcp_server.py`). |
| `codemap.spec` | PyInstaller: hai exe chung một thư mục; trong `_internal/` có web, luật chat, mã nguồn indexer (để mã băm khớp với skill → dùng lại bản đồ cũ được) và indexer self-contained. |
| `installer.iss` | Inno Setup: cài cho riêng người dùng (`%LOCALAPPDATA%\Programs\CodeMap`), không cần admin. `CloseApplications=force`: Claude Code / Codex giữ `codemap-cli.exe mcp` chạy suốt phiên, bộ cài phải tắt được nó mới thay được file. Gỡ cài thì chạy `connect all --off`. |
| `build.ps1` | Windows: làm cả 5 bước bên dưới. |
| `build.sh` | macOS: 5 bước tương tự, ra `CodeMap.app` + `.dmg`. |
| `mac_update.py` | macOS: thay app đang cài bằng bản trong `.dmg` (xem mục Tự cập nhật). |
| `mac-first-open.txt` | Hướng dẫn mở lần đầu, nằm trong `.dmg`. |
| `make_icon.py` | Vẽ lại `codemap.ico` và `codemap.icns` (cần Pillow). |
| `updater.py` | Kiểm tra và cài bản mới từ GitHub Releases (xem mục Tự cập nhật). |
| `tests/` | Test của `updater.py` với mạng giả: `python -m unittest discover -s app/tests -v` (Actions chạy trước khi build). `smoke_mac.py`: chạy thử `CodeMap.app` vừa đóng gói. |

Phần dùng chung với skill nằm ở `iw-code-map/scripts/runtime.py`: chỗ của asset/indexer, cách chạy bước con (`python x.py` hay `codemap-cli.exe --run x`), và tắt cửa sổ console của tiến trình con khi chạy trong app.

## Build trên Windows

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

## Build trên Mac (vd Mac mini)

Máy build cần: macOS 14+, Python 3.11+, .NET SDK 10, mạng lần đầu.

```bash
brew install python@3.13 && brew install --cask dotnet-sdk     # chưa có thì cài
bash app/build.sh --version 1.0.0 --test
```

Ra `app/dist/CodeMap.app` và `app/dist/CodeMap-<version>-mac-<arm64|x64>.dmg`, đúng loại chip của máy đang build (mỗi chip một bản, vì phần đọc C# và Python đi kèm là mã máy). App tự build trên máy mình thì macOS không chặn, mở được luôn. `--skip-dmg`: chỉ cần `.app`. `--test`: chạy `tests/smoke_mac.py` (app mở lên vài giây rồi tự đóng; dữ liệu nằm trong thư mục tạm).

Khác Windows ở đâu:

- Ba chương trình `CodeMap`, `codemap-cli`, `CodeMapIndexer` nằm trong `CodeMap.app/Contents/MacOS`. Indexer được chép vào **sau** PyInstaller rồi ký lại cả app: PyInstaller sửa file chương trình khi đóng gói, làm hỏng file đơn của .NET.
- Chữ ký là loại "ad-hoc" (`codesign --sign -`): đủ để chip Apple chịu chạy, không đủ để Gatekeeper tin, nên người dùng phải bấm **Open Anyway** lần đầu. Muốn hết cảnh báo phải có tài khoản Apple Developer (99 USD/năm): ký Developer ID + hardened runtime (cần quyền `com.apple.security.cs.allow-jit` cho .NET) rồi notarize.
- App mở từ Finder chỉ có PATH tối thiểu và không có biến trong `~/.zshrc`: `runtime.mac_environment()` thêm các chỗ hay gặp (Homebrew, `~/.local/bin`…) và hỏi shell của người dùng ở nền, để thấy `claude`, `codex`, `git`.
- macOS cho đổi tên thư mục đang mở, nên `server.lock` / `build.lock` được khóa bằng `flock` để lệnh `home` không chuyển bản đồ đang dùng.
- `bundle_identifier` trong `codemap.spec` phải giữ nguyên: cài đặt của trang và quyền đọc thư mục gắn với nó.

## Kiểm tra trước khi phát hành

- Bản đồ app dựng phải **giống hệt** bản skill dựng (trừ `generated` và các số giây): dựng cùng project bằng `codemap-cli.exe build` và `python codemap.py build` với hai `IW_CODEMAP_HOME` khác nhau, so `map.json`.
- Mở app: chọn project → Dựng → Toàn cảnh hiện; nút cam Dựng lại chạy; Hỏi AI gọi được công cụ `map_*`.
- Không cửa sổ console đen nào bật lên khi dựng / hỏi AI.
- Thử điều khiển trang trong app: đặt `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9223` trước khi mở app, rồi dùng DevTools protocol ở `http://127.0.0.1:9223/json`.

## Phát hành (GitHub Actions)

`.github/workflows/release.yml`, chạy khi đẩy tag `vX.Y.Z` hoặc `X.Y.Z` (cách đẩy: README trang đầu repo):

Job `mac` chạy song song với `build`: `macos-15` (chip Apple) và `macos-15-intel`, mỗi máy chạy test, `build.sh … --test` rồi đưa `.dmg` lên Artifacts, kèm ảnh chụp cửa sổ app (`screenshot-mac-*`). `release` chỉ chạy khi cả ba bản đều đạt.

1. Job `build` (windows-latest, chỉ quyền đọc): lấy phiên bản từ tag (không đúng dạng `1.2.3` thì dừng), chạy test, `build.ps1 -Version <tag> -UpdateRepo <repo>`, đưa bộ cài lên Artifacts. Bấm tay (Run workflow) thì chỉ làm job này, phiên bản 0.0.0.
2. Job `release` (ubuntu, quyền ghi riêng): tạo file `.sha256`, tạo Release **nháp** (ghi chú = nội dung tag; tag không ghi chú thì `--generate-notes`), đưa file lên, rồi công bố và đánh dấu Latest. Release đã có sẵn (tạo tay) thì chỉ thay file.

Phiên bản lấy từ tag nên không có chuyện quên nâng số trong code. **Tên file phải giữ `CodeMap-Setup-X.Y.Z.exe`, `CodeMap-X.Y.Z-mac-arm64.dmg`, `CodeMap-X.Y.Z-mac-x64.dmg`**: bản đã cài tìm bản mới theo đúng tên đó (`ASSETS` trong `updater.py`).

## Tự cập nhật

`updater.py`, cắm vào server qua `server.Handler.app_api` (`app.py`); skill không đụng GitHub.

- Hỏi `api.github.com/repos/<repo>/releases/latest` (không đăng nhập: GitHub cho 60 lần/giờ mỗi IP): khi mở trang rồi tối đa 1 lần/giờ; trang hỏi lại mỗi 6 giờ; nút **Kiểm tra cập nhật** (hộp ? → Phiên bản) hỏi ngay (bấm lại trong 10 giây dùng kết quả cũ). Tắt "Tự kiểm tra bản mới" thì trang chỉ hỏi khi bấm nút.
- Chỉ nhận: Release không phải nháp/pre-release, tag `X.Y.Z`, file tên đúng `CodeMap-Setup-<tag>.exe`, link bắt đầu bằng `https://github.com/<repo>/releases/download/`, cỡ 1 byte – 1 GB. Không có file như vậy thì hộp cập nhật chỉ có nút **Tải từ GitHub**.
- Cài: kiểm việc dở (đang dựng bản đồ, AI đang trả lời) → hỏi người dùng trước; tải vào `%TEMP%\CodeMap-update\*.part` (link sau chuyển hướng phải là `github.com` / `*.githubusercontent.com`), dừng nếu lớn hơn cỡ GitHub báo, kiểm SHA-256 (`digest` của GitHub, không có thì file `.sha256` của Release; không có cả hai thì không cài), rồi chạy bộ cài `/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS` và đóng app; bộ cài mở lại app (`installer.iss`, `Check: WizardSilent`).
- macOS (`mac_update.py`): tải và kiểm SHA-256 như trên, rồi mở `.dmg` ẩn, chép app mới ra cạnh app cũ, kiểm số phiên bản + `codesign --verify`, chạy một script chờ app thoát, đổi hai thư mục rồi mở lại. Đổi không được (macOS chặn) thì trả app cũ về chỗ và mở `.dmg` cho người dùng tự kéo. App chạy từ `.dmg` hoặc từ bản sao chỉ đọc macOS tạo cho app mở trong Downloads thì từ chối ngay, bảo kéo vào Applications.
- "Bỏ qua bản này": thẻ không nhắc bản đó nữa (`cm.upd.skip`), bấm Kiểm tra cập nhật vẫn hiện. `cm.upd.auto` = `off` khi tắt tự kiểm tra.
- Đổi cách chạy bộ cài (tham số ở `_run`) chỉ có hiệu lực **từ lần cập nhật sau**: bản đang chạy (cũ) mới là bản gọi bộ cài.

**Thử trọn vòng** cần hai bản liên tiếp: cài bản N bằng Setup, đẩy tag N+1, mở app bản N → thẻ "Có bản mới" → Cài đặt → app tự mở lại ở N+1, bản đồ còn. Thử giao diện mà không đăng bản: cài bộ cài build thử (bản 0.0.0, ở Artifacts) — nó luôn thấy bản mới nhất.

### Gặp sự cố

| Thấy gì | Vì sao | Làm gì |
| --- | --- | --- |
| Đẩy tag mà Actions không chạy | Tag không đúng dạng `1.2.3` / `v1.2.3` | Xóa tag (`git tag -d X`, `git push origin :refs/tags/X`), đặt lại đúng dạng |
| Job `release` lỗi 403 / "Resource not accessible by integration" | Quyền của token bị giới hạn | Settings → Actions → General → Workflow permissions → Read and write, chạy lại job |
| App báo "GitHub tạm giới hạn số lần kiểm tra" | Quá 60 lần/giờ cho một IP (nhiều máy chung IP công ty) | Chờ; giữ chu kỳ hỏi thưa |
| App không thấy bản mới | Release còn nháp / pre-release, tên bộ cài sai, hoặc nhãn Latest ở bản khác | Xem trang Releases |
| Cập nhật báo "mã SHA-256 không khớp" | File tải hỏng hoặc bị thay giữa đường | Thử lại; vẫn lỗi thì tải Setup từ trang Releases |
| Cài xong app không tự mở lại | Bộ cài bị chặn (antivirus) hoặc lỗi giữa chừng | Mở app bằng tay; cài lại bằng Setup từ trang Releases |

## Lưu ý

- `js_api` của pywebview đưa **mọi thuộc tính công khai** của object cho trang và đi sâu vào từng object: thuộc tính phải bắt đầu bằng `_` (để `window` công khai từng làm app ăn hơn 1,4 GB RAM).
- pywebview mặc định `private_mode=True` (mất localStorage mỗi lần mở) và `text_select=False` (không bôi chọn code được): app đặt ngược lại. Cài đặt trang lưu theo địa chỉ, nên app luôn thử cổng 8780 trước.
- App chưa ký số: Windows SmartScreen cảnh báo lần đầu. Có chứng chỉ ký code thì ký `CodeMap.exe`, `codemap-cli.exe`, `CodeMapIndexer.exe` và bộ cài (`signtool`).
- Gỡ app không xóa bản đồ (`%USERPROFILE%\.iw-code-map` hoặc thư mục đã chọn) và `%USERPROFILE%\.iw-code-map-app.json` (danh sách project gần đây).
- License đi kèm: Python (PSF), pywebview / bottle / proxy_tools (BSD), pythonnet (MIT), .NET runtime + Roslyn (MIT), thư viện web trong `assets/web/vendor` (MIT). Không chép code GitNexus.
