# CodeMap — bản đồ code Unity

**Ai gọi gì, sửa chỗ này chạm tới đâu.** CodeMap đọc code C# bằng compiler và đọc cả prefab, scene, asset của project Unity, rồi vẽ thành bản đồ: hàm nào gọi hàm nào, nút nào trong Inspector gọi hàm nào, prefab nào gắn script nào. Từ đó xem được một thay đổi ảnh hưởng tới đâu, đường nào chạy tới một hàm, và hỏi AI về code.

Có hai cách dùng, chung một bản đồ:

| | Dành cho | Lấy ở đâu |
| --- | --- | --- |
| **App CodeMap** (Windows, macOS) | Ai muốn mở cửa sổ, chọn project, bấm Dựng là xem | **[Tải bộ cài ở trang Releases](https://github.com/DoVanMinh123/CodeMap/releases/latest)** → hướng dẫn: [app/README.md](app/README.md) |
| **Skill `iw-code-map`** | Ai dùng Claude Code / Codex: hỏi AI, AI tự tra bản đồ | Thư mục [`iw-code-map`](iw-code-map) → hướng dẫn: [iw-code-map/references/README.md](iw-code-map/references/README.md) |

**Dùng cùng Claude Code / Codex:** bấm **?** → **Kết nối AI** trong CodeMap, chọn Claude Code hoặc Codex. Từ đó AI tự tra bản đồ khi bạn hỏi về code, và mở đúng class, đúng dòng trong cửa sổ CodeMap khi bạn muốn xem (qua MCP, chỉ đọc project).

App tự báo khi có bản mới: bấm **Cài đặt** là lên bản mới, bản đồ giữ nguyên.

## Thư mục

```
iw-code-map/          skill (SKILL.md, scripts/, assets/web, assets/indexer, references/README.md)
app/                  app desktop: vỏ cửa sổ, đóng gói, bộ cài, tự cập nhật (BUILD.md)
.github/workflows/    đẩy tag vX.Y.Z → GitHub test, build bản Windows + macOS và đăng Release
```

## Phát hành bản mới

1. Sửa code, commit, đẩy lên `main` (chỉ đẩy code thì không build).
2. Đặt tag phiên bản và đẩy cả code lẫn tag:
   ```powershell
   git tag -a v1.1.0 -m "Những gì thay đổi (hiện trong hộp cập nhật của app)"
   git push origin main v1.1.0
   ```
   Tag dạng `v1.1.0` hoặc `1.1.0`. Tag không có ghi chú thì GitHub tự lấy danh sách commit làm ghi chú.
3. GitHub Actions chạy test, build `CodeMap-Setup-1.1.0.exe` (Windows), `CodeMap-1.1.0-mac-arm64.dmg` (Mac chip Apple) và `CodeMap-1.1.0-mac-x64.dmg` (Mac chip Intel), chạy thử app trên máy Mac của GitHub, tạo Release dạng nháp, đưa các file + `.sha256` lên rồi mới công bố. Một bản lỗi thì không đăng gì (app không bao giờ thấy Release thiếu file). App của mọi người thấy bản mới lần mở sau (hoặc trong vòng 6 giờ nếu đang mở); trong app cũng có nút **Kiểm tra cập nhật** (nút ? → Phiên bản).

| Bạn làm gì | Kết quả |
| --- | --- |
| Đẩy code lên `main` | Không build |
| Đẩy tag `vX.Y.Z` / `X.Y.Z` | Test, build, đăng Release; app nhận được bản mới |
| Actions → Release → Run workflow | Chỉ build thử: bộ cài Windows và 2 file `.dmg` (bản 0.0.0) ở mục Artifacts, không đăng Release |

Chi tiết build trên máy: [app/BUILD.md](app/BUILD.md).
