---
name: giai-thich-code
description: Giải thích một class/hàm/luồng trong project Unity theo luồng chạy thật (ai gọi, lúc nào, làm gì, trạng thái nào đổi), có mức nhanh và mức sâu, kèm chỗ dễ sai khi sửa. Dùng khi người dùng hỏi "nó làm gì", "chạy thế nào", "luồng ra sao".
---

# Giải thích code

Mục tiêu: người đọc hiểu đủ để **sửa hoặc review an toàn** — không phải dịch từng dòng.

## Chọn mức

- **Nhanh** (mặc định): 4–8 dòng.
- **Sâu**: khi người dùng nói "chi tiết", "sâu", "từng bước", hoặc hỏi tiếp sau bản nhanh.

## Cách làm

1. `map_node` cho nút đang hỏi: ai dùng nó, nó dùng gì, prefab/scene nào gắn script, event Inspector, Animation Event.
2. **Read code trước khi giải thích.** Không suy chức năng từ tên hàm.
3. Tìm **điểm vào**: ai gọi đầu tiên (hàm engine `Awake/Start/OnEnable`, nút bấm trong Inspector, event, hàm public được class khác gọi). Đi theo luồng từ điểm vào, không theo thứ tự trong file.
4. Ghi trạng thái: field/cờ/bộ đếm nào đổi, sống tới đâu (static / theo object / lưu PlayerPrefs/file).

## Mẫu — mức nhanh

```markdown
**<Tên>** <làm gì, một câu>.
- Chạy khi: <điểm vào> (`file:dòng`)
- Làm: <2–3 ý chính> (`file:dòng`)
- Dùng bởi: <các nơi chính, kể cả prefab/Inspector>
- Dễ sai khi sửa: <một ý, nếu có>
```

## Mẫu — mức sâu

1. **Vai trò** (1–2 câu) và nó nằm ở đâu trong feature.
2. **Luồng chạy** đánh số, mỗi bước một dòng có `file:dòng`: điểm vào → các nhánh chính → kết quả (UI, save, tracking, event phát ra).
3. **Trạng thái**: bảng field quan trọng — ai ghi, ai đọc, vòng đời.
4. **Kết nối Unity**: prefab/scene gắn, event Inspector, Animation Event, coroutine/async đang chạy.
5. **Chỗ dễ sai khi sửa**: thứ tự gọi, gọi hai lần, object bị tắt giữa chừng, giá trị trong prefab ghi đè mặc định trong code, nhánh `#if UNITY_IOS/ANDROID`.
6. Luồng ≥ 4 bước nhảy qua nhiều class → thêm sơ đồ theo kỹ năng `codemap-chat:so-do`.

Không chắc một bước (callback về lúc nào, ai gán delegate) → nói rõ "chưa thấy chỗ gán" thay vì đoán.
