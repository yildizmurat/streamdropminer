"use strict";

const ext = globalThis.browser ?? globalThis.chrome;
const $ = (id) => document.getElementById(id);

let settings = null;
let snapshot = null;
let currentContext = null;

function fmtBytes(n) {
  const v = Number(n || 0);
  if (v < 1024) return `${v} B`;
  if (v < 1024 ** 2) return `${(v / 1024).toFixed(1)} KB`;
  if (v < 1024 ** 3) return `${(v / 1024 ** 2).toFixed(1)} MB`;
  return `${(v / 1024 ** 3).toFixed(2)} GB`;
}

function showMsg(text, kind = "info") {
  const el = $("feedbackBar");
  el.textContent = text;
  el.className = `msg-bar ${kind}`;
}

function send(msg) {
  return ext.runtime.sendMessage(msg);
}

function detectContext(rawUrl) {
  if (!rawUrl) return null;
  let u;
  try {
    u = new URL(rawUrl);
  } catch {
    if (h.includes("vkvideo.ru")) {
    const ch = parts[0] && !["app", "categories", "about"].includes(parts[0].toLowerCase()) ? parts[0] : null;
    return { platform: "vkvideo", label: "VK Video Live", channel: ch };
  }
  if (h.includes("live.bilibili.com")) {
    const ch = parts.find((p) => /^\d+$/.test(p)) || null;
    return { platform: "bilibili", label: "Bilibili Live", channel: ch };
  }
  if (h.includes("douyu.com")) {
    const ch = parts.find((p) => /^\d+$/.test(p)) || null;
    return { platform: "douyu", label: "Douyu", channel: ch };
  }
  if (h.includes("facebook.com") || h.includes("fb.gg")) {
    const skip = new Set(["gaming", "watch", "live", "video", "home", "login", "friends", "groups"]);
    const ch = parts[0] && !skip.has(parts[0].toLowerCase()) ? parts[0] : (parts[1] || null);
    return { platform: "facebook", label: "Facebook Gaming", channel: ch };
  }
  return null;
  }
  const h = u.hostname.toLowerCase();
  const parts = u.pathname.split("/").filter(Boolean);
  if (h.includes("twitch.tv")) {
    const skip = new Set(["directory", "drops", "settings", "subscriptions", "inventory", "wallet", "search", "login", "videos"]);
    const ch = parts[0] && !skip.has(parts[0].toLowerCase()) ? parts[0] : null;
    return { platform: "twitch", label: "Twitch", channel: ch };
  }
  if (h.includes("kick.com")) {
    const skip = new Set(["browse", "categories", "drops", "dashboard", "following", "search", "settings"]);
    const ch = parts[0] && !skip.has(parts[0].toLowerCase()) ? parts[0] : null;
    return { platform: "kick", label: "Kick", channel: ch };
  }
  if (h.includes("chzzk.naver.com")) {
    const ch = parts[0] === "live" && parts[1] ? parts[1] : null;
    return { platform: "chzzk", label: "CHZZK", channel: ch };
  }
  if (h.includes("sooplive.com")) {
    const ch = h.startsWith("play.") && parts[0] ? parts[0] : null;
    return { platform: "soop", label: "SOOP", channel: ch };
  }
  if (h.includes("steamcommunity.com")) {
    const m = u.pathname.match(/\/broadcast\/watch\/(7656119\d{10})/);
    return { platform: "steam", label: "Steam", channel: m ? m[1] : null };
  }
  if (h.includes("youtube.com")) {
    let ch = null;
    if (parts[0] === "watch" && u.searchParams.get("v")) {
      ch = `watch?v=${u.searchParams.get("v")}`;
    } else if (parts[0] === "live" && parts[1]) {
      ch = `watch?v=${parts[1]}`;
    } else if (parts[0] && (parts[0].startsWith("@") || parts[0] === "channel")) {
      ch = parts.slice(0, parts[0] === "channel" ? 2 : 1).join("/");
    }
    return { platform: "youtube", label: "YouTube", channel: ch };
  }
  if (h.includes("vkvideo.ru")) {
    const ch = parts[0] && !["app", "categories", "about"].includes(parts[0].toLowerCase()) ? parts[0] : null;
    return { platform: "vkvideo", label: "VK Video Live", channel: ch };
  }
  if (h.includes("live.bilibili.com")) {
    const ch = parts.find((p) => /^\d+$/.test(p)) || null;
    return { platform: "bilibili", label: "Bilibili Live", channel: ch };
  }
  if (h.includes("douyu.com")) {
    const ch = parts.find((p) => /^\d+$/.test(p)) || null;
    return { platform: "douyu", label: "Douyu", channel: ch };
  }
  if (h.includes("facebook.com") || h.includes("fb.gg")) {
    const skip = new Set(["gaming", "watch", "live", "video", "home", "login", "friends", "groups"]);
    const ch = parts[0] && !skip.has(parts[0].toLowerCase()) ? parts[0] : (parts[1] || null);
    return { platform: "facebook", label: "Facebook Gaming", channel: ch };
  }
  return null;
}

function renderState() {
  if (!snapshot) return;
  $("connDot").className = "dot online";
  $("statusMsg").classList.add("hidden");
  $("statsRow").classList.remove("hidden");
  $("btnToggleAll").disabled = false;
  $("btnRefresh").disabled = false;

  const platforms = Object.values(snapshot.platforms || {});
  const watching = platforms.filter((p) => p.state === "watching" && p.watch_session);
  $("stUsed").textContent = fmtBytes(snapshot.bandwidth.total.total_bytes);
  $("stSaved").textContent = fmtBytes(snapshot.bandwidth.total.saved_bytes);
  $("stWatching").textContent = String(watching.length);

  const btn = $("btnToggleAll");
  if (snapshot.any_running) {
    btn.textContent = "Tümünü Durdur";
    btn.className = "btn btn-danger";
  } else {
    btn.textContent = "Tümünü Başlat";
    btn.className = "btn btn-primary";
  }

  const matchedSubs = Number(snapshot.sub_rewards_matched_count || 0);
  const subCard = $("subAlertCard");
  if (matchedSubs > 0) {
    subCard.classList.remove("hidden");
    $("subAlertText").textContent = `💎 Oyunlarınızla eşleşen ${matchedSubs} abonelik/hediye abonelik ödülü var! Detaylar için paneli açın.`;
  } else {
    subCard.classList.add("hidden");
  }

  const listEl = $("watchingList");
  listEl.innerHTML = "";
  if (!watching.length) {
    const d = document.createElement("div");
    d.className = "muted";
    d.textContent = snapshot.any_running ? "Uygun canlı yayın bekleniyor..." : "Şu an izleme durdurulmuş.";
    listEl.appendChild(d);
  } else {
    for (const p of watching) {
      const ws = p.watch_session;
      const d = document.createElement("div");
      d.className = "w-item";
      d.textContent = `${p.display_name}: ${ws.channel.display_name} — ${ws.game_name || ws.channel.game_name || "Canlı"}`;
      listEl.appendChild(d);
    }
  }
}

async function init() {
  const sRes = await send({ type: "GET_SETTINGS" });
  settings = sRes.settings;
  $("chkAutoClaim").checked = !!settings.autoClaimInBrowser;
  $("chkLowQuality").checked = !!settings.lowQualityInBrowser;

  const tabs = await ext.tabs.query({ active: true, currentWindow: true });
  currentContext = detectContext(tabs[0]?.url);
  if (currentContext) {
    $("tabContextCard").classList.remove("hidden");
    $("ctxTitle").textContent = currentContext.channel ? `Kanal: ${currentContext.channel}` : `${currentContext.label} açık`;
    $("ctxBadge").textContent = currentContext.label;
    if (currentContext.channel) {
      $("btnPinCurrent").classList.remove("hidden");
      $("btnQueueCurrent").classList.remove("hidden");
    }
  }

  const res = await send({ type: "API_CALL", path: "/api/state" });
  if (res.ok) {
    snapshot = res.data;
    renderState();
  } else {
    $("connDot").className = "dot offline";
    $("statusMsg").textContent = `Sunucuya ulaşılamadı (${settings.serverUrl}). Uzak IP kullanıyorsanız Ayarlar → Kaydet ile host iznini onaylayın veya şifreyi kontrol edin.`;
  }
}

$("btnOpenPanel").addEventListener("click", () => {
  ext.tabs.create({ url: settings?.serverUrl || "http://127.0.0.1:8765" });
});

$("btnOptions").addEventListener("click", () => ext.runtime.openOptionsPage());

$("btnSyncCurrent").addEventListener("click", async () => {
  if (!currentContext) return;
  $("btnSyncCurrent").disabled = true;
  showMsg(`${currentContext.label} oturumu aktarılıyor...`);
  const res = await send({ type: "SYNC_COOKIES", platform: currentContext.platform });
  $("btnSyncCurrent").disabled = false;
  if (res.ok) {
    showMsg(`${currentContext.label} bağlandı: ${res.data.account?.username || "OK"}`, "ok");
    const st = await send({ type: "API_CALL", path: "/api/state" });
    if (st.ok) { snapshot = st.data; renderState(); }
  } else {
    showMsg(res.error || "Aktarım başarısız.", "err");
  }
});

$("btnPinCurrent").addEventListener("click", async () => {
  if (!currentContext?.channel) return;
  const res = await send({
    type: "API_CALL",
    method: "POST",
    path: `/api/miner/${currentContext.platform}/watch`,
    body: { channel_login: currentContext.channel },
  });
  showMsg(res.ok ? `${currentContext.channel} izlemeye alındı!` : res.error, res.ok ? "ok" : "err");
});

$("btnQueueCurrent").addEventListener("click", async () => {
  if (!currentContext?.channel) return;
  const res = await send({
    type: "API_CALL",
    method: "POST",
    path: "/api/queue",
    body: { platform: currentContext.platform, target: currentContext.channel, target_minutes: 120 },
  });
  showMsg(res.ok ? `${currentContext.channel} kuyruğa eklendi!` : res.error, res.ok ? "ok" : "err");
});

$("btnToggleAll").addEventListener("click", async () => {
  const path = snapshot?.any_running ? "/api/miner/stop" : "/api/miner/start";
  const res = await send({ type: "API_CALL", method: "POST", path });
  if (!res.ok) {
    showMsg(res.error, "err");
    return;
  }
  const st = await send({ type: "API_CALL", path: "/api/state" });
  if (st.ok) { snapshot = st.data; renderState(); }
  await send({ type: "REFRESH_BADGE" });
});

$("btnRefresh").addEventListener("click", async () => {
  const st = await send({ type: "API_CALL", path: "/api/state" });
  if (st.ok) { snapshot = st.data; renderState(); showMsg("Durum yenilendi.", "ok"); }
  else showMsg(st.error, "err");
});

$("chkAutoClaim").addEventListener("change", (e) => {
  send({ type: "SAVE_SETTINGS", settings: { autoClaimInBrowser: e.target.checked } });
});
$("chkLowQuality").addEventListener("change", (e) => {
  send({ type: "SAVE_SETTINGS", settings: { lowQualityInBrowser: e.target.checked } });
});

init();
