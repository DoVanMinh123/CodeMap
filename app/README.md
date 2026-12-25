# CodeMap — app

**Bản đồ code Unity trong một cửa sổ:** chọn project, bấm Dựng, rồi xem ai gọi gì, sửa chỗ này chạm tới đâu và hỏi AI về code. Không cần cài Python hay .NET.

App có đủ những gì trang web của skill `iw-code-map` đang có: Toàn cảnh, Quanh một nút, Ảnh hưởng tới đâu, Đường chạy tới đây, tab Code, Hỏi AI. App và skill dùng chung bản đồ, nên dựng ở đâu cũng được: dựng trong app thì Claude Code / Codex hỏi qua skill vẫn thấy, và ngược lại.

---

## Cài

1. Tải file **`CodeMap-Setup-<phiên bản>.exe`** và chạy nó.
2. Windows có thể hiện **"Windows protected your PC"** (app chưa có chữ ký số). Bấm **More info → Run anyway**.
3. Bấm Next tới hết. App cài cho riêng tài khoản của bạn, không cần quyền admin (vào `%LOCALAPPDATA%\Programs\CodeMap`).
4. Mở **CodeMap** từ menu Start (hoặc biểu tượng ngoài Desktop nếu lúc cài bạn chọn tạo).

### Máy cần có

| | Cần không | Ghi chú |
| --- | --- | --- |
| Windows 10/11 64-bit | **Cần** | Có sẵn Microsoft Edge WebView2. Nếu app báo thiếu thì [tải WebView2 ở đây](https://go.microsoft.com/fwlink/p/?LinkId=2124703). |
| Project Unity đã mở bằng Unity ít nhất một lần | **Cần** | Để có các file `.csproj`. Thiếu thì trong Unity: *Preferences › External Tools › Regenerate project files*. |
| git | Nên có | Để xem thay đổi chưa commit và dựng nhanh hơn. `winget install Git.Git` |
| Claude Code hoặc Codex đã đăng nhập | Chỉ cho **Hỏi AI** | Không có thì phần bản đồ vẫn dùng bình thường. |

Python, .NET, thư viện vẽ đồ thị… đã nằm sẵn trong app.

---

## Dùng

**Lần đầu:** bấm **Chọn thư mục…**, chọn thư mục project Unity (có `Assets` và `ProjectSettings`) hoặc thư mục repo chứa nó, rồi bấm **Dựng bản đồ**. Lần đầu mất khoảng **1–2 phút** (project cỡ 4 nghìn class), bản đồ chiếm khoảng **130 MB**. App không ghi gì vào project.

**Những lần sau:** app tự mở lại project bạn xem lần trước.

**Đổi project:** bấm tên project ở góc trên bên trái. Màn đầu liệt kê các project đã mở và mọi bản đồ đã dựng (cả bản đồ dựng bằng skill). Bấm một dòng để mở; nút 🗑 xóa bản đồ của project đó cho nhẹ máy (project không bị đụng tới).

**Sau khi sửa code:** khi bản đồ cũ hơn code, góc trên hiện nút cam **"N file sửa sau · Dựng lại"**. Bấm vào là app dựng lại phần đổi (thường 10–25 giây) rồi tự tải lại.

**Hỏi AI:** tab **Hỏi AI** ở khung phải. AI dùng Claude Code hoặc Codex đã cài trên máy, bằng tài khoản của bạn (app không lấy API key). Chọn AI và model ở ô dưới khung soạn.

**Lưu bản đồ chỗ khác:** ở màn đầu, bấm **Đổi chỗ…** cạnh dòng "Bản đồ lưu ở". App chuyển các bản đồ đã dựng sang thư mục mới và nhớ cho các lần sau.

Cách xem từng chế độ (Toàn cảnh, Quanh một nút, Ảnh hưởng, Đường chạy) giống hệt trang web của skill: xem nút **?** trong app.

**Giao diện:** mặc định là Khối pixel. Thanh trên cùng là bầu trời (ngày: hoàng hôn, đêm: trăng sao); nút ☾ / ☀ đổi ngày / đêm. Vùng trống quanh sơ đồ có lá rơi, bướm hoặc đom đóm, không đè lên sơ đồ. Khung trái có 3 bước bắt đầu, chú thích màu (rê chuột vào một màu thì các chấm loại đó sáng lên), và ở Toàn cảnh: Cách xem, Túi đồ (bấm từng ô để ẩn / hiện một loại), Thư mục (bấm để ẩn / hiện, "Chỉ hiện" một thư mục). Muốn tắt hiệu ứng hoặc dùng lại giao diện cũ: nút **?** → **Giao diện**.

**Trợ lý Mực:** lọ mực pixel ngủ ở một góc trống. Bấm vào để hỏi chỗ nào trong app làm gì (có dấu hay không dấu, viết tắt, vài từ tiếng Anh đều được): Mực dẫn tới, bấm thử và giải thích; câu hỏi về code thì Mực chuyển sang tab Hỏi AI. Tắt ở nút **?** → **Giao diện** → **Trợ lý Mực**.

---

## Cập nhật

Khi có bản mới, góc dưới bên phải hiện thẻ **"Có bản mới"**. Bấm **Xem** để đọc những gì thay đổi, rồi bấm **Cài đặt**: app tải bản mới, kiểm tra file, tự đóng, cài đè rồi mở lại. Bản đồ và cài đặt giữ nguyên. Nếu lúc đó app đang dựng bản đồ hoặc AI đang trả lời, app hỏi trước khi cài.

- **Bỏ qua bản này:** app không nhắc bản đó nữa, tới bản sau mới nhắc.
- **Kiểm tra ngay / tắt tự kiểm tra:** nút **?** → mục **Phiên bản** (ở đây cũng ghi bạn đang dùng bản nào).

---

## Gỡ

**Settings › Apps › Installed apps › CodeMap › Uninstall.**

Gỡ app không xóa bản đồ. Muốn xóa luôn: trước khi gỡ, ở màn đầu bấm 🗑 từng bản đồ; hoặc sau khi gỡ, xóa thư mục `%USERPROFILE%\.iw-code-map` (hoặc thư mục bạn đã chọn ở "Đổi chỗ…") và file `%USERPROFILE%\.iw-code-map-app.json`.

---

## Gặp lỗi

**Dựng bản đồ bị lỗi:** màn dựng hiện lý do và nút **Xem chi tiết**. Hay gặp nhất là project chưa có `.csproj` (mở project trong Unity một lần) hoặc đường dẫn chọn không phải project Unity.

**Hỏi AI báo không tìm thấy Claude Code / Codex:** cài một trong hai rồi đăng nhập, sau đó mở lại app.

**Dùng dòng lệnh:** trong thư mục cài app có `codemap-cli.exe`, chạy được mọi lệnh của skill mà không cần Python, ví dụ:

```powershell
& "$env:LOCALAPPDATA\Programs\CodeMap\codemap-cli.exe" doctor --project C:\đường\dẫn\repo-unity
```
