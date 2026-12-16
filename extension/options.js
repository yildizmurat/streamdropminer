"use strict";

const ext = globalThis.browser ?? globalThis.chrome;
const $ = (id) => document.getElementById(id);

async function ensureOriginPermission(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return;
    const origin = parsed.origin + "/*";
    const has = await ext.permissions.contains({ origins: [origin] });
    if (!has) {
      await ext.permissions.request({ origins: [origin] });
    }
  } catch {
    // İzin isteği tarayıcı tarafından reddedilebilir veya zaten kapsanmış olabilir
  }
}

async function init() {
  const res = await ext.runtime.sendMessage({ type: "GET_SETTINGS" });
  const s = res.settings;
  $("serverUrl").value = s.serverUrl;
  $("apiPassword").value = s.apiPassword;
  $("autoClaim").checked = !!s.autoClaimInBrowser;
  $("lowQuality").checked = !!s.lowQualityInBrowser;
}

function readForm() {
  return {
    serverUrl: $("serverUrl").value.trim().replace(/\/+$/, "") || "http://127.0.0.1:8765",
    apiPassword: $("apiPassword").value.trim(),
    autoClaimInBrowser: $("autoClaim").checked,
    lowQualityInBrowser: $("lowQuality").checked,
  };
}

$("btnSave").addEventListener("click", async () => {
  const cfg = readForm();
  await ensureOriginPermission(cfg.serverUrl);
  await ext.runtime.sendMessage({ type: "SAVE_SETTINGS", settings: cfg });
  $("connStatus").textContent = "Ayarlar kaydedildi.";
});

$("btnTest").addEventListener("click", async () => {
  const cfg = readForm();
  await ensureOriginPermission(cfg.serverUrl);
  $("connStatus").textContent = "Bağlanılıyor...";
  const res = await ext.runtime.sendMessage({ type: "API_CALL", path: "/api/state", settingsOverride: cfg });
  if (res.ok) {
    const count = Object.keys(res.data.platforms || {}).length;
    $("connStatus").textContent = `Bağlantı başarılı! (${count} platform aktif)`;
  } else {
    $("connStatus").textContent = `Hata: ${res.error}`;
  }
});

$("btnSyncAll").addEventListener("click", async () => {
  const cfg = readForm();
  await ensureOriginPermission(cfg.serverUrl);
  await ext.runtime.sendMessage({ type: "SAVE_SETTINGS", settings: cfg });
  const out = $("syncOut");
  out.style.display = "block";
  out.textContent = "Aktarılıyor...";
  const res = await ext.runtime.sendMessage({ type: "SYNC_ALL" });
  if (!res.ok) {
    out.textContent = `Hata: ${res.error}`;
    return;
  }
  out.textContent = Object.entries(res.results)
    .map(([k, v]) => (v.ok ? `✓ ${k}: ${v.username}` : `✗ ${k}: ${v.error}`))
    .join("\n");
});

init();
