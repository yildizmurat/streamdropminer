(() => {
  "use strict";

  const state = {
    snapshot: null,
    campaigns: [],
    logs: [],
    activeTab: "dashboard",
    filters: {
      platform: "all",
      status: "active",
      linkedOnly: false,
      search: "",
    },
    logFilters: {
      platform: "all",
      level: "all",
      search: "",
    },
    settingsLoaded: false,
    openPinBox: {},
    lastAccountsSig: "",
    lastFilterPlatSig: "",
    ws: null,
    wsTimer: null,
  };

  const TIER_LABELS = {
    full: "Tam Destek",
    drops_live: "Canlı [Drops]",
    watchlist: "Takip Listesi",
  };

  const TAB_TITLES = {
    dashboard: "Genel Bakış",
    campaigns: "Kampanyalar & Ödüller",
    priority: "Öncelik & Oyunlar",
    accounts: "Hesaplar",
    settings: "Ayarlar",
    logs: "Canlı Günlük",
  };

  const STATE_LABELS = {
    idle: "Hazır",
    authenticating: "Doğrulanıyor",
    fetching: "Taranıyor",
    watching: "İzleniyor",
    waiting: "Bekleniyor",
    claiming: "Alınıyor",
    auth_required: "Giriş Gerekli",
    error: "Hata",
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function safeUrl(val) {
    try {
      const u = new URL(String(val || ""));
      return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : "#";
    } catch {
      return "#";
    }
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(2)} MB`;
    return `${(n / 1024 ** 3).toFixed(2)} GB`;
  }

  function formatDuration(seconds) {
    const s = Math.max(0, Math.floor(Number(seconds || 0)));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (h > 0) return `${h} sa ${m} dk`;
    if (m > 0) return `${m} dk`;
    return `${s} sn`;
  }

  function formatTimeLeft(isoStr, status) {
    if (status === "expired") return "Süresi doldu";
    if (!isoStr) return "";
    const diffMs = new Date(isoStr).getTime() - Date.now();
    if (Number.isNaN(diffMs)) return "";
    if (diffMs <= 0) return status === "upcoming" ? "Başlamak üzere" : "Süresi doldu";
    const mins = Math.floor(diffMs / 60000);
    const days = Math.floor(mins / 1440);
    const hrs = Math.floor((mins % 1440) / 60);
    const remM = mins % 60;
    const prefix = status === "upcoming" ? "Başlamasına " : "Bitmesine ";
    if (days > 0) return `${prefix}${days}g ${hrs}s`;
    if (hrs > 0) return `${prefix}${hrs}s ${remM}dk`;
    return `${prefix}${remM}dk`;
  }

  function formatClock(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("tr-TR", { hour12: false });
  }

  function toast(msg, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function platColor(key) {
    return state.snapshot?.platforms?.[key]?.accent_color || (key === "twitch" ? "#9146FF" : key === "kick" ? "#53FC18" : "#38BDF8");
  }

  function platBadge(key, label) {
    const col = platColor(key);
    return `<span class="platform-badge badge-dyn" style="--pc:${esc(col)}">${esc(label || key)}</span>`;
  }

  function splitList(raw) {
    return String(raw || "")
      .split(/[\n,;]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function showAuthOverlay(errMsg = "") {
    $("authOverlay").classList.remove("hidden");
    const errEl = $("panelLoginError");
    if (errMsg) {
      errEl.textContent = errMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
    setTimeout(() => $("panelPasswordInput")?.focus(), 50);
  }

  function hideAuthOverlay() {
    $("authOverlay").classList.add("hidden");
    $("panelLoginError").classList.add("hidden");
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) {
      if (res.status === 401 && data.panel_auth_required) {
        showAuthOverlay();
      }
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    return data;
  }

  function switchTab(tab) {
    if (!TAB_TITLES[tab]) return;
    state.activeTab = tab;
    $("pageTitle").textContent = TAB_TITLES[tab];
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tab}`);
    });
    if (tab === "campaigns") {
      loadCampaigns();
    } else if (tab === "settings") {
      populateSettingsForm(true);
    } else if (tab === "logs") {
      renderLogs();
    }
  }

  async function loadCampaigns() {
    try {
      const data = await api("/api/campaigns");
      state.campaigns = data.campaigns || [];
      renderCampaigns();
      renderDashboardPlatforms();
    } catch (err) {
      toast(`Kampanyalar alınamadı: ${err.message}`, "err");
    }
  }

  async function loadInitial() {
    try {
      const [snap, campData, logData] = await Promise.all([
        api("/api/state"),
        api("/api/campaigns"),
        api("/api/logs?limit=250"),
      ]);
      state.snapshot = snap;
      state.campaigns = campData.campaigns || [];
      state.logs = logData.logs || [];
      renderAll();
    } catch (err) {
      toast(`Sunucuya bağlanılamadı: ${err.message}`, "err");
    }
  }

  function renderAll() {
    if (!state.snapshot) return;
    renderHeaderAndSidebar();
    renderKpis();
    renderDashboardPlatforms();
    renderRecentClaims();
    renderRecentLogs();
    renderCampaigns();
    renderPriority();
    renderAccounts();
    populateSettingsForm(false);
    renderLogs();
  }

  function renderHeaderAndSidebar() {
    const snap = state.snapshot;
    const platforms = Object.values(snap.platforms || {});
    const totalActive = platforms.reduce((a, p) => a + (p.active_campaigns_count || 0), 0);
    $("navActiveCampaigns").textContent = totalActive;

    const dots = platforms
      .map((p) => {
        const on = p.account.authenticated;
        const style = on ? `background:${esc(p.accent_color)};box-shadow:0 0 6px ${esc(p.accent_color)}` : "";
        return `<span class="mini-dot" style="${style}" title="${esc(p.display_name)}: ${on ? "Bağlı" : "Bağlı değil"}"></span>`;
      })
      .join("");
    $("navAccountDots").innerHTML = dots;

    $("remoteWarnBanner").classList.toggle("hidden", !(snap.is_remote_exposed && !snap.panel_auth_enabled));
    $("btnPanelLogout").classList.toggle("hidden", !snap.panel_auth_enabled);

    // Dinamik platform filtre butonlarını senkronize et
    const sig = platforms.map((p) => p.platform).join(",");
    if (sig !== state.lastFilterPlatSig) {
      state.lastFilterPlatSig = sig;
      $("filterPlatform").innerHTML =
        `<button class="pill ${state.filters.platform === "all" ? "active" : ""}" data-val="all">Tümü</button>` +
        platforms
          .map((p) => `<button class="pill ${state.filters.platform === p.platform ? "active" : ""}" data-val="${esc(p.platform)}">${esc(p.display_name)}</button>`)
          .join("");
      const curLogPlat = $("logFilterPlatform").value || "all";
      $("logFilterPlatform").innerHTML =
        `<option value="all">Tüm Platformlar</option>` +
        platforms.map((p) => `<option value="${esc(p.platform)}">${esc(p.display_name)}</option>`).join("") +
        `<option value="system">Sistem</option>`;
      $("logFilterPlatform").value = curLogPlat;
    }

    const encPill = $("encryptionPill");
    if (snap.sessions_encrypted) {
      encPill.textContent = "Oturumlar: DPAPI Şifreli";
    } else {
      encPill.textContent = "Oturumlar: Yerel Depo";
    }

    const btnAll = $("btnToggleAll");
    if (snap.any_running) {
      btnAll.textContent = "Tümünü Durdur";
      btnAll.className = "btn btn-danger";
    } else {
      btnAll.textContent = "Tümünü Başlat";
      btnAll.className = "btn btn-primary";
    }
  }

  function renderKpis() {
    const snap = state.snapshot;
    const platforms = Object.values(snap.platforms || {});
    const watching = platforms.filter((p) => p.state === "watching");
    $("kpiWatching").textContent = `${watching.length} / ${platforms.length}`;
    $("kpiWatchingSub").textContent = watching.length
      ? watching.map((p) => `${p.display_name}: ${p.watch_session?.channel?.display_name || "-"}`).join(" • ")
      : "Şu an izlenen yayın yok";

    const ready = platforms.reduce((a, p) => a + (p.ready_rewards_count || 0), 0);
    const claimedTotal = (snap.claimed_history || []).length;
    $("kpiRewards").textContent = `${ready} / ${claimedTotal}`;
    $("kpiRewardsSub").textContent = snap.config.auto_claim ? "Otomatik ödül alımı açık" : "Otomatik ödül alımı kapalı";

    const bw = snap.bandwidth.total;
    $("kpiUsedBytes").textContent = formatBytes(bw.total_bytes);
    $("kpiRequestsSub").textContent = `${bw.requests_count} istek • ${bw.head_requests_count} HEAD • ${bw.ws_messages_count} WS`;

    $("kpiSavedBytes").textContent = formatBytes(bw.saved_bytes);
    const pct = bw.watch_seconds > 0 ? `%${bw.saved_percent} tasarruf • ${formatDuration(bw.watch_seconds)} izleme` : `Referans: ${snap.config.reference_bitrate_mbps} Mbps`;
    $("kpiSavedSub").textContent = pct;
  }

  function findActiveReward(campaignId, rewardId) {
    if (!campaignId) return null;
    const camp = state.campaigns.find((c) => c.id === campaignId);
    if (!camp) return null;
    if (rewardId) {
      const exact = camp.rewards.find((r) => r.id === rewardId);
      if (exact) return exact;
    }
    return camp.rewards.find((r) => !r.is_claimed && r.required_minutes > 0) || null;
  }

  function renderDashboardPlatforms() {
    const snap = state.snapshot;
    if (!snap) return;
    if (document.activeElement && String(document.activeElement.id || "").startsWith("pinInput-")) {
      return;
    }
    const html = Object.values(snap.platforms).map((p) => {
      const acc = p.account;
      const ws = p.watch_session;
      const platBw = snap.bandwidth.platforms[p.platform];
      const stateLabel = STATE_LABELS[p.state] || p.state;
      const fillStyle = `background:${esc(p.accent_color)}`;
      const tierLabel = TIER_LABELS[p.tier] || p.tier || "";

      let bodyHtml = "";
      if (ws) {
        const reward = findActiveReward(ws.campaign_id, ws.active_reward_id);
        const pct = reward ? reward.progress_percent : 0;
        const progText = reward
          ? `${reward.current_minutes} / ${reward.required_minutes} dk (%${pct})`
          : "İlerleme takip ediliyor";
        const blockedInfo = ws.blocked_media_requests > 0 ? `<span>🛡 ${ws.blocked_media_requests} medya parçası engellendi</span>` : "";
        bodyHtml = `
          <div class="watch-box">
            <div class="watch-top">
              <span class="watch-game">${esc(ws.game_name || ws.channel.game_name || "Canlı Yayın")}</span>
              <span class="watch-mode">${esc(ws.mode_label || p.watch_mode)}</span>
            </div>
            <div class="watch-meta">
              <span>Kanal: <a href="${esc(safeUrl(ws.channel.url))}" target="_blank" rel="noopener">${esc(ws.channel.display_name)}</a></span>
              <span>Sinyal: ${ws.heartbeats_sent}</span>
              ${ws.manual_override ? `<span>📌 Manuel <button class="btn-link" data-action="auto" data-plat="${esc(p.platform)}">(Otomatiğe dön)</button></span>` : ""}
              ${blockedInfo}
            </div>
            <div class="progress-wrap">
              <div class="progress-label">
                <span>${esc(reward?.name || ws.active_reward_name || ws.campaign_name || "Ödül")}</span>
                <span>${esc(progText)}</span>
              </div>
              <div class="progress-bar"><div class="progress-fill" style="width:${pct}%;${fillStyle}"></div></div>
            </div>
          </div>
        `;
      } else {
        bodyHtml = `
          <div class="watch-box">
            <div class="watch-top">
              <span class="watch-game">${esc(p.status_message)}</span>
              <span class="watch-mode">${esc(p.watch_mode)}</span>
            </div>
            <div class="watch-meta">
              <span>Aktif kampanya: ${p.active_campaigns_count}</span>
              <span>Alınmaya hazır: ${p.ready_rewards_count}</span>
              ${platBw ? `<span>Kullanılan: ${formatBytes(platBw.total_bytes)}</span>` : ""}
            </div>
          </div>
        `;
      }

      const errHtml = p.last_error ? `<div class="error-inline">${esc(p.last_error)}</div>` : "";
      const pinVisible = !!state.openPinBox[p.platform];
      const pinHtml = pinVisible
        ? `<div class="pin-form">
            <input type="text" class="input" id="pinInput-${esc(p.platform)}" placeholder="Kanal adı (örn. shroud)" />
            <button class="btn btn-primary btn-sm" data-action="pin-submit" data-plat="${esc(p.platform)}">İzle</button>
          </div>`
        : "";

      const startBtnCls = p.platform === "twitch" ? "btn-twitch" : p.platform === "kick" ? "btn-kick" : "btn-primary";
      const primaryBtn = !acc.authenticated
        ? `<button class="btn ${startBtnCls}" data-jump="accounts">Hesap Bağla</button>`
        : p.running
          ? `<button class="btn btn-danger" data-action="stop" data-plat="${esc(p.platform)}">Durdur</button>`
          : `<button class="btn ${startBtnCls}" data-action="start" data-plat="${esc(p.platform)}">Başlat</button>`;

      return `
        <div class="platform-card" style="--plat-color:${esc(p.accent_color)};${p.enabled ? "" : "opacity:0.55"}">
          <div class="platform-head">
            <div class="platform-title">
              ${platBadge(p.platform, p.display_name)}
              <strong>${acc.authenticated ? esc(acc.username) : "Bağlı değil"}</strong>
              ${tierLabel ? `<span class="status-chip" style="font-size:10.5px">${esc(tierLabel)}</span>` : ""}
            </div>
            <span class="status-chip status-${esc(p.state)}">${esc(stateLabel)}</span>
          </div>
          ${bodyHtml}
          ${errHtml}
          <div class="platform-actions">
            ${primaryBtn}
            <button class="btn btn-secondary" data-action="refresh" data-plat="${esc(p.platform)}">Yenile</button>
            ${acc.authenticated ? `<button class="btn btn-secondary" data-action="pin-toggle" data-plat="${esc(p.platform)}">Kanal Sabitle</button>` : ""}
          </div>
          ${pinHtml}
        </div>
      `;
    }).join("");
    $("platformCards").innerHTML = html;
  }

  function renderRecentClaims() {
    const items = state.snapshot?.claimed_history || [];
    if (!items.length) {
      $("recentClaims").innerHTML = `<div class="empty-muted">Henüz ödül alınmadı.</div>`;
      return;
    }
    $("recentClaims").innerHTML = items.slice(0, 10).map((it) => `
      <div class="claim-item">
        ${platBadge(it.platform, it.platform)}
        <div>
          <strong>${esc(it.reward_name)}</strong>
          <div class="claim-meta">${esc(it.game_name)} • ${esc(it.campaign_name)}</div>
        </div>
        <span class="claim-time">${esc(formatClock(it.claimed_at))}</span>
      </div>
    `).join("");
  }

  function logLineHtml(entry) {
    return `
      <div class="log-line">
        <span class="log-ts">${esc(formatClock(entry.timestamp))}</span>
        <span class="log-lvl lvl-${esc(entry.level)}">${esc(entry.level)}</span>
        ${platBadge(entry.platform, entry.platform)}
        <span>${esc(entry.message)}</span>
      </div>
    `;
  }

  function renderRecentLogs() {
    const tail = state.logs.slice(-10).reverse();
    if (!tail.length) {
      $("recentLogs").innerHTML = `<div class="empty-muted">Henüz kayıt yok.</div>`;
      return;
    }
    $("recentLogs").innerHTML = tail.map(logLineHtml).join("");
  }

  function renderLogs() {
    if (state.activeTab !== "logs") return;
    const { platform, level, search } = state.logFilters;
    const q = search.trim().toLowerCase();
    const filtered = state.logs.filter((e) => {
      if (platform !== "all" && e.platform !== platform) return false;
      if (level !== "all" && e.level !== level) return false;
      if (q && !e.message.toLowerCase().includes(q)) return false;
      return true;
    });
    const el = $("logTerminal");
    el.innerHTML = filtered.length ? filtered.map(logLineHtml).join("") : `<div class="empty-muted">Filtreye uyan kayıt yok.</div>`;
    if ($("logAutoScroll").checked) {
      el.scrollTop = el.scrollHeight;
    }
  }

  function renderCampaigns() {
    if (state.activeTab !== "campaigns") return;
    const f = state.filters;
    const q = f.search.trim().toLowerCase();
    const prioSet = new Set((state.snapshot?.config?.priority_games || []).map((g) => g.toLowerCase()));

    const list = state.campaigns.filter((c) => {
      if (f.platform !== "all" && c.platform !== f.platform) return false;
      if (f.status === "active" && !(c.status === "active" && !c.is_finished)) return false;
      if (f.status === "finished" && !c.is_finished) return false;
      if (f.status === "expired" && c.status !== "expired") return false;
      if (f.linkedOnly && !c.is_account_linked) return false;
      if (q && !(c.game_name.toLowerCase().includes(q) || c.name.toLowerCase().includes(q))) return false;
      return true;
    });

    if (!list.length) {
      $("campaignGrid").innerHTML = `<div class="empty-muted card">Seçili filtrelere uyan kampanya bulunamadı. Twitch kampanyalarını görmek için Hesaplar sekmesinden giriş yapın.</div>`;
      return;
    }

    $("campaignGrid").innerHTML = list.map((c) => {
      const col = platColor(c.platform);
      const isPrio = prioSet.has(c.game_name.toLowerCase());
      const thumb = c.image_url
        ? `<img class="camp-thumb" src="${esc(c.image_url)}" alt="" loading="lazy" onerror="this.style.display='none'" />`
        : `<div class="camp-thumb camp-thumb-fallback">${esc((c.game_name || "?")[0].toUpperCase())}</div>`;

      const scopeBadge = c.is_general
        ? `<span class="status-chip">Genel Kategori</span>`
        : `<span class="status-chip">${c.allowed_channel_logins.length} Özel Kanal</span>`;

      const unlinked = !c.is_account_linked
        ? `<div class="warn-banner">
            <span>Oyun hesabı bağlı değil</span>
            ${c.account_link_url ? `<a href="${esc(safeUrl(c.account_link_url))}" target="_blank" rel="noopener">Bağla ↗</a>` : ""}
          </div>`
        : "";

      const rewardsHtml = c.rewards.map((r) => {
        const img = r.image_url ? `<img class="reward-img" src="${esc(r.image_url)}" alt="" loading="lazy" />` : "";
        let right = "";
        if (r.is_claimed) {
          right = `<span class="status-chip status-watching">Alındı ✓</span>`;
        } else if (r.is_ready_to_claim) {
          right = `<button class="btn btn-success btn-sm" data-action="claim" data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}" data-rid="${esc(r.id)}">Al</button>`;
        }
        return `
          <div class="reward-row">
            ${img}
            <div class="reward-body">
              <div class="reward-name" title="${esc(r.name)}">${esc(r.name)}</div>
              <div class="reward-stat">${r.current_minutes} / ${r.required_minutes} dk (%${r.progress_percent})</div>
              <div class="progress-bar" style="height:5px;margin-top:3px"><div class="progress-fill" style="width:${r.progress_percent}%;background:${esc(col)}"></div></div>
            </div>
            ${right}
          </div>
        `;
      }).join("");

      const watchBtn = c.status === "active" && !c.is_finished
        ? `<button class="btn btn-primary btn-sm" data-action="watch-camp" data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}">İzle</button>`
        : "";

      return `
        <article class="campaign-card">
          <div class="camp-head">
            ${thumb}
            <div class="camp-info">
              <div class="camp-badges">
                ${platBadge(c.platform, c.platform)}
                ${scopeBadge}
                ${c.is_finished ? `<span class="status-chip status-watching">Tamamlandı</span>` : ""}
              </div>
              <div class="camp-game" title="${esc(c.game_name)}">${esc(c.game_name)}</div>
              <div class="camp-name" title="${esc(c.name)}">${esc(c.name)}</div>
              <div class="camp-time">${esc(formatTimeLeft(c.status === "upcoming" ? c.starts_at : c.ends_at, c.status))} • ${c.claimed_count}/${c.total_count} ödül</div>
            </div>
          </div>
          ${unlinked}
          <div class="reward-list">${rewardsHtml}</div>
          <div class="camp-footer">
            <button class="btn btn-secondary btn-sm" data-action="toggle-prio" data-game="${esc(c.game_name)}">${isPrio ? "★ Öncelikli" : "☆ Önceliğe Ekle"}</button>
            ${watchBtn}
          </div>
        </article>
      `;
    }).join("");
  }

  function renderPriority() {
    const cfg = state.snapshot?.config;
    if (!cfg) return;
    document.querySelectorAll('input[name="priority_mode"]').forEach((r) => {
      r.checked = r.value === cfg.priority_mode;
    });

    const games = state.snapshot.discovered_games || [];
    $("discoveredGamesList").innerHTML = games.map((g) => `<option value="${esc(g)}"></option>`).join("");

    const prio = cfg.priority_games || [];
    $("priorityList").innerHTML = prio.length
      ? prio.map((g, i) => `
          <div class="prio-item">
            <span class="prio-rank">#${i + 1}</span>
            <span class="prio-name">${esc(g)}</span>
            <button class="btn btn-secondary btn-sm" data-prio-move="${i}" data-dir="-1" ${i === 0 ? "disabled" : ""}>↑</button>
            <button class="btn btn-secondary btn-sm" data-prio-move="${i}" data-dir="1" ${i === prio.length - 1 ? "disabled" : ""}>↓</button>
            <button class="btn btn-danger-outline btn-sm" data-prio-del="${i}">×</button>
          </div>
        `).join("")
      : `<div class="empty-muted">Henüz öncelikli oyun eklenmedi.</div>`;

    const excl = cfg.excluded_games || [];
    $("excludedList").innerHTML = excl.length
      ? excl.map((g, i) => `
          <span class="chip">
            ${esc(g)}
            <button type="button" data-excl-del="${i}" title="Kaldır">×</button>
          </span>
        `).join("")
      : `<div class="empty-muted">Hariç tutulan oyun yok.</div>`;
  }

  function renderAccounts() {
    const snap = state.snapshot;
    if (!snap) return;
    const sig = JSON.stringify({
      browser: !!snap.browser_support_available,
      platforms: Object.fromEntries(
        Object.entries(snap.platforms || {}).map(([k, p]) => [
          k,
          {
            acc: p.account,
            login: !!p.login_in_progress,
          },
        ])
      ),
    });
    if (sig === state.lastAccountsSig) return;
    state.lastAccountsSig = sig;
    const browserOk = !!snap.browser_support_available;

    $("accountCards").innerHTML = Object.values(snap.platforms || {}).map((p) => {
      const acc = p.account;
      const spec = p.login_spec || {};
      const fields = spec.fields || [{ name: "token", label: "Token", placeholder: "Oturum belirteci" }];
      const steps = spec.steps || [];
      const btnCls = p.platform === "twitch" ? "btn-twitch" : p.platform === "kick" ? "btn-kick" : "btn-primary";
      const tierLabel = TIER_LABELS[p.tier] || p.tier || "";
      const statusHtml = acc.authenticated
        ? `<span class="status-chip status-watching">Bağlı: ${esc(acc.username)}</span>`
        : `<span class="status-chip">Bağlı değil</span>`;

      const browserBtnText = p.login_in_progress
        ? "Giriş penceresi açık..."
        : `${esc(p.display_name)} — Tarayıcı Penceresiyle Giriş Yap`;

      return `
        <div class="platform-card" style="--plat-color:${esc(p.accent_color)}">
          <div class="platform-head">
            <div class="platform-title">
              ${platBadge(p.platform, p.display_name)}
              ${tierLabel ? `<span class="status-chip" style="font-size:10.5px">${esc(tierLabel)}</span>` : ""}
            </div>
            ${statusHtml}
          </div>
          ${p.tagline ? `<div class="muted-text" style="margin:0;font-size:12px;">${esc(p.tagline)}</div>` : ""}
          ${acc.authenticated ? `<div class="watch-meta">
            ${acc.user_id ? `<span>Kullanıcı ID: <code>${esc(acc.user_id)}</code></span>` : ""}
            ${acc.client_id ? `<span>Client ID: <code>${esc(acc.client_id.slice(0, 10))}...</code></span>` : ""}
            <span>Son doğrulama: ${esc(formatClock(acc.last_verified_at))}</span>
          </div>` : ""}
          ${acc.error ? `<div class="error-inline">${esc(acc.error)}</div>` : ""}
          <div class="platform-actions">
            ${spec.supports_browser ? `<button class="btn ${btnCls}" data-auth-browser="${esc(p.platform)}" ${!browserOk || p.login_in_progress ? "disabled" : ""} title="${browserOk ? "" : "PyQt6-WebEngine yüklü değil (headless modda manuel giriş veya tarayıcı eklentisi kullanın)"}">${browserBtnText}</button>` : ""}
            ${acc.authenticated ? `
              <button class="btn btn-secondary" data-auth-validate="${esc(p.platform)}">Doğrula</button>
              <button class="btn btn-danger-outline" data-auth-logout="${esc(p.platform)}">Çıkış Yap</button>
            ` : ""}
          </div>
          <details class="manual-box">
            <summary>Token / Çerez ile Manuel Giriş</summary>
            ${steps.length ? `<ol class="help-steps">${steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}
            <form data-auth-form="${esc(p.platform)}" class="field-col">
              ${fields.map((f) => `
                <label>${esc(f.label)}</label>
                <input type="password" class="input" name="${esc(f.name)}" placeholder="${esc(f.placeholder || "")}" autocomplete="off" />
              `).join("")}
              <div><button type="submit" class="btn btn-primary btn-sm">Bağlan</button></div>
            </form>
          </details>
        </div>
      `;
    }).join("");
  }

  function populateSettingsForm(force) {
    const cfg = state.snapshot?.config;
    if (!cfg || (state.settingsLoaded && !force)) return;
    state.settingsLoaded = true;
    $("cfgSimultaneous").checked = !!cfg.simultaneous_mining;
    $("cfgAutoClaim").checked = !!cfg.auto_claim;
    $("cfgSkipUnlinked").checked = !!cfg.skip_unlinked_campaigns;
    $("cfgBadgesEmotes").checked = !!cfg.include_badges_emotes;
    $("cfgAutoStart").checked = !!cfg.auto_start_mining;
    $("cfgRefreshMin").value = cfg.refresh_interval_minutes;
    $("cfgProgressSec").value = cfg.progress_poll_seconds;
    $("cfgStallMin").value = cfg.stall_rotate_minutes;
    $("cfgTwitchMode").value = cfg.twitch_watch_mode;
    $("cfgTwitchInterval").value = cfg.twitch_watch_interval_seconds;
    $("cfgKickMode").value = cfg.kick_watch_mode;
    $("cfgKickBrowserMedia").value = cfg.kick_browser_media_mode;
    $("cfgKickInterval").value = cfg.kick_heartbeat_interval_seconds;
    $("cfgRefBitrate").value = String(Math.round(Number(cfg.reference_bitrate_mbps || 6)));
    $("cfgDesktopNotif").checked = !!cfg.desktop_notifications;
    $("cfgDiscordWebhook").value = cfg.discord_webhook_url || "";
    $("cfgSteamIds").value = (cfg.steam_watch_ids || []).join("\n");
    $("cfgYoutubeChannels").value = (cfg.youtube_watch_channels || []).join("\n");
    $("cfgSoopChannels").value = (cfg.soop_watch_channels || []).join(", ");

    const enabledMap = cfg.enabled_platforms || {};
    $("cfgEnabledPlatforms").innerHTML = Object.values(state.snapshot?.platforms || {}).map((p) => `
      <label class="chip" style="cursor:pointer;">
        <input type="checkbox" data-enable-plat="${esc(p.platform)}" ${enabledMap[p.platform] !== false ? "checked" : ""} />
        <span>${esc(p.display_name)}</span>
      </label>
    `).join("");
  }

  async function saveConfigPartial(patch, successMsg = "Ayarlar kaydedildi.") {
    try {
      const res = await api("/api/config", { method: "PUT", body: JSON.stringify(patch) });
      if (state.snapshot) state.snapshot.config = res.config;
      renderPriority();
      renderKpis();
      renderDashboardPlatforms();
      renderCampaigns();
      toast(successMsg, "ok");
    } catch (err) {
      toast(`Kaydedilemedi: ${err.message}`, "err");
    }
  }

  function disconnectWebSocket() {
    if (state.wsTimer) {
      clearTimeout(state.wsTimer);
      state.wsTimer = null;
    }
    if (state.ws) {
      const old = state.ws;
      state.ws = null;
      old.onclose = null;
      old.onerror = null;
      old.close();
    }
  }

  function connectWebSocket() {
    disconnectWebSocket();
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/events`);
    state.ws = ws;
    ws.onopen = () => {
      if (state.ws !== ws) return;
      $("wsStatus").className = "ws-pill online";
      $("wsStatusText").textContent = "Canlı";
    };
    ws.onmessage = (ev) => {
      if (state.ws !== ws) return;
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "state" && msg.state) {
        const prevRefresh = {};
        if (state.snapshot?.platforms) {
          for (const [k, v] of Object.entries(state.snapshot.platforms)) {
            prevRefresh[k] = v.last_refresh_at;
          }
        }
        state.snapshot = msg.state;
        const shouldReloadCampaigns = Object.entries(msg.state.platforms || {}).some(
          ([k, v]) => v.last_refresh_at && v.last_refresh_at !== prevRefresh[k]
        );
        renderHeaderAndSidebar();
        renderKpis();
        renderDashboardPlatforms();
        renderRecentClaims();
        renderAccounts();
        if (state.activeTab === "priority") renderPriority();
        if (shouldReloadCampaigns) loadCampaigns();
      } else if (msg.type === "log" && msg.entry) {
        state.logs.push(msg.entry);
        if (state.logs.length > 400) state.logs.shift();
        renderRecentLogs();
        renderLogs();
      }
    };
    ws.onclose = (ev) => {
      if (state.ws !== ws) return;
      state.ws = null;
      $("wsStatus").className = "ws-pill offline";
      if (ev.code === 4401) {
        $("wsStatusText").textContent = "Kilitli";
        showAuthOverlay();
        return;
      }
      $("wsStatusText").textContent = "Yeniden bağlanıyor...";
      state.wsTimer = setTimeout(connectWebSocket, 2500);
    };
    ws.onerror = () => ws.close();
  }

  // Olay dinleyicileri
  document.addEventListener("click", async (ev) => {
    const jump = ev.target.closest("[data-jump]");
    if (jump) {
      switchTab(jump.dataset.jump);
      return;
    }

    const nav = ev.target.closest(".nav-item[data-tab]");
    if (nav) {
      switchTab(nav.dataset.tab);
      return;
    }

    const actBtn = ev.target.closest("[data-action]");
    if (actBtn) {
      const action = actBtn.dataset.action;
      const plat = actBtn.dataset.plat;
      try {
        if (action === "start") {
          await api(`/api/miner/${plat}/start`, { method: "POST" });
          toast(`${plat} başlatıldı.`, "ok");
        } else if (action === "stop") {
          await api(`/api/miner/${plat}/stop`, { method: "POST" });
          toast(`${plat} durduruldu.`);
        } else if (action === "refresh") {
          actBtn.disabled = true;
          await api(`/api/miner/${plat}/refresh`, { method: "POST" });
          await loadCampaigns();
          toast(`${plat} kampanyaları güncellendi.`, "ok");
        } else if (action === "auto") {
          await api(`/api/miner/${plat}/auto`, { method: "POST" });
          toast("Otomatik seçime dönüldü.", "ok");
        } else if (action === "pin-toggle") {
          state.openPinBox[plat] = !state.openPinBox[plat];
          renderDashboardPlatforms();
        } else if (action === "pin-submit") {
          const inp = $(`pinInput-${plat}`);
          const login = (inp?.value || "").trim();
          if (!login) return;
          await api(`/api/miner/${plat}/watch`, { method: "POST", body: JSON.stringify({ channel_login: login }) });
          state.openPinBox[plat] = false;
          renderDashboardPlatforms();
          toast(`${login} sabitlendi.`, "ok");
        } else if (action === "watch-camp") {
          await api(`/api/miner/${plat}/watch`, { method: "POST", body: JSON.stringify({ campaign_id: actBtn.dataset.cid }) });
          toast("Kampanya izleme kuyruğuna alındı.", "ok");
          switchTab("dashboard");
        } else if (action === "claim") {
          actBtn.disabled = true;
          const r = await api("/api/rewards/claim", {
            method: "POST",
            body: JSON.stringify({ platform: plat, campaign_id: actBtn.dataset.cid, reward_id: actBtn.dataset.rid }),
          });
          toast(r.message || (r.ok ? "Ödül alındı!" : "Alınamadı."), r.ok ? "ok" : "err");
          await loadCampaigns();
        } else if (action === "toggle-prio") {
          const game = actBtn.dataset.game;
          const list = [...(state.snapshot?.config?.priority_games || [])];
          const idx = list.findIndex((g) => g.toLowerCase() === game.toLowerCase());
          if (idx >= 0) {
            list.splice(idx, 1);
            await saveConfigPartial({ priority_games: list }, `${game} öncelikten çıkarıldı.`);
          } else {
            list.push(game);
            await saveConfigPartial({ priority_games: list }, `${game} önceliğe eklendi.`);
          }
        }
      } catch (err) {
        toast(err.message, "err");
      } finally {
        actBtn.disabled = false;
      }
      return;
    }

    const authBrowser = ev.target.closest("[data-auth-browser]");
    if (authBrowser) {
      const plat = authBrowser.dataset.authBrowser;
      authBrowser.disabled = true;
      toast(`${plat} giriş penceresi açılıyor...`);
      try {
        const res = await api(`/api/auth/${plat}/browser`, { method: "POST" });
        toast(`${plat} girişi başarılı: ${res.account.username}`, "ok");
        await loadCampaigns();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        authBrowser.disabled = false;
      }
      return;
    }

    const authVal = ev.target.closest("[data-auth-validate]");
    if (authVal) {
      const plat = authVal.dataset.authValidate;
      try {
        const res = await api(`/api/auth/${plat}/validate`, { method: "POST" });
        toast(res.ok ? `${plat} oturumu geçerli (${res.account.username}).` : "Oturum geçersiz.", res.ok ? "ok" : "err");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const authOut = ev.target.closest("[data-auth-logout]");
    if (authOut) {
      const plat = authOut.dataset.authLogout;
      try {
        await api(`/api/auth/${plat}/logout`, { method: "POST" });
        await loadCampaigns();
        toast(`${plat} oturumu kapatıldı.`);
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const moveBtn = ev.target.closest("[data-prio-move]");
    if (moveBtn) {
      const idx = Number(moveBtn.dataset.prioMove);
      const dir = Number(moveBtn.dataset.dir);
      const list = [...(state.snapshot?.config?.priority_games || [])];
      const target = idx + dir;
      if (target >= 0 && target < list.length) {
        [list[idx], list[target]] = [list[target], list[idx]];
        await saveConfigPartial({ priority_games: list }, "Öncelik sırası güncellendi.");
      }
      return;
    }

    const delPrio = ev.target.closest("[data-prio-del]");
    if (delPrio) {
      const list = [...(state.snapshot?.config?.priority_games || [])];
      list.splice(Number(delPrio.dataset.prioDel), 1);
      await saveConfigPartial({ priority_games: list }, "Oyun öncelikten kaldırıldı.");
      return;
    }

    const delExcl = ev.target.closest("[data-excl-del]");
    if (delExcl) {
      const list = [...(state.snapshot?.config?.excluded_games || [])];
      list.splice(Number(delExcl.dataset.exclDel), 1);
      await saveConfigPartial({ excluded_games: list }, "Oyun hariç tutulanlardan kaldırıldı.");
      return;
    }

    const ytPreset = ev.target.closest("[data-yt-preset]");
    if (ytPreset) {
      const handle = ytPreset.dataset.ytPreset;
      const cur = splitList($("cfgYoutubeChannels").value);
      if (!cur.some((x) => x.toLowerCase() === handle.toLowerCase())) {
        cur.push(handle);
        $("cfgYoutubeChannels").value = cur.join("\n");
      }
    }
  });

  document.addEventListener("submit", async (ev) => {
    if (ev.target.id === "panelLoginForm") {
      ev.preventDefault();
      const pw = $("panelPasswordInput").value;
      try {
        await api("/api/panel-auth/login", { method: "POST", body: JSON.stringify({ password: pw }) });
        $("panelPasswordInput").value = "";
        hideAuthOverlay();
        await loadInitial();
        connectWebSocket();
      } catch (err) {
        showAuthOverlay(err.message || "Hatalı şifre.");
      }
      return;
    }

    const authForm = ev.target.closest("[data-auth-form]");
    if (authForm) {
      ev.preventDefault();
      const plat = authForm.dataset.authForm;
      const fd = new FormData(authForm);
      const payload = {};
      for (const [k, v] of fd.entries()) {
        payload[k] = String(v || "").trim();
      }
      try {
        const res = await api(`/api/auth/${plat}/token`, { method: "POST", body: JSON.stringify(payload) });
        authForm.reset();
        toast(`${plat} bağlantısı başarılı: ${res.account.username}`, "ok");
        await loadCampaigns();
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    if (ev.target.id === "formAddPriority") {
      ev.preventDefault();
      const val = $("inputAddPriority").value.trim();
      if (!val) return;
      const list = [...(state.snapshot?.config?.priority_games || [])];
      if (!list.some((g) => g.toLowerCase() === val.toLowerCase())) {
        list.push(val);
        await saveConfigPartial({ priority_games: list }, `${val} eklendi.`);
      }
      $("inputAddPriority").value = "";
      return;
    }

    if (ev.target.id === "formAddExcluded") {
      ev.preventDefault();
      const val = $("inputAddExcluded").value.trim();
      if (!val) return;
      const list = [...(state.snapshot?.config?.excluded_games || [])];
      if (!list.some((g) => g.toLowerCase() === val.toLowerCase())) {
        list.push(val);
        await saveConfigPartial({ excluded_games: list }, `${val} hariç tutuldu.`);
      }
      $("inputAddExcluded").value = "";
      return;
    }

    if (ev.target.id === "settingsForm") {
      ev.preventDefault();
      await saveConfigPartial({
        simultaneous_mining: $("cfgSimultaneous").checked,
        auto_claim: $("cfgAutoClaim").checked,
        skip_unlinked_campaigns: $("cfgSkipUnlinked").checked,
        include_badges_emotes: $("cfgBadgesEmotes").checked,
        auto_start_mining: $("cfgAutoStart").checked,
        refresh_interval_minutes: Number($("cfgRefreshMin").value),
        progress_poll_seconds: Number($("cfgProgressSec").value),
        stall_rotate_minutes: Number($("cfgStallMin").value),
        twitch_watch_mode: $("cfgTwitchMode").value,
        twitch_watch_interval_seconds: Number($("cfgTwitchInterval").value),
        kick_watch_mode: $("cfgKickMode").value,
        kick_browser_media_mode: $("cfgKickBrowserMedia").value,
        kick_heartbeat_interval_seconds: Number($("cfgKickInterval").value),
        reference_bitrate_mbps: Number($("cfgRefBitrate").value),
        desktop_notifications: $("cfgDesktopNotif").checked,
        discord_webhook_url: $("cfgDiscordWebhook").value.trim(),
        steam_watch_ids: splitList($("cfgSteamIds").value),
        youtube_watch_channels: splitList($("cfgYoutubeChannels").value),
        soop_watch_channels: splitList($("cfgSoopChannels").value),
        enabled_platforms: Object.fromEntries(
          Array.from(document.querySelectorAll("[data-enable-plat]")).map((el) => [el.dataset.enablePlat, el.checked])
        ),
      });
    }
  });

  $("btnToggleAll").addEventListener("click", async () => {
    try {
      if (state.snapshot?.any_running) {
        await api("/api/miner/stop", { method: "POST" });
        toast("Tüm madenciler durduruldu.");
      } else {
        const res = await api("/api/miner/start", { method: "POST" });
        const started = Object.entries(res.results || {}).filter(([, v]) => v === "baslatildi").map(([k]) => k);
        if (started.length) {
          toast(`Başlatıldı: ${started.join(", ")}`, "ok");
        } else {
          toast("Başlatılacak bağlı hesap bulunamadı. Önce Hesaplar sekmesinden giriş yapın.", "err");
          switchTab("accounts");
        }
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnRefreshAll").addEventListener("click", async () => {
    const platforms = Object.keys(state.snapshot?.platforms || {});
    for (const p of platforms) {
      const info = state.snapshot.platforms[p];
      if (info.account.authenticated || info.supports_public_campaigns) {
        await api(`/api/miner/${p}/refresh`, { method: "POST" }).catch(() => {});
      }
    }
    await loadCampaigns();
    toast("Kampanyalar yenilendi.", "ok");
  });

  $("filterPlatform").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".pill[data-val]");
    if (!btn) return;
    state.filters.platform = btn.dataset.val;
    $("filterPlatform").querySelectorAll(".pill").forEach((b) => b.classList.toggle("active", b === btn));
    renderCampaigns();
  });

  $("filterStatus").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".pill[data-val]");
    if (!btn) return;
    state.filters.status = btn.dataset.val;
    $("filterStatus").querySelectorAll(".pill").forEach((b) => b.classList.toggle("active", b === btn));
    renderCampaigns();
  });

  $("filterLinkedOnly").addEventListener("change", (ev) => {
    state.filters.linkedOnly = ev.target.checked;
    renderCampaigns();
  });

  $("filterSearch").addEventListener("input", (ev) => {
    state.filters.search = ev.target.value;
    renderCampaigns();
  });

  $("priorityModeGrid").addEventListener("change", (ev) => {
    if (ev.target.name === "priority_mode") {
      saveConfigPartial({ priority_mode: ev.target.value }, "Seçim modu güncellendi.");
    }
  });

  $("btnTestWebhook").addEventListener("click", async () => {
    try {
      await api("/api/config", {
        method: "PUT",
        body: JSON.stringify({
          discord_webhook_url: $("cfgDiscordWebhook").value.trim(),
          desktop_notifications: $("cfgDesktopNotif").checked,
        }),
      });
      await api("/api/notifications/test", { method: "POST" });
      toast("Test bildirimi gönderildi.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnResetStats").addEventListener("click", async () => {
    try {
      await api("/api/stats/reset", { method: "POST" });
      toast("Kota istatistikleri sıfırlandı.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("logFilterPlatform").addEventListener("change", (ev) => {
    state.logFilters.platform = ev.target.value;
    renderLogs();
  });
  $("logFilterLevel").addEventListener("change", (ev) => {
    state.logFilters.level = ev.target.value;
    renderLogs();
  });
  $("logSearch").addEventListener("input", (ev) => {
    state.logFilters.search = ev.target.value;
    renderLogs();
  });
  $("btnClearLogs").addEventListener("click", async () => {
    await api("/api/logs/clear", { method: "POST" }).catch(() => {});
    state.logs = [];
    renderLogs();
    renderRecentLogs();
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && ev.target && String(ev.target.id || "").startsWith("pinInput-")) {
      ev.preventDefault();
      const plat = ev.target.id.slice("pinInput-".length);
      const btn = document.querySelector(`[data-action="pin-submit"][data-plat="${plat}"]`);
      if (btn) btn.click();
    }
  });

  $("btnPanelLogout").addEventListener("click", async () => {
    disconnectWebSocket();
    await api("/api/panel-auth/logout", { method: "POST" }).catch(() => {});
    state.snapshot = null;
    state.campaigns = [];
    state.logs = [];
    state.lastAccountsSig = "";
    state.settingsLoaded = false;
    $("platformCards").innerHTML = "";
    $("campaignGrid").innerHTML = "";
    $("accountCards").innerHTML = "";
    $("logTerminal").innerHTML = "";
    showAuthOverlay();
  });

  // Periyodik kampanya ilerleme senkronizasyonu (izleme varken dakikaları taze tutar)
  setInterval(() => {
    if (state.snapshot?.any_running) {
      loadCampaigns();
    }
  }, 60000);

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  async function boot() {
    try {
      const auth = await api("/api/panel-auth/status");
      if (auth.enabled && !auth.authenticated) {
        showAuthOverlay();
        return;
      }
    } catch {
      // Devam et, loadInitial hatayı gösterir
    }
    await loadInitial();
    connectWebSocket();
  }

  boot();
})();
