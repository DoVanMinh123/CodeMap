# CodeMap — app

**Bản đồ code Unity trong một cửa sổ:** chọn project, bấm Dựng, rồi xem ai gọi gì, sửa chỗ này chạm tới đâu và hỏi AI về code. Không cần cài Python hay .NET.

App có đủ những gì trang web của skill `iw-code-map` đang có: Toàn cảnh, Quanh một nút, Ảnh hưởng tới đâu, Đường chạy tới đây, tab Code, Hỏi AI. App và skill dùng chung bản đồ, nên dựng ở đâu cũng được: dựng trong app thì Claude Code / Codex hỏi qua skill vẫn thấy, và ngược lại.

---

## Cài trên Windows

1. Tải file **`CodeMap-Setup-<phiên bản>.exe`** và chạy nó.
2. Windows có thể hiện **"Windows protected your PC"** (app chưa có chữ ký số). Bấm **More info → Run anyway**.
3. Bấm Next tới hết. App cài cho riêng tài khoản của bạn, không cần quyền admin (vào `%LOCALAPPDATA%\Programs\CodeMap`).
4. Mở **CodeMap** từ menu Start (hoặc biểu tượng ngoài Desktop nếu lúc cài bạn chọn tạo).

## Cài trên Mac

1. Tải file `.dmg` đúng loại chip (menu Apple › *About This Mac* xem dòng **Chip** hoặc **Processor**):
   - Chip Apple (M1 trở lên): **`CodeMap-<phiên bản>-mac-arm64.dmg`**
   - Chip Intel: **`CodeMap-<phiên bản>-mac-x64.dmg`**
2. Mở file `.dmg`, kéo **CodeMap** vào **Applications**, rồi mở CodeMap từ Applications (đừng mở ngay trong cửa sổ `.dmg`: ở đó app không cập nhật và không kết nối AI được).
3. Lần đầu macOS chặn vì app chưa có chữ ký của Apple: bấm **Done**, vào **System Settings › Privacy & Security**, kéo xuống cuối, bấm **Open Anyway** cạnh dòng CodeMap. Chỉ phải làm một lần. Quen dùng Terminal thì thay bằng một lệnh:

   ```bash
   xattr -dr com.apple.quarantine /Applications/CodeMap.app
   ```
4. macOS có thể hỏi cho CodeMap đọc thư mục **Documents / Desktop / Downloads** nếu project nằm ở đó: bấm **Allow**.

## Máy cần có

| | Cần không | Ghi chú |
| --- | --- | --- |
| Windows 10/11 64-bit, hoặc macOS 14 trở lên | **Cần** | Windows có sẵn Microsoft Edge WebView2; nếu app báo thiếu thì [tải ở đây](https://go.microsoft.com/fwlink/p/?LinkId=2124703). Mac không cần cài thêm gì. |
| Project Unity đã mở bằng Unity ít nhất một lần | **Cần** | Để có các file `.csproj`. Thiếu thì trong Unity: *Preferences › External Tools › Regenerate project files*. |
| git | Nên có | Để xem thay đổi chưa commit và dựng nhanh hơn. Windows: `winget install Git.Git`. Mac: `xcode-select --install` |
| Claude Code hoặc Codex đã đăng nhập | Chỉ cho **Hỏi AI** | Không có thì phần bản đồ vẫn dùng bình thường. |

Python, .NET, thư viện vẽ đồ thị… đã nằm sẵn trong app.

---

## Dùng

**Lần đầu:** bấm **Chọn thư mục…**, chọn thư mục project Unity (có `Assets` và `ProjectSettings`) hoặc thư mục repo chứa nó, rồi bấm **Dựng bản đồ**. Lần đầu mất khoảng **1–2 phút** (project cỡ 4 nghìn class), bản đồ chiếm khoảng **130 MB**. App không ghi gì vào project.

**Những lần sau:** app tự mở lại project bạn xem lần trước.

**Đổi project:** bấm tên project ở góc trên bên trái. Màn đầu liệt kê các project đã mở và mọi bản đồ đã dựng (cả bản đồ dựng bằng skill). Bấm một dòng để mở; nút 🗑 xóa bản đồ của project đó cho nhẹ máy (project không bị đụng tới).

**Sau khi sửa code:** khi bản đồ cũ hơn code, góc trên hiện nút cam **"N file sửa sau · Dựng lại"**. Bấm vào là app dựng lại phần đổi (thường 10–25 giây) rồi tự tải lại.

**Hỏi AI:** tab **Hỏi AI** ở khung phải. AI dùng Claude Code hoặc Codex đã cài trên máy, bằng tài khoản của bạn (app không lấy API key). Chọn AI và model ở ô dưới khung soạn.

**Kết nối AI (Claude Code, Codex):** bấm nút **?**, kéo xuống mục **Kết nối AI**, bấm **Kết nối** cạnh Claude Code hoặc Codex, rồi làm theo dòng chữ hiện ra: mở một phiên mới trong thư mục project, hoặc thoát hẳn app Claude rồi mở lại. Từ đó:

- Hỏi về code như thường ("ai gọi hàm này", "sửa class này ảnh hưởng tới đâu", "review thay đổi chưa commit"): AI tự tra bản đồ, không cần mở app.
- Nói "mở trong CodeMap cho tôi xem": app bay tới đúng class, đúng dòng, kèm thông báo tên AI vừa mở. App đang thu nhỏ thì hiện lại, không cướp bàn phím bạn đang gõ.
- Nói "cái tôi đang chọn": AI biết bạn đang chọn nút nào trong app.

AI không sửa được project qua CodeMap; thứ duy nhất nó ghi là bản đồ (khi dựng lại). Không muốn AI đụng tới cửa sổ thì bỏ tick **Cho AI điều khiển cửa sổ này**; bấm **Gỡ** để bỏ hẳn kết nối.

**Lưu bản đồ chỗ khác:** ở màn đầu, bấm **Đổi chỗ…** cạnh dòng "Bản đồ lưu ở". App chuyển các bản đồ đã dựng sang thư mục mới và nhớ cho các lần sau.

Cách xem từng chế độ (Toàn cảnh, Quanh một nút, Ảnh hưởng, Đường chạy) giống hệt trang web của skill: xem nút **?** trong app.

**Giao diện:** mặc định là Khối pixel. Thanh trên cùng là bầu trời (ngày: hoàng hôn, đêm: trăng sao); nút ☾ / ☀ đổi ngày / đêm. Vùng trống quanh sơ đồ có lá rơi, bướm hoặc đom đóm, không đè lên sơ đồ. Khung trái có 3 bước bắt đầu, chú thích màu (rê chuột vào một màu thì các chấm loại đó sáng lên), và ở Toàn cảnh: Cách xem, Túi đồ (bấm từng ô để ẩn / hiện một loại), Thư mục (bấm để ẩn / hiện, "Chỉ hiện" một thư mục). Muốn tắt hiệu ứng hoặc dùng lại giao diện cũ: nút **?** → **Giao diện**.

**Trợ lý Mực:** lọ mực pixel ngủ ở một góc trống. Bấm vào để hỏi chỗ nào trong app làm gì (có dấu hay không dấu, viết tắt, vài từ tiếng Anh đều được): Mực dẫn tới, bấm thử và giải thích; câu hỏi về code thì Mực chuyển sang tab Hỏi AI. Tắt ở nút **?** → **Giao diện** → **Trợ lý Mực**.

---

## Cập nhật

Khi có bản mới, góc dưới bên phải hiện thẻ **"Có bản mới"**. Bấm **Xem** để đọc những gì thay đổi, rồi bấm **Cài đặt**: app tải bản mới, kiểm tra file, tự đóng, cài đè rồi mở lại. Bản đồ và cài đặt giữ nguyên. Nếu lúc đó app đang dựng bản đồ hoặc AI đang trả lời, app hỏi trước khi cài.

Trên Mac, app phải nằm trong **Applications** mới tự cập nhật được. Nếu macOS không cho thay app, CodeMap giữ nguyên bản cũ và mở file `.dmg` mới để bạn tự kéo vào Applications.

- **Bỏ qua bản này:** app không nhắc bản đó nữa, tới bản sau mới nhắc.
- **Kiểm tra ngay / tắt tự kiểm tra:** nút **?** → mục **Phiên bản** (ở đây cũng ghi bạn đang dùng bản nào).

---

## Gỡ

- **Windows:** Settings › Apps › Installed apps › CodeMap › Uninstall.
- **Mac:** nếu đã kết nối AI thì bấm **?** → **Kết nối AI** → **Gỡ** trước, rồi kéo CodeMap từ Applications vào Thùng rác.

Gỡ app không xóa bản đồ. Muốn xóa luôn: trước khi gỡ, ở màn đầu bấm 🗑 từng bản đồ; hoặc sau khi gỡ, xóa thư mục `.iw-code-map` (hoặc thư mục bạn đã chọn ở "Đổi chỗ…") và file `.iw-code-map-app.json` trong thư mục người dùng (Windows: `%USERPROFILE%`, Mac: `~`).

---

## Gặp lỗi

**Kết nối AI xong mà AI không thấy CodeMap:** phiên đang mở không tự nhận, phải mở phiên Claude Code / Codex mới. Dùng app Claude (không phải Terminal) thì thoát hẳn app, cả biểu tượng cạnh đồng hồ, rồi mở lại. Mục Kết nối AI ghi "Chưa nối với app Claude" thì bấm **Nối nốt**. Trong Claude Code gõ `/mcp` để xem `codemap` có trong danh sách không. Cập nhật app cũng tắt kết nối của phiên đang mở, mở phiên mới là có lại.

**Dựng bản đồ bị lỗi:** màn dựng hiện lý do và nút **Xem chi tiết**. Hay gặp nhất là project chưa có `.csproj` (mở project trong Unity một lần) hoặc đường dẫn chọn không phải project Unity.

**Hỏi AI báo không tìm thấy Claude Code / Codex:** cài một trong hai rồi đăng nhập, sau đó mở lại app.

**Dùng dòng lệnh:** trong thư mục cài app có `codemap-cli.exe`, chạy được mọi lệnh của skill mà không cần Python, ví dụ:

```powershell
& "$env:LOCALAPPDATA\Programs\CodeMap\codemap-cli.exe" doctor --project C:\đường\dẫn\repo-unity
```

Trên Mac:

```bash
/Applications/CodeMap.app/Contents/MacOS/codemap-cli doctor --project ~/đường/dẫn/repo-unity
```
