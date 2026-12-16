"use strict";

(() => {
  const ext = globalThis.browser ?? globalThis.chrome;
  const host = location.hostname.toLowerCase();

  let settings = { autoClaimInBrowser: true, lowQualityInBrowser: false };

  async function loadSettings() {
    try {
      const res = await ext.storage.local.get(["autoClaimInBrowser", "lowQualityInBrowser"]);
      settings = {
        autoClaimInBrowser: res?.autoClaimInBrowser !== false,
        lowQualityInBrowser: !!res?.lowQualityInBrowser,
      };
      applyLowQualityIfEnabled();
    } catch {
      // ignore storage errors
    }
  }

  ext.storage.onChanged.addListener((changes) => {
    if (changes.autoClaimInBrowser) settings.autoClaimInBrowser = !!changes.autoClaimInBrowser.newValue;
    if (changes.lowQualityInBrowser) {
      settings.lowQualityInBrowser = !!changes.lowQualityInBrowser.newValue;
      applyLowQualityIfEnabled();
    }
  });

  function applyLowQualityIfEnabled() {
    if (!settings.lowQualityInBrowser) return;
    // Normal YouTube videolarını yanlışlıkla susturma; yalnızca canlı yayın sekmelerine uygula
    if (host.includes("youtube.com")) {
      const isLiveBadge = !!document.querySelector(".ytp-live-badge[disabled]");
      if (!location.pathname.endsWith("/live") && !isLiveBadge) {
        return;
      }
    }
    if (host.includes("facebook.com")) {
      const p = location.pathname.toLowerCase();
      if (!p.includes("/live") && !p.startsWith("/gaming")) {
        return;
      }
    }
    try {
      if (host.includes("twitch.tv")) {
        localStorage.setItem("video-quality", JSON.stringify({ default: "160p30" }));
      } else if (host.includes("kick.com")) {
        localStorage.setItem("player_quality", "160p");
      }
    } catch {
      // ignore storage restrictions
    }
    document.querySelectorAll("video").forEach((v) => {
      v.muted = true;
      v.volume = 0;
    });
  }

  const EXACT_CLAIM_LABELS = new Set([
    "claim now",
    "claim",
    "claim reward",
    "claim drop",
    "şimdi al",
    "ödülü al",
    "talep et",
    "받기",
    "수령",
    "수령하기",
  ]);

  function isDropsInventoryPage() {
    const p = location.pathname.toLowerCase();
    if (host.includes("twitch.tv")) return p.startsWith("/drops/inventory");
    if (host.includes("kick.com")) return p.startsWith("/drops");
    if (host.includes("chzzk.naver.com")) return p.startsWith("/drops");
    if (host.includes("sooplive.com")) return p.startsWith("/drops");
    return false;
  }

  function tryAutoClaim() {
    if (!settings.autoClaimInBrowser || !isDropsInventoryPage()) return;

    // Twitch özel seçici
    if (host.includes("twitch.tv")) {
      document
        .querySelectorAll('[data-test-selector="DropsCampaignInProgressRewardPresentation-claim-button"]')
        .forEach((btn) => {
          if (!btn.disabled && btn.offsetParent !== null) {
            btn.click();
          }
        });
    }

    // Yalnızca drops envanter sayfalarında birebir eşleşen claim butonları
    document.querySelectorAll("button").forEach((btn) => {
      if (btn.disabled || btn.offsetParent === null) return;
      const text = (btn.innerText || btn.textContent || "").trim().toLowerCase().replace(/\s+/g, " ");
      if (EXACT_CLAIM_LABELS.has(text)) {
        btn.click();
      }
    });
  }

  loadSettings();
  setInterval(() => {
    tryAutoClaim();
    applyLowQualityIfEnabled();
  }, 15000);
})();
