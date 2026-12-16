---
name: so-do
description: Vẽ sơ đồ Mermaid (luồng chạy, chuỗi gọi giữa các class, ảnh hưởng của thay đổi) ngay trong khung chat. Dùng khi người dùng xin sơ đồ/hình, hoặc khi giải thích/review một luồng từ 4 bước trở lên nhảy qua nhiều class.
---

# Sơ đồ trong khung chat (Mermaid)

Trang web vẽ khối ` ```mermaid ` thành hình. Sơ đồ phải dựng từ code **đã đọc** và bản đồ, không vẽ theo đoán.

## Chọn loại

| Muốn cho thấy | Loại |
| --- | --- |
| Luồng chạy có nhánh (điều kiện, lối ra của popup) | `flowchart TD` |
| Ai gọi ai theo thời gian (callback, async, SDK) | `sequenceDiagram` |
| Ảnh hưởng của một thay đổi (nút bị chạm → nơi dùng) | `flowchart LR` |

## Luật vẽ

- Tối đa **15 nút**; nhiều hơn → gộp các bước phụ hoặc tách hai sơ đồ.
- **Id** nút ngắn, chỉ chữ ASCII (`A1`, `Ads`, `Popup`). **Nhãn** trong ngoặc kép, viết tiếng Việt có dấu bình thường, tối đa ~6 chữ: `Ads["Hiện quảng cáo thưởng"]`, hoặc tên hàm `Ads["AdsManager.ShowReward"]`. Không dùng `(`, `)`, `;`, `#` ngoài ngoặc kép; không dùng `<br/>`.
- Nhãn dây ngắn: `A -->|"reward"| B`. Nét đứt `-.->` cho đường gọi ẩn của Unity (Inspector, Animation Event, `SendMessage`).
- Review thay đổi: nút bị đổi tô màu bằng `classDef doi fill:#5a2a2a,stroke:#ff7a8a` rồi `class X doi`.
- Không đặt `file:dòng` trong sơ đồ (không bấm được): ngay dưới sơ đồ ghi danh sách "Bước → `file:dòng`".
- Một câu tóm tắt trước sơ đồ; không lặp lại nội dung sơ đồ bằng chữ.

## Ví dụ

```mermaid
flowchart TD
  Btn["Bấm nút xem quảng cáo"] --> Show["RewardPopup.OnWatch"]
  Show --> Ads["AdService.ShowRewarded"]
  Ads -->|"reward"| Give["Trao thưởng"]
  Ads -->|"đóng trước"| Wait["Chờ tín hiệu reward"]
  Wait --> Give
  classDef doi fill:#5a2a2a,stroke:#ff7a8a
  class Give doi
```
