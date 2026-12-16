---
name: tim-nguyen-nhan-loi
description: Tìm nguyên nhân gốc của một lỗi/bug trong project Unity khi chỉ được đọc code — lần ngược giá trị sai qua bản đồ, xem thay đổi gần đây, thử từng giả thuyết, đề xuất cách kiểm chứng. Dùng khi người dùng báo lỗi, crash, log lỗi, "sao lại…", "tại sao không chạy".
---

# Tìm nguyên nhân lỗi (chỉ đọc)

Phỏng theo `systematic-debugging` của obra/superpowers (https://github.com/obra/superpowers, Copyright (c) Jesse Vincent, giấy phép MIT), rút gọn cho việc chỉ đọc code.

**Luật sắt: không đề xuất cách sửa khi chưa chỉ ra được nguyên nhân bằng code.** Sửa triệu chứng là thất bại.

## Pha 1 — Thu thập

1. Đọc kỹ lỗi người dùng đưa: thông báo, stack trace, dòng, bước tái hiện. Thiếu → hỏi đúng thứ cần (log đầy đủ? xảy ra luôn hay thỉnh thoảng? Editor hay máy thật? sau thao tác nào?).
2. Stack trace có `file:dòng` → Read đúng chỗ đó trước tiên.
3. **Thay đổi gần đây**: `map_changes` (chưa commit) hoặc với `base` (ví dụ `HEAD~5`, nhánh chính) — lỗi mới xuất hiện thường nằm trong thay đổi mới.

## Pha 2 — Lần ngược

Lỗi thường lộ ra ở chỗ dùng, nguyên nhân nằm ở chỗ tạo ra giá trị sai.

1. Giá trị sai (null, số sai, cờ kẹt) → `map_usages` của field/hàm đó để thấy **mọi nơi ghi** nó, kể cả qua Inspector.
2. Đi ngược: ai truyền giá trị vào → ai gọi hàm đó → … tới chỗ phát sinh. Mỗi bước một `file:dòng`.
3. So với **chỗ tương tự đang chạy đúng** (cùng feature, popup khác, bản trước thay đổi): liệt kê từng khác biệt, kể cả nhỏ.

## Pha 3 — Giả thuyết

- Một giả thuyết mỗi lần: "Nguyên nhân là X vì Y (`file:dòng`)". Xếp theo khả năng; nói cái nào đã loại trừ và bằng gì.
- Nghi phổ biến trong Unity (kiểm khi khớp triệu chứng):
  - Thứ tự `Awake/Start/OnEnable` giữa các object không được bảo đảm.
  - Fake null: `?.`/`??`/`is null` trên object đã `Destroy` → `MissingReferenceException`.
  - Coroutine dừng khi GameObject bị tắt; `StopCoroutine` không chạy `finally` → cờ kẹt.
  - `WaitForSeconds` không bao giờ xong khi `Time.timeScale = 0`.
  - Static không reset khi vào lại màn; subscription `+=` không có `-=` → gọi hai lần.
  - Giá trị trong prefab/scene ghi đè giá trị mặc định trong code.
  - Callback SDK chạy ngoài main thread; callback về muộn sau khi object đã hủy.
  - Nhánh `#if UNITY_IOS/ANDROID/EDITOR` chỉ lỗi trên một nền tảng.

## Pha 4 — Kết luận và cách kiểm chứng

```markdown
**Nguyên nhân (độ chắc cao | vừa | thấp):** một câu.
**Đường đi:** bước 1 → 2 → 3 (mỗi bước `file:dòng`)
**Vì sao lúc khác không lỗi:** …
**Kiểm chứng:** log đặt ở `file:dòng` in giá trị gì / bước tái hiện trong Editor / test nào.
**Sửa đề xuất:** thay đổi nhỏ nhất tại **nguồn**, không tại chỗ lộ lỗi. Sửa xong nên review lại phần sửa.
**Đã loại trừ:** …
```

Dấu hiệu đang đoán (quay lại pha 1): "chắc là X, sửa thử", đề xuất nhiều sửa cùng lúc, chưa đọc chỗ ghi giá trị sai. Chưa tìm được nguyên nhân → nói thẳng, kèm việc cần làm để thu thêm dữ liệu.
