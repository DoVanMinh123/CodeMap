# CodeMap — bản đồ code Unity

**Ai gọi gì, sửa chỗ này chạm tới đâu.** CodeMap đọc code C# bằng compiler và đọc cả prefab, scene, asset của project Unity, rồi vẽ thành bản đồ: hàm nào gọi hàm nào, nút nào trong Inspector gọi hàm nào, prefab nào gắn script nào. Từ đó xem được một thay đổi ảnh hưởng tới đâu, đường nào chạy tới một hàm, và hỏi AI về code.

Có hai cách dùng, chung một bản đồ:

| | Dành cho | Lấy ở đâu |
| --- | --- | --- |
| **App CodeMap** (Windows) | Ai muốn mở cửa sổ, chọn project, bấm Dựng là xem | **[Tải bộ cài ở trang Releases](https://github.com/DoVanMinh123/CodeMap/releases/latest)** → hướng dẫn: [app/README.md](app/README.md) |
| **Skill `iw-code-map`** | Ai dùng Claude Code / Codex: hỏi AI, AI tự tra bản đồ | Thư mục [`iw-code-map`](iw-code-map) → hướng dẫn: [iw-code-map/references/README.md](iw-code-map/references/README.md) |

App tự báo khi có bản mới: bấm **Cài đặt** là lên bản mới, bản đồ giữ nguyên.

## Thư mục

```
iw-code-map/          skill (SKILL.md, scripts/, assets/web, assets/indexer, references/README.md)
app/                  app desktop: vỏ cửa sổ, đóng gói, bộ cài, tự cập nhật (BUILD.md)
.github/workflows/    đẩy tag v*.*.* → GitHub build bộ cài và đăng Release
```

## Phát hành bản mới

1. Sửa code, commit, đẩy lên `main`.
2. Đặt tag phiên bản và đẩy tag:
   ```powershell
   git tag -a v1.1.0 -m "Những gì thay đổi (hiện trong hộp cập nhật của app)"
   git push origin v1.1.0
   ```
3. GitHub Actions build `CodeMap-Setup-1.1.0.exe` và đăng Release. App của mọi người thấy bản mới lần mở sau (hoặc trong vòng 3 giờ nếu đang mở).

Chi tiết build trên máy: [app/BUILD.md](app/BUILD.md).
