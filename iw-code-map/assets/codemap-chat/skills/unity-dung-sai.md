---
name: unity-dung-sai
description: Kiểm code Unity đúng/sai theo các bẫy hay gặp (lifecycle, coroutine, async, event, serialized, fake null, ScriptableObject, thời gian/pause, save trên mobile, hiệu năng hot path). Dùng khi người dùng hỏi code Unity viết đúng chưa, hoặc khi review chạm các vùng đó.
---

# Unity đúng/sai

Rút từ skill `clean-code-unity` (nội bộ) và các điểm mù Unity hay gặp khi review. Mỗi mục: **sai** → hậu quả → **đúng**. Chỉ nêu mục khớp với code đang xem, kèm `file:dòng`; không đọc cả danh sách cho người dùng.

**Phiên bản:** đọc `<project>/ProjectSettings/ProjectVersion.txt`. Unity 2022.3: C# 9, có `UnityEngine.Pool`, có `destroyCancellationToken` (2022.2+), **chưa có** `Awaitable` (Unity 6). Không khuyên API mới hơn phiên bản của project.

## Lifecycle và trạng thái

- Dựa vào thứ tự `Awake/Start` giữa hai object độc lập → lúc chạy lúc không → init tường minh hoặc Script Execution Order.
- `+=` trong `OnEnable`/`Start` không có `-=` ở `OnDisable`/`OnDestroy` → handler chạy 2 lần sau khi vào lại màn, gọi vào object đã hủy → cặp đăng ký theo đúng vòng đời; lambda inline không hủy được.
- Static/static event không reset → giữ giá trị qua nhiều lần vào màn (và qua lần Play khi tắt domain reload) → reset ở điểm bắt đầu phiên.
- Hai trạng thái phải đi cùng nhau (id + bộ đếm, handle + cờ "đang chạy") nhưng khác vòng đời (static vs instance, lưu vs không) → lệch khi bật/tắt lại.
- Object pool / popup ẩn-hiện: coroutine, tween, async, subscription của lần dùng trước còn chạy → hủy khi trả pool/đóng.

## Coroutine và async

- `StartCoroutine` trên object bị `SetActive(false)` → coroutine dừng, không tự chạy lại.
- Cờ chỉ nhả trong `finally` của coroutine → không chạy khi `StopCoroutine`/tắt object → cờ kẹt; nhả ở chỗ dừng.
- `StartCoroutine` chạy thân coroutine **ngay** tới `yield` đầu; gán handle/giá trị sau lời gọi là muộn.
- `WaitForSeconds` khi `Time.timeScale = 0` → không bao giờ xong → `WaitForSecondsRealtime` cho UI/popup.
- `async void` ngoài event handler; `await` xong không kiểm object còn sống → `MissingReferenceException` thoát ra, luồng sau không chạy → `async` có try/catch, kiểm `this == null` sau await, token theo vòng đời.
- `destroyCancellationToken` **không** hủy khi `SetActive(false)` → popup/pool cần `CancellationTokenSource` riêng mỗi lần mở.
- Callback SDK/native ở thread khác chạm Unity API → lỗi "main thread" → đưa về main thread (ngoại trừ log revenue, xem `codemap-chat:quang-cao`).

## `UnityEngine.Object`

- `obj?.Foo()`, `obj ?? x`, `obj ??= x`, `obj is null` **không** biết object đã `Destroy` → dùng `obj == null` / `if (obj)`.
- Biến kiểu interface chứa MonoBehaviour so `== null` cũng không biết đã Destroy → ép về `UnityEngine.Object` rồi so.
- `renderer.material` tạo bản sao mỗi renderer → phải `Destroy` khi xong; `sharedMaterial` đổi cho mọi object dùng chung.

## Serialized và asset

- Đổi tên field serialized không có `[FormerlySerializedAs("tênCũ")]` → mất giá trị trong mọi prefab/scene.
- `[field: SerializeField]` lưu theo tên backing field → đổi tên property là mất dữ liệu.
- Đổi tên class MonoBehaviour mà không đổi tên file (hoặc ngược lại), xóa/đổi `.meta` → "Missing script", gãy tham chiếu GUID.
- Đổi giá trị mặc định trong code → object đã có trong prefab giữ giá trị cũ.
- ScriptableObject dùng làm trạng thái runtime → dính giữa các lần Play trong Editor, mất khi tắt app trên máy.
- Addressables: mỗi `LoadAssetAsync`/`InstantiateAsync` cần `Release` tương ứng do chính owner gọi.

## Thời gian, save, nền tảng

- Đo thời lượng bằng hiệu `DateTime.Now` → sai khi đổi giờ → `Stopwatch`/`Time.realtimeSinceStartupAsDouble`; thưởng theo ngày dùng UTC/giờ server.
- Lưu trong `OnApplicationQuit` → iOS không gọi khi suspend/kill → lưu tại điểm nhận thưởng/kết thúc màn; `PlayerPrefs.Save()` khi cần.
- Code trong thư mục `Editor/` hoặc `UnityEditor` dùng từ runtime → vỡ build.
- Nhánh `#if UNITY_IOS/UNITY_ANDROID` không compile trên máy đang mở vẫn phải đọc.
- IL2CPP: reflection, generic qua interface, JSON cần constructor → kiểm `link.xml`/`[Preserve]`; Editor chạy được chưa chứng minh máy chạy được.

## Hiệu năng (chỉ khi ở hot path: `Update`, mỗi frame, vòng gameplay)

- `GetComponent`/`Find`/`Camera.main`/`FindObjectOfType` trong `Update` → cache.
- Nối chuỗi/`Debug.Log` trong `Update` → alloc mỗi frame (kể cả khi tắt logger).
- `gameObject.tag ==` → `CompareTag`; property shader/animator bằng chuỗi → cache ID.
- Không kết luận "chậm" khi không ở hot path và không có số đo; đề xuất cách đo (Profiler).
