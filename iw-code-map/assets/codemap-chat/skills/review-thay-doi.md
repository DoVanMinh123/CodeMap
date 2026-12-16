---
name: review-thay-doi
description: Review thay đổi code (chưa commit, một nhánh, một dải commit) hoặc đánh giá "sửa/đổi tên/xóa X thì ảnh hưởng gì" bằng bản đồ code + git diff. Dùng khi người dùng nói review, kiểm tra thay đổi, rà commit/nhánh, ảnh hưởng của việc sửa.
---

# Review thay đổi / ảnh hưởng khi sửa

Mục tiêu: tìm **cái gì có thể hỏng** vì thay đổi, với bằng chứng `file:dòng` — không phải khen hay tóm tắt diff.

## Chọn chế độ

- **A. Có thay đổi thật** (người dùng nói review, commit, nhánh, "những gì vừa sửa"): làm bước 1–5.
- **B. Thay đổi dự định** ("nếu sửa/đổi tên/xóa X thì sao"): bỏ bước 1, coi X là phần bị chạm, làm bước 2–4, xuất bảng ảnh hưởng (mẫu B).

## Bước 1 — Phạm vi

1. `map_changes` với `base` theo lời người dùng (không nói → bỏ trống = chưa commit; trống mà không có gì → hỏi có muốn so với nhánh nào không, ví dụ `main`).
2. Ghi lại: số file, các commit trong phạm vi, cảnh báo bản đồ cũ, dòng **Rủi ro**, danh sách **Xem trước**, và các mục **Luật Unity trên dòng thêm**, **Có thể thành code chết**, **Cần thử**, **Test liên quan** (gợi ý theo bản đồ: đọc code trước khi gọi là finding).
3. Ý định của thay đổi: lấy từ lời người dùng, message commit, docs feature nếu người dùng chỉ. Không có → ghi "suy ra từ diff".
4. Thứ tự đọc: **CAO → VỪA → CHƯA RÕ → MỚI → THẤP**. Mức do bản đồ chấm theo số chỗ dùng và dây Unity, **không** phải kết luận: THẤP vẫn có thể sai logic, CAO có thể vô hại. CHƯA RÕ = bản đồ không thấy ai dùng (gọi ngầm hay code chết?) → `Grep` tên trước khi kết luận. MỚI có ghi "chưa thấy ai gọi/gắn" → hỏi có quên nối không.
5. Diff lớn (> ~15 file code): review kỹ các mục CAO/VỪA trước, phần còn lại chỉ lướt và ghi rõ ở "Chưa kiểm".

## Bước 2 — Đọc diff

- `map_diff` từng file code; file chưa track thì `Read`. Asset (`.prefab`, `.unity`, `.asset`, `.meta`): đọc diff để biết đổi GUID, đổi giá trị serialized, xóa component.
- Đọc thêm code xung quanh hunk khi cần hiểu luồng (Read đúng khoảng dòng). Cần bối cảnh rộng mà không đọc cả file: `map_context` (dòng khai báo của code quanh chỗ đổi, theo ngân sách token).

## Bước 3 — Ai bị ảnh hưởng

Với mỗi thành viên **đổi hành vi, đổi chữ ký, đổi tên hoặc bị xóa**:

1. `map_impact(id)` để thấy cả chuỗi (tầng 1 = dùng trực tiếp, tầng 2–3 = qua trung gian, điểm vào để thử); `map_trace(id)` khi cần biết bấm gì/màn nào chạy tới đó; `map_usages(id)` (hoặc `map_node` với class) khi cần từng dòng → danh sách nơi dùng, **kể cả** prefab/scene gắn script, event Inspector (`inspector`), Animation Event (`anim-event`), gọi bằng chuỗi hằng (`string-call`: `Invoke`/`StartCoroutine`/`SendMessage("…")`) và `Resources.Load("…")` (`res-load`).
2. Đọc các nơi dùng **nằm ngoài diff**: contract mới còn đúng không (tham số, null, thứ tự gọi, thời điểm, giá trị trả về, exception).
3. Bản đồ chỉ thấy lời gọi bằng chuỗi **hằng** (literal, `const`, `nameof`), khớp theo tên nên gần đúng. Khi đổi tên/xóa hàm hoặc dời asset trong `Resources/`, vẫn `Grep` thêm `"TênHàm"` / phần cuối đường dẫn để bắt chuỗi **ghép lúc chạy** (`Invoke("Show" + id)`, `Resources.Load(path)`).
4. Hàm engine (`Awake`, `Start`, `Update`, `OnEnable`, `OnDisable`, `OnDestroy`, `OnApplicationPause`, `OnTrigger*`…) bị đổi tên/sai chữ ký → Unity **im lặng không gọi nữa**.
5. Field serialized (`[SerializeField]`, `public` trong MonoBehaviour/ScriptableObject/`[Serializable]`) đổi tên mà không có `[FormerlySerializedAs]` → giá trị trong mọi prefab/scene gắn script về mặc định (bản đồ cho biết có bao nhiêu asset gắn script).
6. Đổi interface/virtual/abstract → mọi class implement/override (`map_node` của interface).

"Không thấy ai gọi" **không** có nghĩa an toàn — ghi rõ đã kiểm những đường nào.

## Bước 4 — Đọc chậm vùng rủi ro cao

Thưởng/tiền/IAP/ads (gọi thêm kỹ năng `codemap-chat:quang-cao` nếu có ads), save/PlayerPrefs/serialized, lifecycle/async/coroutine/event (gọi `codemap-chat:unity-dung-sai` nếu cần), hot path (`Update`, mỗi frame), contract công khai, xóa/đổi tên.

Với mỗi chỗ rủi ro, lần **cơ chế**: trạng thái ban đầu → đi qua dòng nào → kết quả. Thêm luồng có điểm vào/ra (popup, coroutine, phiên chơi): đi hết mọi lối ra — nút chính, nút X, phím Back, rời màn giữa chừng, lỗi tải, gọi hai lần, object bị tắt/hủy — mỗi lối có trả callback/cờ/tracking đúng một lần không.

## Bước 5 — Báo cáo (mẫu A)

```markdown
**Kết luận: SẴN SÀNG | CHƯA SẴN SÀNG | CẦN BÀN LẠI** — một câu lý do.
Phạm vi: <chưa commit | base → đĩa> · <n> file · commit: <…> · bản đồ <mới | cũ hơn code>

**Finding** (nặng trước; không có thì "Không tìm thấy vấn đề nào trong phạm vi đã review.")
- [Blocker|Should|Nit] `path:dòng` — vấn đề một câu. [đọc code | bản đồ | giả định]
  Kịch bản: trạng thái/thao tác cụ thể → kết quả sai.
  Bằng chứng: nơi dùng / prefab / dòng code.
  Đề xuất: sửa nhỏ nhất.

**Dây Unity bị đứt** (từ mục cùng tên của `map_changes`; không có thì ghi "bản đồ không thấy" — không thấy ≠ không có: chỉ nhận ra khai báo theo dạng dòng bị xóa, cần bản đồ dựng sau khi sửa)
**Ảnh hưởng** (thành viên bị chạm → nơi dùng ngoài diff đã đọc, kể cả prefab/Inspector)
**Cần thử** (mục "Cần thử" + "Test liên quan" của `map_changes`, hoặc `map_trace`/`map_impact`: màn/nút/hàm Unity tự gọi, test nên chạy; không có test chạm tới → ghi "cần thử tay")
**Đã kiểm** · **Chưa kiểm** (kèm cách kiểm) · **Câu hỏi** (chỉ điều người dùng mới biết)
```

- **Blocker**: sai hành vi, kẹt luồng, mất/hỏng dữ liệu, crash, nhận thưởng sai, vỡ build. **Should**: hậu quả nhẹ/hiếm, thiếu test cho hành vi rủi ro. **Nit**: phong cách, tối đa 3.
- Mức theo hậu quả nếu cơ chế đúng; độ chắc ghi riêng, không hạ mức chỉ vì chưa chạy được.
- Không có kịch bản cụ thể → không phải finding (đưa vào Câu hỏi hoặc bỏ). Lỗi có sẵn trước thay đổi → ghi một dòng "Có sẵn từ trước".
- SẴN SÀNG chỉ khi không có Blocker/Should.
- Luôn có trong "Chưa kiểm": compile và chạy thử (AI ở web không chạy được code). Gợi ý: compile và chạy thử trong Unity.

## Mẫu B — sửa X thì ảnh hưởng gì

```markdown
**Kết luận:** rủi ro <thấp | vừa | cao> — một câu vì sao.
| Nơi dùng | Dùng thế nào | Sửa kiểu <…> thì sao | Mức |
| --- | --- | --- | --- |
**Đường gọi ẩn đã kiểm:** Inspector, Animation Event, chuỗi tên, hàm engine, serialized …
**Cần kiểm sau khi sửa:** bước cụ thể (scene nào, bấm gì).
```
