---
name: iw-code-map
description: >-
  Bản đồ code chính xác cho project Unity (C# bằng Roslyn + nối dây Unity: prefab/scene gắn script, event Inspector, Animation Event, prefab lồng, Invoke/SendMessage/Resources.Load bằng chuỗi hằng) để review thay đổi ("thay đổi này chạm hàm nào, ai bị ảnh hưởng"), trả lời "ai gọi / ai dùng X", "class nào dùng class này", "sửa/xóa/đổi tên X thì ảnh hưởng chỗ nào", "script này gắn vào prefab/scene nào"; và mở web xem bản đồ (Toàn cảnh, Quanh một nút, tab Hỏi AI). Dùng khi người dùng hỏi các câu như vậy trong repo Unity, nhờ review thay đổi/nhánh, nói "bản đồ code", "code map", "/code-map", "mở bản đồ", "dựng bản đồ", hoặc trước khi đổi chữ ký / đổi tên / xóa một hàm, field, class public trong Unity. Chỉ đọc project. Trên Windows đọc file này bằng `Get-Content -Encoding UTF8` (thiếu thì PowerShell 5 đọc sai dấu).
---

# Bản đồ code Unity

Mục tiêu: trả lời câu hỏi "ai dùng gì" bằng **bản đồ dựng từ compiler + asset Unity**, không đoán bằng grep. Grep sót các chỗ Unity nối qua Inspector, prefab, scene, Animation Event; bản đồ thì có.

Mọi lệnh dùng `scripts/codemap.py` trong thư mục skill này, gọi bằng đường dẫn tuyệt đối: `<skill>` dưới đây = thư mục chứa file `SKILL.md` này (Claude Code ghi nó ở dòng "Base directory for this skill"; Codex: thư mục của file vừa đọc). `--project` nhận thư mục project Unity hoặc thư mục repo chứa nó. Bản đồ lưu ở `~/.iw-code-map/<tên project>_<mã đường dẫn>/`, không ghi gì vào repo. Hướng dẫn cho người dùng (cài, lệnh, lỗi thường gặp): `references/README.md`. Người dùng muốn lưu chỗ khác (ổ khác, đỡ chật ổ C): `home "<thư mục>"` (tự chuyển bản đồ cũ sang; web đang chạy thì lệnh từ chối, bảo người dùng tắt web trước); `home` không tham số = xem đang lưu ở đâu; `home --reset` = về mặc định.

**Có công cụ MCP `codemap` (map_search, map_node, map_impact, map_trace, map_usages, map_changes, map_diff, map_context, map_status, map_build, app_show…) thì dùng thẳng chúng** thay cho các lệnh bên dưới: cùng bản đồ, cùng kết quả, nhanh hơn. Chưa có và người dùng muốn nối: `connect claude` / `connect codex` (chỉ chạy khi họ đồng ý, vì nó ghi vào cấu hình của Claude Code / Codex).

## Các bước

**0. Có bản đồ chưa, còn mới không**

```
python <skill>/scripts/codemap.py status --project <repo>
```

- **Chưa có bản đồ:** chạy `doctor`, rồi nếu kết quả là SẴN SÀNG thì chạy `build`. Lần đầu build mất khoảng 45 giây với project khoảng 4 nghìn class (thêm khoảng 1 phút để build bộ đọc C#, cần mạng tải NuGet); các lần sau chỉ đọc lại assembly có file đổi (và assembly phụ thuộc nó), prefab/scene đổi: khoảng 10–25 giây. `build --full` = đọc lại toàn bộ. Báo người dùng trước vì lâu, cùng lúc nói bản đồ sẽ lưu ở đâu (dòng "Lưu bản đồ ở" của `doctor`) và cỡ khoảng 130 MB với project khoảng 4 nghìn class, để người dùng kịp bảo đổi chỗ (`home "<thư mục>"` trước `build`); không hỏi thêm câu riêng. Nếu `doctor` có dòng ✗ thì báo đúng dòng đó và cách sửa nó in ra, dừng lại.
- **Có file sửa sau khi dựng** và câu hỏi đụng tới các file đó (hoặc người dùng vừa sửa code liên quan): dựng lại. Không có gì đổi thì `build` xong ngay (khoảng 1 giây, in "Không có gì đổi"); đang có một lần dựng khác cho project đó (trang web, app) thì `build` báo và dừng: chờ nó xong rồi chạy lại. Nếu không dựng lại thì phải nói rõ kết quả có thể cũ (kết quả các lệnh tự ghi dòng "⚠ Bản đồ cũ" khi có file sửa sau khi dựng).

**1. Tra bản đồ**

| Lệnh | Dùng khi |
| --- | --- |
| `search <tên>` | Tìm id. Trùng tên thì chọn theo file/namespace; vẫn mơ hồ thì hỏi lại |
| `node <tên hoặc id>` | Class: class/asset nào dùng nó, nó dùng gì (gộp theo class, kèm loại dây và số lần), prefab/scene gắn nó, thành viên. Hàm/field: từng loại dây vào/ra |
| `usages <tên hoặc id> --limit 60` | Từng chỗ dùng kèm `file:dòng` (class: mọi thành viên, tính từ bên ngoài class); một hàm dùng nhiều lần thì ghi thêm các dòng khác, field/property ghi đọc hay ghi |
| `impact <tên hoặc id> [--depth 3]` | "Sửa X thì ảnh hưởng tới đâu": đi lên nhiều tầng (1 = dùng trực tiếp, 2–3 = qua trung gian), kể cả prefab/Inspector và gọi qua class cha; cuối có **điểm vào để thử** (hàm Unity tự gọi, nút Inspector) và **test chạm tới** |
| `trace <tên hoặc id> [--from <tên hoặc id>] [--depth N]` | "Bấm gì / màn nào / test nào thì chạy tới X": đường ngắn nhất từ mỗi điểm vào (nút/event Inspector trong prefab, hàm Unity tự gọi kèm prefab/scene gắn script, `[RuntimeInitializeOnLoadMethod]`/`[MenuItem]`, test) tới X; có `--from` = đường ngắn nhất từ một hàm tới X. Ưu tiên gọi thẳng; bước "qua base/interface", callback, chuỗi là gần đúng. `--depth` = số bước đi ngược (mặc định 10, có `--from`: 15) |
| `changes [--base main]` | Review thay đổi: file đổi (chưa commit, hoặc từ điểm tách với nhánh/commit), từng hàm/field bị chạm kèm số chỗ dùng và **mức rủi ro** CAO/VỪA/THẤP/CHƯA RÕ/MỚI (xem CAO/VỪA trước; CHƯA RÕ = bản đồ không thấy ai dùng, không phải an toàn), cờ asset (thiếu `.meta`, đổi GUID…), và mục **"Dây Unity bị đứt do thay đổi"** (event Inspector / Animation Event / gọi bằng chuỗi tới hàm vừa xóa hay đổi tên, script xóa mà prefab còn gắn, đổi GUID còn người trỏ, field serialized đổi tên thiếu `[FormerlySerializedAs]` — luôn báo cho người dùng). File đổi tên được nhận ra (`git -M`). Thêm các mục: **Luật Unity trên dòng thêm** (tìm/nạp hay cấp phát trong code chạy mỗi frame — kể cả hàm mà `Update` gọi tới; đăng ký event không hủy), **Có thể thành code chết do thay đổi**, **Cần thử** (điểm vào chạy tới chỗ sửa) và **Test liên quan** (test chạm tới chỗ sửa, gom theo class để chạy trong Test Runner). Sau đó `usages` các khai báo bị chạm và `git diff` để đọc nội dung |
| `context [--base main] [--tokens 1500]` | Gói ngữ cảnh: dòng khai báo của code liên quan nhất tới chỗ đổi (ai gọi nó, nó gọi gì, hàng xóm), xếp hạng và cắt vừa số token — để hiểu bối cảnh mà không đọc cả file |

Tên dạng `ScoreManager`, `ScoreManager.AddScore`, id đầy đủ (`T:Ns.Class`, `M:Class.Method(...)`) hoặc kiểu C# (`UIHelper.ShowPopup<T>`, `SoundManager.PlaySFX(AudioClip, bool, float, Action)`: tham số chọn đúng hàm trùng tên). Nếu đưa tên, lệnh tự lấy kết quả khớp nhất và in ra id đã lấy; kiểm lại id đó có đúng thứ người dùng hỏi không. Id có `` ` `` hoặc ngoặc thì đặt trong **nháy đơn** khi gõ lệnh (bash lẫn PowerShell đều hiểu sai dấu `` ` `` trong nháy kép), hoặc gõ dạng C# cho gọn.

**2. Đọc code tại các dòng bản đồ chỉ ra**, rồi mới trả lời "lúc nào / tại sao / ảnh hưởng gì". Bản đồ trả lời "ở đâu"; lý do phải đọc code.

**3. Trả lời:** tiếng Việt, ngắn. Dẫn chứng dạng `đường/dẫn/File.cs:dòng`. Ghi bản đồ dựng lúc nào nếu có thể đã cũ. Nêu giới hạn bên dưới khi chúng liên quan tới câu hỏi.

**4. Web (khi người dùng muốn xem):** chạy `serve --project <repo>` (chạy mãi tới khi Ctrl+C, nên chạy nền hoặc trong Terminal của người dùng), đưa link `http://localhost:8765` (cổng bận thì server in cổng khác). Web tên **CodeMap**, có: Toàn cảnh cả project, Quanh một nút (trái = ai dùng nó, phải = nó dùng gì), tab Code, tab **Hỏi AI** (Claude Code hoặc Codex, chỉ đọc + bản đồ; cần lệnh `claude` hoặc `codex` đã đăng nhập, chọn trong ô model). Nút "Kỹ năng review" (trong khung soạn) bật luật + kỹ năng review (xem thay đổi git, ảnh hưởng khi sửa, tìm lỗi, Unity, quảng cáo, sơ đồ); ô chọn model cạnh nút đó (mặc định = model Claude Code đặt sẵn trên máy, ghi tên thật). Đây là review đọc, không compile. Bản đồ cũ thì đầu trang có nút cam "Dựng lại".

## Giới hạn (nói ra khi liên quan)

- Bản đồ **không thấy**: reflection; key Addressables; chuỗi ghép lúc chạy (`Invoke("Show" + id)`, `Resources.Load(path)` với `path` là biến); `UnitySendMessage` từ plugin native; toán tử tự định nghĩa. Khi bản đồ nói "không ai dùng", grep thêm tên dạng chuỗi (`"TênHàm"`) trước khi kết luận an toàn để xóa. Kết quả `node`/`usages`/`impact` có dòng **"Có thể thiếu"** nói đường nào bản đồ có thể sót cho đúng nút đó: nhắc lại khi trả lời.
- `trace`, "Cần thử", "Test liên quan" đi theo bản đồ tĩnh: gọi qua class cha/interface được tính, trừ lời gọi không thể chạy override đó — kiểu object ở từng chỗ gọi lấy từ compiler (`base.X()`, `X()` trong class anh em, `ClassKhác.instance.X()`, biến khai kiểu khác, `CreatePopup<ClassKhác>()` tới code của class cha); gọi trên biến kiểu class cha/interface (`PopupUIV2 p; p.X()`) vẫn tính vì lúc chạy có thể là bất kỳ class con nào, nên đường qua nhiều bước "qua base/interface" vẫn ít chắc chắn; test xa hơn 6 bước chỉ đếm, không liệt kê.
- `Invoke`/`StartCoroutine`/`SendMessage("tên")` và `Resources.Load("a/b")` với chuỗi **hằng** thì có (dây `string-call`, `res-load`), nhưng chỉ khớp theo tên nên gần đúng: `SendMessage` nối tới mọi MonoBehaviour có hàm cùng tên.
- Chỉ code có trong các `.csproj` Unity sinh. File `.cs` mới mà Unity chưa sinh lại csproj thì chưa có (build in cảnh báo).
- Animation Event chỉ khớp theo tên hàm.

## Không làm

- Không sửa project, không commit. Lệnh nào của skill cũng chỉ đọc repo.
- Không dựng lại bản đồ khi đã có bản còn mới và câu hỏi không đụng file vừa sửa.
- Không mở web khi người dùng chỉ hỏi một câu: tra bằng lệnh là đủ.

## Lỗi thường gặp

- `Chưa có .csproj` / thiếu `Library/ScriptAssemblies`: mở project trong Unity một lần (Preferences > External Tools > Regenerate project files).
- Build bộ đọc C# lỗi tải gói: máy cần mạng tới nuget.org lần đầu.
- Trên Windows, sandbox của Bash trong Claude Code giấu file ghi vào `%LOCALAPPDATA%`; vì vậy bản đồ mặc định nằm ở `~/.iw-code-map`, thấy được cả trong và ngoài sandbox.
