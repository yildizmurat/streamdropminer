"use strict";

const ext = globalThis.browser ?? globalThis.chrome;

const DEFAULTS = {
  serverUrl: "http://127.0.0.1:8765",
  apiPassword: "",
  autoClaimInBrowser: true,
  lowQualityInBrowser: false,
};

const PLATFORM_COOKIES = {
  twitch: { domains: ["twitch.tv"], label: "Twitch" },
  kick: { domains: ["kick.com"], label: "Kick" },
  chzzk: { domains: ["naver.com", "chzzk.naver.com"], label: "CHZZK" },
  soop: { domains: ["sooplive.com", "sooplive.co.kr"], label: "SOOP" },
  vkvideo: { domains: ["live.vkvideo.ru", "vkvideo.ru"], label: "VK Video Live" },
  bilibili: { domains: ["bilibili.com", "live.bilibili.com"], label: "Bilibili Live" },
  douyu: { domains: ["douyu.com"], label: "Douyu" },
  steam: { domains: ["steamcommunity.com"], label: "Steam" },
  youtube: { domains: ["youtube.com"], label: "YouTube" },
  facebook: { domains: ["facebook.com", "fb.gg"], label: "Facebook Gaming" },
};

async function getSettings() {
  const stored = await ext.storage.local.get(Object.keys(DEFAULTS));
  return { ...DEFAULTS, ...stored };
}

function normalizeServer(url) {
  return String(url || DEFAULTS.serverUrl).trim().replace(/\/+$/, "");
}

async function serverFetch(path, { method = "GET", body = null, settingsOverride = null } = {}) {
  const cfg = settingsOverride || (await getSettings());
  const base = normalizeServer(cfg.serverUrl);
  const headers = { "Content-Type": "application/json" };
  if (cfg.apiPassword) {
    headers["X-API-Key"] = cfg.apiPassword;
  }
  const res = await fetch(`${base}${path}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });
  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (!res.ok) {
    throw new Error(data.detail || `HTTP ${res.status}`);
  }
  return data;
}

async function collectCookies(platform) {
  const spec = PLATFORM_COOKIES[platform];
  if (!spec) throw new Error(`Desteklenmeyen platform: ${platform}`);
  const seen = new Map();
  for (const domain of spec.domains) {
    const list = await ext.cookies.getAll({ domain });
    for (const c of list || []) {
      seen.set(`${c.domain}:${c.name}`, {
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path || "/",
      });
    }
  }
  const cookies = Array.from(seen.values());
  const byName = {};
  for (const c of cookies) {
    if (c.value || !(c.name in byName)) {
      byName[c.name] = c.value;
    }
  }
  const cookieHeader = cookies.map((c) => `${c.name}=${c.value}`).join("; ");

  if (platform === "twitch") {
    if (!byName["auth-token"]) {
      throw new Error("Twitch oturumu bulunamadı. Önce twitch.tv'ye giriş yapın.");
    }
    return { token: byName["auth-token"], device_id: byName["unique_id"] || null };
  }
  if (platform === "kick") {
    if (!byName["session_token"]) {
      throw new Error("Kick oturumu bulunamadı. Önce kick.com'a giriş yapın.");
    }
    return { token: byName["session_token"], cookies, cookie_header: cookieHeader };
  }
  if (platform === "chzzk") {
    if (!byName["NID_AUT"] || !byName["NID_SES"]) {
      throw new Error("CHZZK (Naver) çerezleri bulunamadı. Önce chzzk.naver.com'a giriş yapın.");
    }
    return { nid_aut: byName["NID_AUT"], nid_ses: byName["NID_SES"], cookies };
  }
  if (platform === "steam") {
    if (!byName["steamLoginSecure"]) {
      throw new Error("Steam oturumu bulunamadı. Önce steamcommunity.com'a giriş yapın.");
    }
    // Oturum yaklaşık bir gün geçerlidir; bu çerez varsa program süresi dolmadan yenisini alır
    const [refresh] = await ext.cookies.getAll({ domain: "login.steampowered.com", name: "steamRefresh_steam" });
    return {
      steam_login_secure: byName["steamLoginSecure"],
      sessionid: byName["sessionid"] || "",
      steamRefresh_steam: refresh?.value || "",
    };
  }
  if (platform === "bilibili") {
    if (!byName["SESSDATA"]) {
      throw new Error("Bilibili oturumu bulunamadı. Önce bilibili.com'a giriş yapın.");
    }
    return { sessdata: byName["SESSDATA"], bili_jct: byName["bili_jct"] || "", cookies, cookie_header: cookieHeader };
  }
  if (platform === "facebook") {
    if (!byName["c_user"] || !byName["xs"]) {
      throw new Error("Facebook oturumu bulunamadı (c_user/xs eksik). Önce facebook.com'a giriş yapın.");
    }
    return { c_user: byName["c_user"], xs: byName["xs"], cookies, cookie_header: cookieHeader };
  }
  if (!cookieHeader) {
    throw new Error(`${spec.label} çerezleri bulunamadı. Önce siteye giriş yapın.`);
  }
  return { cookie_header: cookieHeader, cookies };
}

async function syncPlatformCookies(platform) {
  const payload = await collectCookies(platform);
  return serverFetch(`/api/auth/${platform}/token`, { method: "POST", body: payload });
}

async function refreshBadge() {
  try {
    const snap = await serverFetch("/api/state");
    const platforms = Object.values(snap.platforms || {});
    const watching = platforms.filter((p) => p.state === "watching").length;
    const ready = platforms.reduce((a, p) => a + (p.ready_rewards_count || 0), 0);
    const matchedSubs = Number(snap.sub_rewards_matched_count || 0);
    if (ready > 0) {
      await ext.action.setBadgeText({ text: `!${ready}` });
      await ext.action.setBadgeBackgroundColor({ color: "#F59E0B" });
    } else if (watching > 0) {
      await ext.action.setBadgeText({ text: matchedSubs > 0 ? `${watching}*` : String(watching) });
      await ext.action.setBadgeBackgroundColor({ color: "#22C55E" });
    } else if (matchedSubs > 0) {
      await ext.action.setBadgeText({ text: "SUB" });
      await ext.action.setBadgeBackgroundColor({ color: "#F59E0B" });
    } else {
      await ext.action.setBadgeText({ text: "" });
    }
  } catch {
    await ext.action.setBadgeText({ text: "!" });
    await ext.action.setBadgeBackgroundColor({ color: "#EF4444" });
  }
}

ext.runtime.onInstalled.addListener(() => {
  ext.alarms.create("sdm-poll", { periodInMinutes: 1 });
  refreshBadge();
});

ext.runtime.onStartup.addListener(() => {
  ext.alarms.create("sdm-poll", { periodInMinutes: 1 });
  refreshBadge();
});

ext.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "sdm-poll") {
    refreshBadge();
  }
});

ext.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "GET_SETTINGS") {
        sendResponse({ ok: true, settings: await getSettings() });
      } else if (msg.type === "SAVE_SETTINGS") {
        await ext.storage.local.set(msg.settings || {});
        await refreshBadge();
        sendResponse({ ok: true });
      } else if (msg.type === "API_CALL") {
        const data = await serverFetch(msg.path, {
          method: msg.method || "GET",
          body: msg.body ?? null,
          settingsOverride: msg.settingsOverride || null,
        });
        sendResponse({ ok: true, data });
      } else if (msg.type === "SYNC_COOKIES") {
        const data = await syncPlatformCookies(msg.platform);
        await refreshBadge();
        sendResponse({ ok: true, data });
      } else if (msg.type === "SYNC_ALL") {
        const results = {};
        for (const plat of Object.keys(PLATFORM_COOKIES)) {
          try {
            const r = await syncPlatformCookies(plat);
            results[plat] = { ok: true, username: r.account?.username || "Bağlı" };
          } catch (err) {
            results[plat] = { ok: false, error: err.message };
          }
        }
        await refreshBadge();
        sendResponse({ ok: true, results });
      } else if (msg.type === "REFRESH_BADGE") {
        await refreshBadge();
        sendResponse({ ok: true });
      } else {
        sendResponse({ ok: false, error: "Bilinmeyen mesaj tipi" });
      }
    } catch (err) {
      sendResponse({ ok: false, error: err?.message || String(err) });
    }
  })();
  return true;
});
