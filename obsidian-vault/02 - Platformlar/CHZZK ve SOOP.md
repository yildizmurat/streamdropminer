---
tags: [platform, chzzk, soop]
updated: 2026-12-17
---

# CHZZK ve SOOP

← [[Platformlar Özeti]]

## CHZZK (Naver)
- **Dosya:** `dropminer/providers/chzzk.py` (`tier: full`)
- **Giriş:** `NID_AUT` ve `NID_SES` çerezleri (`comm-api.game.naver.com/nng_main/v1/user/getUserStatus`).
- **Keşif:** `api.chzzk.naver.com/service/v1/categories/live` → `dropsCampaignNos` → `service/v2/drops/campaigns/{no}`.
- **İlerleme & Alım:** `commercial/v2/drops/rewards/{challenges,claims}` ve `PUT .../claim`.
- **İzleme:** `live-detail` üzerinden en düşük kalite HLS `HEAD`.
- **Abonelik / Özel Koşul:** `conditionType != TIME_BASED` olan ödüller `SubRewardReminder` olarak işaretlenir.

## SOOP (eski AfreecaTV)
- **Dosya:** `dropminer/providers/soop.py` (`tier: drops_live`)
- **Giriş:** `AuthTicket` / `PdboxTicket` içeren Cookie başlığı.
- **Keşif:** `live.sooplive.com/api/main_broad_list_api.php` (`is_drops=1`) + `soop_watch_channels`.
- **İzleme:** `player_live_api.php` (`CHANNEL.RESULT == 1`) canlı yoklama. Ödüller SOOP envanterinden alınır.
