---
name: quang-cao
description: Đọc, giải thích và review code quảng cáo trong Unity (AdMob, AppLovin MAX, LevelPlay; rewarded, interstitial, banner, app open; revenue, ad_impression; consent GDPR/UMP/ATT). Dùng khi câu hỏi hoặc thay đổi chạm vào ads, reward từ ads, tracking doanh thu quảng cáo.
---

# Quảng cáo (ads)

Rút từ skill `iw-unity-advertising`, phần runtime + tracking, cho việc đọc/review code. Phần build (Gradle, CocoaPods, EDM4U) không có ở đây — cần thì dùng skill đó trong Claude Code.

**Code ads chạm doanh thu.** Khi review: đọc luật repo (`AGENTS.md`/`CLAUDE.md`) về sửa ads/IAP/thưởng và nêu nếu thay đổi cần được duyệt. Mức tối thiểu cho lỗi mất thưởng/mất doanh thu/tracking sai: **Blocker**.

## Xác định trước

- Mediation nào (`MaxSdk`, `GoogleMobileAds`, `LevelPlay`/`IronSource`, module `VirtueSky.Ads`…) — `Grep` namespace; class bọc ads của project (`map_search` "Ads").
- Luồng: load → (sẵn sàng) → show → displayed → paid/impression → (reward) → closed. `load success` chưa phải impression.

## Reward

- Chỉ trao thưởng theo **event reward** (AdMob `OnUserEarnedReward`, MAX `OnAdReceivedRewardEvent`, LevelPlay `OnAdRewarded`), **không** theo close.
- Thứ tự reward ↔ close **không bảo đảm** (Android: close có thể đến trước, callback có thể bị hoãn tới khi quay lại app). Đúng: hai cờ `earned` + `closed`, chốt khi có cả hai; timeout (thời gian thực) chỉ để kết luận "bỏ qua". Delay cố định ngắn làm điều kiện duy nhất → "xem hết mà không nhận thưởng".
- Trao hai lần (cả reward lẫn close), callback của lần show trước còn giữ, show khi chưa sẵn sàng nên không callback nào về → UI kẹt loading. Reset cờ/callback mỗi lần show.
- Mỗi lối ra của popup "xem ads nhận thưởng" (xem xong, bỏ giữa chừng, không có ads, lỗi, mất mạng, phím Back) phải trả UI về trạng thái đúng đúng một lần.

## Thread và callback

- Callback native có thể ở thread khác: đụng UI/GameObject/coroutine/`Time` phải đưa về main thread **từng event** (AdMob: `MobileAdsEventExecutor.ExecuteInUpdate` hoặc dispatcher của project).
- **Không** bật `MobileAds.RaiseAdEventsOnUnityMainThread = true` (Google: lệch/mất revenue khi app pause).
- **Ngoại lệ:** log revenue (`OnAdPaid`, `OnAdRevenuePaidEvent`, `OnImpressionDataReady`) **không** đưa về main thread/coroutine — mất event khi app bị pause sau khi đóng ads.

## Tracking doanh thu

- Mỗi impression log **một lần**. Trùng `ad_impression` thường do: Firebase tự log khi AdMob đã link Firebase + code tự log thêm; handler đăng ký lại mỗi lần vào scene không gỡ; event global (LevelPlay) không lọc theo ad unit. Liệt kê đủ mọi nguồn trước khi kết luận.
- AdMob value tính bằng micros → chia 1.000.000. Revenue null/0 (LevelPlay) → bỏ, không gửi 0.
- Tham số thường cần: `ad_platform`, `ad_source`, `ad_unit_name`, `ad_format`, `value`, `currency` (USD). AdMob lấy `ad_source` qua `GetResponseInfo()` sau khi load xong.
- Banner object tạo mới mà không bind lại handler paid → mất revenue banner.

## Interstitial, app open, banner

- Sau close: reload; lỗi thì retry giãn cách, không reload mỗi frame.
- App open: không show ngay sau khi vừa đóng fullscreen ad khác (quay lại app cũng phát foreground) → mốc thời gian đóng ad gần nhất + cờ "đang show ad"; thường bỏ lần foreground đầu (cold start).
- Banner: không tạo mới mỗi lần show mà không hủy cái cũ (chồng 2 banner, leak). Remove ads: chặn cả load lẫn show và hủy banner đang hiện.

## Consent

- Mỗi lần mở app gọi cập nhật consent; chỉ init/load ads khi `CanRequestAds()` đúng — kiểm cả ngay sau cập nhật và sau form; có lỗi vẫn kiểm. Cờ chống init hai lần. Callback UMP có thể ngoài main thread.

## Không có ads / no fill

Thường do cấu hình (bundle id, ad unit đúng nền tảng, test device, country, floor, consent), không phải code. Nêu checklist này trước khi nghi code; kiểm bằng Ad Inspector (AdMob), Mediation Debugger (MAX), Test Suite (LevelPlay), Firebase DebugView cho `ad_impression` — ghi vào "Cần kiểm" vì AI ở web không chạy được.
