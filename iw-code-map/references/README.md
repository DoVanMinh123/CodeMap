# CodeMap · `iw-code-map`

**Biết ngay một thay đổi code Unity chạm tới đâu.** Sửa một hàm, một field hay một prefab, CodeMap cho bạn biết ai đang dùng nó, mức rủi ro ra sao, dây Unity nào sẽ đứt và cần bấm gì trong game để thử lại.

CodeMap đọc code bằng chính compiler C# và đọc cả file prefab/scene của Unity, nên thấy được những chỗ tìm chữ (grep) bỏ sót: event gắn trong Inspector, script gắn trên prefab, Animation Event, `Invoke("Tên")`. Bạn hỏi qua **Claude Code** hoặc **Codex**, hoặc xem trên web. Công cụ chỉ đọc, không sửa gì trong repo.

> Không muốn cài Python/.NET hay gõ lệnh? Dùng **app CodeMap** cho Windows và macOS: cùng bản đồ, cùng trang web, có sẵn mọi thứ, tự báo bản mới ([trang Releases](https://github.com/DoVanMinh123/CodeMap/releases/latest), [hướng dẫn app](../../app/README.md)).

[Cài đặt](#cài-đặt) · [Hỏi được gì](#hỏi-được-gì) · [Xem một thay đổi](#xem-một-thay-đổi) · [Trang web](#trang-web) · [Lệnh](#lệnh) · [Gặp lỗi?](#gặp-lỗi) · [Cập nhật, gỡ](#cập-nhật-đổi-chỗ-lưu-gỡ)

---

## Cài đặt

Làm một lần trên mỗi máy, khoảng **10 phút**. Gồm 5 bước:

| | Bước | Làm gì |
| --- | --- | --- |
| 1 | [Chuẩn bị máy](#1-chuẩn-bị-máy) | Python, .NET SDK 10, git (và Claude Code hoặc Codex nếu muốn hỏi AI) |
| 2 | [Chuẩn bị project Unity](#2-chuẩn-bị-project-unity) | mở project trong Unity một lần |
| 3 | [Cài skill](#3-cài-skill) | tải từ GitHub, chép vào thư mục skill |
| 4 | [Dựng bản đồ lần đầu](#4-dựng-bản-đồ-lần-đầu) | nhờ AI, hoặc tự chạy 3 lệnh |
| 5 | [Dùng thử](#5-dùng-thử) | hỏi một câu để chắc mọi thứ chạy |

### 1. Chuẩn bị máy

Mở **PowerShell**, chạy lệnh ở cột *Kiểm tra*. Thiếu cái nào thì cài bằng lệnh ở cột cuối:

| Cần | Kiểm tra | Thấy gì là được | Chưa có thì cài |
| --- | --- | --- | --- |
| **Python** 3.9 trở lên | `python --version` | `Python 3.9` trở lên | `winget install Python.Python.3.12` |
| **.NET SDK 10** | `dotnet --list-sdks` | có một dòng bắt đầu bằng `10.` | `winget install Microsoft.DotNet.SDK.10` |
| **git** | `git --version` | `git version …` | `winget install Git.Git` |
| **Claude Code** hoặc **Codex** *(để hỏi AI; không bắt buộc)* | `claude --version` hoặc `codex --version` | in ra số phiên bản | cài theo hướng dẫn của Claude Code / Codex, rồi gõ `claude` / `codex` một lần để đăng nhập |

Cài xong thì **đóng PowerShell và mở cửa sổ mới** để máy nhận lệnh vừa cài.

> Cài Python bằng file từ [python.org](https://www.python.org/downloads/) thì nhớ tick **"Add python.exe to PATH"**. Lần dựng bản đồ đầu tiên cần mạng tới **nuget.org** để tải thư viện đọc C#.

> **Trên Mac:** mở **Terminal** thay cho PowerShell, gõ `python3` thay cho `python`. Cài bằng `brew install python@3.13`, `brew install --cask dotnet-sdk` và `xcode-select --install` (git). Thư mục skill là `~/.claude/skills/iw-code-map` hoặc `~/.codex/skills/iw-code-map`; đặt tên ngắn bằng `cm=~/.claude/skills/iw-code-map/scripts/codemap.py` rồi chạy `python3 $cm doctor`, `python3 $cm build`.

### 2. Chuẩn bị project Unity

CodeMap đọc các file `.csproj` mà Unity sinh ra, nên project phải được **mở bằng Unity Editor ít nhất một lần** và chờ compile xong.

Kiểm tra: thư mục project Unity (chỗ có `Assets/` và `ProjectSettings/`) phải có các file `*.csproj`. Không có thì trong Unity chọn **Edit › Preferences › External Tools › Regenerate project files**.

Repo cần là **git repo** để xem được thay đổi.

### 3. Cài skill

Lấy mã từ repo GitHub của CodeMap (https://github.com/DoVanMinh123/CodeMap): bấm **Code › Download ZIP** rồi giải nén, hoặc `git clone`. Trong đó có thư mục `iw-code-map`. Chép nó vào thư mục skill của AI bạn dùng (thay `<thư mục iw-code-map>` bằng đường dẫn tới thư mục đó, ví dụ `C:\Users\ban\Downloads\CodeMap\iw-code-map`):

```powershell
robocopy "<thư mục iw-code-map>" "$env:USERPROFILE\.claude\skills\iw-code-map" /MIR   # cho Claude Code
robocopy "<thư mục iw-code-map>" "$env:USERPROFILE\.codex\skills\iw-code-map" /MIR    # cho Codex
```

Mở lại Claude Code / Codex để nó thấy skill mới.

### 4. Dựng bản đồ lần đầu

Chọn một trong hai cách.

**Cách A — nhờ AI (dễ nhất, dùng Claude Code):** mở Claude Code trong thư mục repo và nói *"dựng bản đồ code"*. AI tự kiểm tra máy, báo thiếu gì, rồi dựng.

**Cách B — tự chạy lệnh** (nên dùng nếu bạn dùng **Codex**: Codex chạy lệnh trong sandbox nên có lúc không dựng được bản đồ).

Đầu tiên đặt tên ngắn `$cm` cho công cụ. Mỗi cửa sổ PowerShell mới phải chạy lại lệnh này:

```powershell
$cm = (Get-ChildItem "$env:USERPROFILE\.claude\skills", "$env:USERPROFILE\.claude\plugins", "$env:USERPROFILE\.codex\skills" -Recurse -Filter codemap.py -ErrorAction SilentlyContinue | Where-Object { $_.FullName -like "*iw-code-map*" } | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$cm
```

Thấy in ra đường dẫn tới `codemap.py` là được. In ra trống nghĩa là skill chưa cài (làm lại bước 3).

Rồi vào repo, kiểm tra và dựng:

```powershell
cd C:\đường\dẫn\repo-unity
python $cm doctor                  # kiểm tra máy + project
python $cm build                   # dựng bản đồ
```

`doctor` in ra từng mục. Dòng cuối **`Kết quả: SẴN SÀNG`** là dựng được:

```text
 ✓ .NET SDK 10 (có: 10)
 ✗ Chưa có .csproj
     → mở project trong Unity một lần (Preferences > External Tools > Regenerate project files)
 ! Chưa có bản đồ
Kết quả: còn 1 việc cần sửa (dấu ✗)
```

- `✓` ổn · `✗` phải sửa: làm theo dòng `→` ngay dưới rồi chạy lại `doctor` · `!` chỉ là lưu ý, vẫn dựng được.

`build` lần đầu mất **1–2 phút** (project khoảng 4 nghìn class). Bản đồ chiếm khoảng **130 MB** và không ghi gì vào repo.

**Bản đồ lưu ở đâu?** Mặc định là `%USERPROFILE%\.iw-code-map\` (trong thư mục người dùng, thường ở ổ C); `build` in chỗ này ở dòng đầu. Muốn để chỗ khác, chạy `home` **trước** `build`, với bất kỳ thư mục nào bạn chọn (chưa có thì công cụ tự tạo):

```powershell
python $cm home "<thư mục bạn chọn>"     # ví dụ: "E:\Tools\CodeMap", "$env:USERPROFILE\Documents\CodeMap"
```

Chỉ cần chạy một lần, máy nhớ cho các lần sau. Lỡ dựng rồi mới muốn đổi cũng được: xem [Đổi chỗ lưu bản đồ](#đổi-chỗ-lưu-bản-đồ).

### 5. Dùng thử

Mở Claude Code hoặc Codex trong repo và hỏi:

> *"thay đổi chưa commit chạm tới đâu?"*

Thấy AI trả lời kèm mức rủi ro và `file:dòng` là xong. Muốn xem bằng hình thì chạy `python $cm serve --open` (mở `http://localhost:8765`, bấm Ctrl+C để tắt).

> **Sau này sửa code:** không cần làm gì thêm. AI tự dựng lại bản đồ khi câu hỏi đụng tới file vừa sửa; trên web có nút **Dựng lại**; tự chạy lệnh thì `python $cm build` (chỉ đọc lại phần đổi, 10–25 giây; không có gì đổi từ lần dựng trước thì xong ngay, khoảng 1 giây).

---

## Hỏi được gì

Hỏi Claude Code / Codex bằng tiếng Việt ngay trong repo, hoặc chạy lệnh tương ứng:

| Bạn muốn biết | Hỏi AI | Lệnh |
| --- | --- | --- |
| Thay đổi của mình **chạm tới đâu**, rủi ro mức nào | *"thay đổi chưa commit chạm tới đâu?"*, *"nhánh này so với main ảnh hưởng gì?"* | `changes --base main` |
| Sửa một hàm thì **ai bị ảnh hưởng** | *"sửa `ScoreManager.AddScore` thì ảnh hưởng tới đâu?"* | `impact ScoreManager.AddScore` |
| **Bấm gì trong game** thì chạy tới một hàm | *"bấm gì thì chạy tới `ScoreManager.AddScore`?"* | `trace ScoreManager.AddScore` |
| Ai gọi một hàm, xóa có an toàn không | *"ai gọi `ScoreManager.AddScore`?"* | `usages ScoreManager.AddScore` |
| Class nào dùng class này, script gắn prefab nào | *"`AudioPlayer` gắn vào prefab nào?"* | `node AudioPlayer` |
| Xem bằng hình | *"mở bản đồ code"* | `serve --open` |

Bình thường AI tự chọn skill khi câu hỏi khớp. Muốn gọi thẳng: trong **Claude Code** gõ `/` rồi chọn `iw-code-map`; trong **Codex** gõ `$iw-code-map` (hoặc `/skills` rồi chọn).

---

## Xem một thay đổi

`changes` lấy `git diff` rồi đối chiếu với bản đồ. Kết quả trông như sau (rút gọn, tên là ví dụ):

```text
Rủi ro: CAO 3 · VỪA 5 · THẤP 21 · CHƯA RÕ 1 · MỚI 40
Xem trước:
- [CAO] PopupBase.Hide @ PopupBase.cs:120 · 33 chỗ dùng (27 class)
- [CAO] ItemCard.btnBuy @ ItemCard.cs:46 — đổi dòng khai báo; field serialized,
        script gắn trong 5 prefab
Dây Unity bị đứt do thay đổi — compiler không bắt được:
- [VỪA] field serialized ShopPanel.oldBanner bị xóa @ Shop.prefab — prefab còn giá trị cũ
Luật Unity trên dòng thêm:
- [THẤP] EnemySpawner.cs:50 (gọi từ Update, chạy mỗi frame): `new Dictionary` → rác GC
```

**Mức rủi ro** giúp bạn biết xem chỗ nào trước. Mức chỉ dựa vào bản đồ, không chạy code:

| Mức | Khi nào |
| --- | --- |
| **CAO** | Dùng ở nhiều nơi (≥ 15). Hoặc đổi tên / tham số / kiểu của thứ Unity tìm theo tên: hàm gắn event Inspector, Animation Event, hàm Unity như `Awake`, field lưu trong prefab. Hoặc xóa mà nơi khác còn dùng. |
| **VỪA** | Dùng ở vài nơi (≥ 5), có dây Unity, field của script gắn trên prefab, gọi qua class cha, chạy mỗi frame |
| **THẤP** | Ít chỗ dùng (compiler tự kiểm giúp), hoặc chỉ đổi comment |
| **CHƯA RÕ** | Bản đồ không thấy ai dùng. **Không có nghĩa là an toàn**: có thể được gọi ngầm, hoặc là code chết |
| **MỚI** | Code mới thêm. Nếu ghi *"chưa thấy ai gọi"* thì xem có quên nối không |

Ngoài ra kết quả còn có:

- **Dây Unity bị đứt** — những lỗi compiler không báo nhưng Unity hỏng âm thầm: event Inspector gọi tới hàm vừa xóa/đổi tên, `Resources.Load` tới file đã dời, xóa script mà prefab còn gắn, đổi tên field thiếu `[FormerlySerializedAs]` khi prefab còn giá trị, đổi GUID trong `.meta`…
- **Luật Unity trên dòng mới thêm** — `GetComponent`, `Find`, cấp phát bộ nhớ trong code chạy mỗi frame; đăng ký event mà quên hủy.
- **Code có thể thành chết** — hàm mà lời gọi cuối cùng vừa bị xóa.
- **Cần thử** — bấm nút nào, mở màn nào để chạy tới chỗ vừa sửa.
- **Test liên quan** — test nào chạm tới chỗ sửa, để chạy trong Test Runner.

> Bản đồ phải được dựng **sau** khi bạn sửa code. AI tự dựng lại khi cần; tự chạy lệnh thì `build` trước (chỉ đọc lại phần đổi, 10–25 giây).

---

## Trang web

```powershell
python $cm serve --open
```

**Toàn cảnh:** cả project trên một màn hình. Chấm to là thứ được dùng nhiều. Bấm một chấm để xem chi tiết, bấm đúp để xem quanh nó.

**Quanh một nút:** bên trái là ai dùng nó, bên phải là nó dùng gì. Ví dụ: bấm vào một hàm xử lý nút bấm thì thấy prefab nào gọi nó qua Inspector (bên trái) và nó gọi tiếp những hàm nào (bên phải).

Khung bên phải có 3 tab:
- **Chi tiết** — file, ai dùng, gắn prefab nào. Mục **Khi sửa nút này** cho biết ảnh hưởng tới đâu và bấm gì thì chạy tới đây.
- **Code** — khai báo và từng chỗ dùng nó, ghi rõ chỗ nào đọc, chỗ nào ghi. Bấm `file:dòng` để mở VS Code.
- **Hỏi AI** — hỏi bằng tiếng Việt về nút đang chọn hoặc cả project.

Vài điều về tab Hỏi AI:
- Nên bật **Kỹ năng review** để AI biết xem thay đổi git, tìm chỗ bị ảnh hưởng, bắt lỗi dùng sai Unity.
- AI chạy bằng Claude Code hoặc Codex **đăng nhập của chính bạn**, phí tính vào tài khoản đó. Web không cần key riêng.
- AI chỉ đọc, không sửa gì.

Code đổi sau khi dựng bản đồ thì đầu trang hiện nút cam **Dựng lại**; bấm là xong, trong lúc chờ vẫn xem được bản cũ.

**Giao diện:** mặc định là **Khối pixel** (nút nổi kiểu khối, bản đồ chấm tròn, dây cong). Thanh trên cùng là bầu trời: ngày là hoàng hôn có mây trôi và một bác thợ mỏ thỉnh thoảng đi dạo, đêm có trăng, sao và bác nằm ngủ. Nút ☾ / ☀ đổi ngày / đêm: bác thợ mỏ gạt cần, làn sóng ô vuông đổi giao diện. Ở vùng trống quanh sơ đồ có lá rơi, bướm (ngày) hoặc đom đóm (đêm), không bao giờ đè lên chấm hay dây. Khung trái có **Bắt đầu từ đây** (3 bước cho người mới) và **Màu trên bản đồ**: rê chuột vào một màu thì các chấm loại đó sáng lên. Ở Toàn cảnh còn có **Cách xem** (tô màu theo thư mục / loại, khi nào hiện dây), **Túi đồ** (mỗi loại class / prefab… một ô, bấm để ẩn / hiện), **Thư mục** (thanh tỉ lệ + nhãn từng thư mục, bấm để ẩn, "Chỉ hiện" một thư mục) và **Nâng cao**; thẻ nào cũng thu gọn được. Hiệu ứng nhỏ khác: vòng sáng khi bấm chấm, khối xếp khi đang dựng, khối vỡ khi dựng xong; tắt ở nút **?** → **Giao diện**. Ở đó cũng chọn lại được giao diện **Cổ điển** trước đây.

**Trợ lý Mực:** một lọ mực pixel nằm ngủ ở góc trống của trang (không đè lên chấm, nút hay chữ). Bấm vào Mực, gõ câu hỏi về cách dùng app ("đổi giao diện tối ở đâu", "sửa class này ảnh hưởng tới đâu", "tìm ScoreManager"…): Mực nói một câu, đi tới đúng chỗ, bấm thử cho bạn xem (mở thẻ, đổi tab, mở Hướng dẫn trước nếu cần) rồi giải thích. Nút đổi cài đặt của bạn (đổi model, lọc thư mục, xếp lại bản đồ, chép vào clipboard…) thì Mực chỉ chỗ, để bạn tự bấm. Mực hiểu câu có dấu hay không dấu, viết tắt (ko, đc, ntn…), gõ sai nhẹ và vài từ tiếng Anh (dark mode, search, reload, find usages…); trả lời ngay từ danh sách chức năng có sẵn; câu dài hay khó hiểu thì đưa ra vài chỗ gần nhất để chọn, rồi mới nhờ AI của máy (Claude Code / Codex) chọn giúp, chỉ gửi câu hỏi, không gửi code. Câu hỏi về code thì Mực điền sẵn vào tab **Hỏi AI**. Bật / tắt ở nút **?** → **Giao diện** → **Trợ lý Mực**.

---

## Kết nối AI (MCP)

Nối một lần, Claude Code và Codex dùng được bản đồ ở mọi project Unity mà không phải nhắc tới skill:

```powershell
python $cm connect claude     # hoặc: codex, all
python $cm connect            # xem đang nối chưa
python $cm connect all --off  # gỡ
```

(Trên web: nút **?** → **Kết nối AI**.) Sau đó mở một phiên AI **mới** trong thư mục project; dùng app Claude thì thoát hẳn app rồi mở lại.

| Bạn nói | AI làm |
| --- | --- |
| "Ai gọi `ScoreManager.AddScore`?", "sửa class này ảnh hưởng tới đâu?" | Tra bản đồ của project trong thư mục đang mở |
| "Review thay đổi chưa commit" | Lấy file, hàm bị chạm kèm mức rủi ro, rồi đọc diff |
| "Bản đồ còn mới không, cũ thì dựng lại" | Xem và dựng lại (không vướng sandbox của Codex) |
| "Mở trong CodeMap cho tôi xem" | Đưa cửa sổ CodeMap đang mở tới đúng class, đúng dòng |
| "Cái tôi đang chọn dùng ở đâu?" | Đọc nút bạn đang chọn trong CodeMap rồi tra |

- MCP chạy trên máy bạn và chỉ đọc project; thứ duy nhất nó ghi là bản đồ. Phần AI tra được (tên hàm, file:dòng, đoạn code) gửi tới dịch vụ AI đó, giống như khi nó tự đọc file.
- Chỉ AI đã nối trên máy này điều khiển được cửa sổ: mỗi lần mở CodeMap có một khóa mới, nằm trong thư mục người dùng (`.iw-code-map-live`). Tắt hẳn: bỏ tick **Cho AI điều khiển cửa sổ này**.
- AI khác hỗ trợ MCP: lệnh `connect` in sẵn dòng lệnh server để khai báo.

## Lệnh

Chạy trong thư mục repo, sau khi đặt `$cm` như [bước 4](#4-dựng-bản-đồ-lần-đầu) (ở chỗ khác thì thêm `--project C:\đường\dẫn\repo`). Không bắt buộc: hỏi AI là AI tự chạy các lệnh này.

```powershell
python $cm changes                 # thay đổi chưa commit: chạm tới đâu, rủi ro, dây đứt, cần thử
python $cm changes --base main     # cả nhánh so với main (dùng trước khi tạo merge request)
python $cm impact Player.Coins     # ai phụ thuộc vào nó, đi lên 3 tầng
python $cm trace Player.Coins      # bấm gì / màn nào / test nào chạy tới nó
python $cm usages Player.Coins     # từng chỗ dùng kèm file:dòng
python $cm node Player             # ai dùng nó, nó dùng gì, gắn prefab nào
python $cm search Player           # tìm theo tên
python $cm build                   # dựng lại bản đồ sau khi sửa code
python $cm status                  # bản đồ dựng lúc nào, đã cũ chưa
python $cm serve --open            # mở web
python $cm doctor                  # kiểm tra máy
```

Các tên `Player`, `AudioPlayer`, `ScoreManager` chỉ là ví dụ; thay bằng tên trong project của bạn. Viết `Class` hoặc `Class.Member` là đủ. Hàm trùng tên thì ghi thêm tham số như trong C#: `MainMenu.Load(bool, bool)`.

---

## Bản đồ không thấy gì

Bản đồ thấy đúng những gì code và file Unity ghi rõ. Nó **không thấy**:
- reflection, key Addressables;
- tên ghép lúc chạy như `Invoke("Show" + id)`, `Resources.Load(path)` với `path` là biến;
- plugin native gọi vào C#.

`Invoke("Tên")`, `SendMessage("Tên")`, Animation Event thì có, nhưng chỉ khớp theo tên nên có thể thừa.

Vì vậy khi bản đồ nói *"không ai dùng"*, hãy tìm thêm tên đó dạng chuỗi (`"TênHàm"`) trước khi xóa. Kết quả tra cứu luôn có dòng **"Có thể thiếu"** nhắc những đường có thể bị sót.

---

## Gặp lỗi?

**`doctor` báo chưa có `.csproj`** — Trong Unity: **Edit › Preferences › External Tools › Regenerate project files**.

**`build` lỗi khi tải gói NuGet** — Lần đầu cần mạng tới nuget.org. Kiểm tra mạng / proxy rồi chạy lại.

**`python` không chạy** — Cài lại Python, tick *"Add to PATH"*, mở cửa sổ PowerShell mới.

**Cổng 8765 đang bận** — Server tự lấy cổng khác và in ra địa chỉ, hoặc chọn cổng: `serve --port 8800`.

**Tab Hỏi AI báo không tìm thấy Claude Code / Codex** — Cài một trong hai rồi gõ `claude` hoặc `codex` một lần để đăng nhập. Phần bản đồ vẫn dùng bình thường.

**Hỏi AI báo model quá tải (*"at capacity"*, `503`)** — Chọn model khác trong ô model, hoặc đợi một lúc.

**Codex không tự dựng được bản đồ** — Codex chạy lệnh trong sandbox, có lúc không được ghi ra ngoài repo. [Kết nối AI](#kết-nối-ai-mcp) thì hết, hoặc dựng bản đồ bằng lệnh một lần ([cách B](#4-dựng-bản-đồ-lần-đầu)), sau đó Codex dùng bản đồ bình thường.

**Codex đọc hướng dẫn ra chữ lỗi dấu** — Nhắc Codex *"đọc SKILL.md bằng Get-Content -Encoding UTF8"*.

**Kết quả thiếu chỗ vừa viết** — Bản đồ đã cũ: `build` lại hoặc bấm **Dựng lại** trên web.

---

## Cập nhật, đổi chỗ lưu, gỡ

**Cập nhật:** tải bản mới từ GitHub (hoặc `git pull`) rồi chạy lại lệnh `robocopy` ở [bước 3](#3-cài-skill). Sau đó chạy `build` một lần để dựng lại bản đồ bằng bản mới (đang mở web thì tắt rồi mở lại).

### Đổi chỗ lưu bản đồ

```powershell
python $cm home                            # xem bản đồ đang lưu ở đâu
python $cm home "<thư mục bạn chọn>"       # chuyển bản đồ đã dựng sang đó và nhớ cho các lần sau
python $cm home --reset                    # về chỗ mặc định (%USERPROFILE%\.iw-code-map)
```

Thư mục nào cũng được, ổ nào cũng được; chưa có thì công cụ tự tạo. Tắt web trước khi đổi. Không muốn chuyển bản đồ cũ (để lần sau dựng lại ở chỗ mới) thì thêm `--no-move`.

**Gỡ:** chạy `python $cm connect all --off` nếu đã kết nối AI, xóa thư mục skill (`%USERPROFILE%\.claude\skills\iw-code-map`, `%USERPROFILE%\.codex\skills\iw-code-map`), rồi xóa thư mục bản đồ:

```powershell
python $cm home                    # xem bản đồ đang ở đâu (chạy trước khi gỡ skill)
Remove-Item -Recurse -Force "$env:USERPROFILE\.iw-code-map", "$env:USERPROFILE\.iw-code-map.json" -ErrorAction SilentlyContinue
```

Repo của bạn không bị đổi gì.
