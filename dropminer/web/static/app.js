(() => {
  "use strict";

  const i18n = window.SDM_I18N || {
    LANGUAGES: [{ code: "tr", label: "Türkçe" }],
    getLang: () => "tr",
    setLang: () => {},
    t: (k) => k,
    applyDom: () => {},
  };
  const t = (k, v) => i18n.t(k, v);

  const state = {
    snapshot: null,
    campaigns: [],
    channels: [],
    subRewardsAll: null,
    logs: [],
    activeTab: "dashboard",
    modalCampaign: null,
    filters: {
      platform: "all",
      status: "all",
      linkedOnly: false,
      search: "",
    },
    channelFilters: {
      platform: "all",
      search: "",
    },
    subFilters: {
      matchedOnly: false,
      showDismissed: false,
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
    themeSynced: false,
    langSynced: false,
    ws: null,
    wsTimer: null,
  };

  function applyTheme(theme) {
    const val = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", val);
    try {
      localStorage.setItem("sdm_theme", val);
    } catch {
      // ignore
    }
    const btn = $("btnThemeToggle");
    if (btn) btn.textContent = val === "light" ? "☾" : "☀";
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", val === "light" ? "#f1f5f9" : "#0b0e14");
  }

  const TIER_LABELS = {
    full: "Tam Destek",
    drops_live: "Canlı [Drops]",
    watchlist: "Takip Listesi",
  };

  const TAB_TITLE_KEYS = {
    dashboard: "title_dashboard",
    campaigns: "title_campaigns",
    queue: "title_queue",
    channels: "title_channels",
    subrewards: "title_subrewards",
    priority: "title_priority",
    accounts: "title_accounts",
    settings: "title_settings",
    logs: "title_logs",
  };

  function tabTitle(tab) {
    return TAB_TITLE_KEYS[tab] ? t(TAB_TITLE_KEYS[tab]) : tab;
  }

  function stateLabel(st) {
    const k = `state_${st}`;
    const v = t(k);
    return v === k ? st : v;
  }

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
    if (!TAB_TITLE_KEYS[tab]) return;
    state.activeTab = tab;
    $("pageTitle").textContent = tabTitle(tab);
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tab}`);
    });
    if (tab === "campaigns") {
      loadCampaigns();
    } else if (tab === "queue") {
      renderQueue();
    } else if (tab === "channels") {
      loadChannels();
    } else if (tab === "subrewards") {
      loadSubRewards();
    } else if (tab === "settings") {
      populateSettingsForm(true);
    } else if (tab === "logs") {
      renderLogs();
    }
  }

  async function loadChannels() {
    try {
      const data = await api("/api/channels");
      state.channels = data.channels || [];
      renderChannels();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadSubRewards() {
    try {
      const inc = state.subFilters.showDismissed ? "true" : "false";
      const data = await api(`/api/sub-rewards?include_dismissed=${inc}`);
      state.subRewardsAll = data.sub_rewards || [];
      renderSubRewards();
    } catch (err) {
      toast(err.message, "err");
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
    const cfg = state.snapshot.config || {};
    if (!state.themeSynced && cfg.theme) {
      state.themeSynced = true;
      applyTheme(cfg.theme);
    }
    if (!state.langSynced && cfg.language) {
      state.langSynced = true;
      i18n.setLang(cfg.language);
      $("langSelect").value = i18n.getLang();
      $("pageTitle").textContent = tabTitle(state.activeTab);
    }
    renderHeaderAndSidebar();
    renderKpis();
    renderDashboardPlatforms();
    renderRecentClaims();
    renderRecentLogs();
    renderCampaigns();
    renderQueue();
    renderChannels();
    renderSubRewards();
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

    const qList = snap.queue || [];
    const qPending = qList.filter((q) => q.status !== "finished" && q.status !== "stopped").length;
    $("navQueueCount").textContent = qPending;

    const totalCh = platforms.reduce((a, p) => a + (p.tracked_channels_count || 0), 0);
    $("navChannelsCount").textContent = totalCh;

    const matchedSubs = Number(snap.sub_rewards_matched_count || 0);
    const totalSubs = Number(snap.sub_rewards_count || 0);
    const subBadge = $("navSubRewardsCount");
    subBadge.textContent = matchedSubs > 0 ? matchedSubs : totalSubs;
    subBadge.classList.toggle("hidden", totalSubs === 0);

    const showBanner = !!snap.config?.remind_sub_rewards && matchedSubs > 0;
    const banner = $("subRewardBanner");
    banner.classList.toggle("hidden", !showBanner);
    if (showBanner) {
      $("subBannerDesc").textContent = t("sub_banner_desc", { count: matchedSubs });
    }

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
      const platOpts =
        `<option value="all">Tüm Platformlar</option>` +
        platforms.map((p) => `<option value="${esc(p.platform)}">${esc(p.display_name)}</option>`).join("");
      $("logFilterPlatform").innerHTML = platOpts + `<option value="system">Sistem</option>`;
      $("logFilterPlatform").value = curLogPlat;
      const curChPlat = $("channelsFilterPlat").value || "all";
      $("channelsFilterPlat").innerHTML = platOpts;
      $("channelsFilterPlat").value = curChPlat;
    }

    const encPill = $("encryptionPill");
    if (snap.sessions_encrypted) {
      encPill.textContent = "Oturumlar: DPAPI Şifreli";
    } else {
      encPill.textContent = "Oturumlar: Yerel Depo";
    }

    const btnAll = $("btnToggleAll");
    if (snap.any_running) {
      btnAll.textContent = t("btn_stop_all");
      btnAll.className = "btn btn-danger";
    } else {
      btnAll.textContent = t("btn_start_all");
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
      const sLabel = stateLabel(p.state);
      const fillStyle = `background:${esc(p.accent_color)}`;
      const tierLabel = TIER_LABELS[p.tier] || p.tier || "";
      const cpInfo = p.channel_points_claimed > 0 ? `<span>🪙 +${p.channel_points_claimed} puan bonusu</span>` : "";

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
              ${ws.manual_override ? `<span>📌 ${ws.queue_item_id ? "Kuyruk" : "Manuel"} <button class="btn-link" data-action="auto" data-plat="${esc(p.platform)}">(Otomatiğe dön)</button></span>` : ""}
              ${blockedInfo}
              ${cpInfo}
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
            <span class="status-chip status-${esc(p.state)}">${esc(sLabel)}</span>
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
    const subGames = new Set(
      (state.snapshot?.sub_rewards || []).map((s) => String(s.game_name || "").toLowerCase()).filter(Boolean)
    );

    const skipUnlinked = !!state.snapshot?.config?.skip_unlinked_campaigns;
    const isInactive = (c) => c.status !== "active" || c.is_finished || !c.is_account_linked;

    const baseList = state.campaigns.filter((c) => {
      if (f.platform !== "all" && c.platform !== f.platform) return false;
      if (f.linkedOnly && !c.is_account_linked) return false;
      if (q && !(c.game_name.toLowerCase().includes(q) || c.name.toLowerCase().includes(q))) return false;
      return true;
    });

    const counts = {
      all: baseList.length,
      active: baseList.filter((c) => c.status === "active" && !c.is_finished).length,
      unlinked: baseList.filter((c) => !c.is_account_linked && c.status !== "expired").length,
      upcoming: baseList.filter((c) => c.status === "upcoming").length,
      inactive: baseList.filter(isInactive).length,
      finished: baseList.filter((c) => c.is_finished && c.status !== "expired").length,
      expired: baseList.filter((c) => c.status === "expired").length,
    };
    const pillLabels = {
      all: "Hepsi",
      active: "Aktif",
      unlinked: "Bağlantı Gerekli",
      upcoming: "Yaklaşan",
      inactive: "Pasif / Diğer",
      finished: "Tamamlanan",
      expired: "Süresi Dolan",
    };
    $("filterStatus").querySelectorAll(".pill[data-val]").forEach((btn) => {
      const v = btn.dataset.val;
      if (pillLabels[v]) btn.textContent = `${pillLabels[v]} (${counts[v] ?? 0})`;
      btn.classList.toggle("active", v === f.status);
    });

    const list = baseList.filter((c) => {
      if (f.status === "active") return c.status === "active" && !c.is_finished;
      if (f.status === "unlinked") return !c.is_account_linked && c.status !== "expired";
      if (f.status === "upcoming") return c.status === "upcoming";
      if (f.status === "inactive") return isInactive(c);
      if (f.status === "finished") return c.is_finished && c.status !== "expired";
      if (f.status === "expired") return c.status === "expired";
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
            <span>🔗 Oyun hesabı bağlı değil${skipUnlinked ? " (madencilikte atlanıyor)" : ""}</span>
            ${c.account_link_url ? `<a href="${esc(safeUrl(c.account_link_url))}" target="_blank" rel="noopener">Bağla ↗</a>` : ""}
          </div>`
        : "";

      const rewardsHtml = c.rewards.length ? c.rewards.map((r) => {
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
      }).join("") : `<div class="empty-muted" style="padding:6px 0;font-size:12px;">Ödül detayları henüz yayınlanmadı.</div>`;

      const hasSubReward = subGames.has(c.game_name.toLowerCase());
      const watchBtn = c.status === "active" && !c.is_finished
        ? `<button class="btn btn-primary btn-sm" data-action="watch-camp" data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}">${esc(t("btn_watch"))}</button>`
        : "";
      const hasChannelList = (c.allowed_channels && c.allowed_channels.length > 0) || (c.allowed_channel_logins && c.allowed_channel_logins.length > 0);
      const chModalBtn = hasChannelList
        ? `<button class="btn btn-secondary btn-sm" data-action="camp-channels" data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}">☰ ${esc(t("btn_channels_modal"))}</button>`
        : "";

      const cardCls = [
        "campaign-card",
        !c.is_account_linked ? "camp-unlinked" : "",
        c.status === "upcoming" ? "camp-upcoming" : "",
        c.status === "expired" ? "camp-expired" : "",
      ].filter(Boolean).join(" ");
      const statusChip = c.status === "upcoming"
        ? `<span class="status-chip nav-badge-info">Yaklaşan</span>`
        : c.status === "expired"
          ? `<span class="status-chip">Süresi Dolan</span>`
          : c.is_finished
            ? `<span class="status-chip status-watching">Tamamlandı</span>`
            : "";

      return `
        <article class="${cardCls}">
          <div class="camp-head">
            ${thumb}
            <div class="camp-info">
              <div class="camp-badges">
                ${platBadge(c.platform, c.platform)}
                ${scopeBadge}
                ${!c.is_account_linked ? `<span class="status-chip nav-badge-warn">🔗 Bağlantı Gerekli</span>` : ""}
                ${hasSubReward ? `<button type="button" class="status-chip nav-badge-warn" data-jump="subrewards" style="border:none;cursor:pointer;" title="Bu oyun için abonelik ödülü de var">💎 Abonelik</button>` : ""}
                ${statusChip}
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
            ${chModalBtn}
            ${watchBtn}
          </div>
        </article>
      `;
    }).join("");
  }

  function renderQueue() {
    const snap = state.snapshot;
    if (!snap) return;
    const running = !!snap.queue_running;
    $("btnQueueStart").classList.toggle("hidden", running);
    $("btnQueueStop").classList.toggle("hidden", !running);
    const list = snap.queue || [];
    const tbody = $("queueBody");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-muted">${esc(t("queue_empty"))}</td></tr>`;
      return;
    }
    tbody.innerHTML = list.map((q, idx) => {
      const targetStr = q.target_minutes > 0 ? `${q.target_minutes} dk` : "∞";
      const av = q.avatar_url ? `<img class="channel-avatar" src="${esc(q.avatar_url)}" alt="" loading="lazy" />` : "";
      const stText = t(`q_${q.status}`);
      const isPaused = q.status === "paused" || q.status === "stopped";
      return `
        <tr>
          <td>${platBadge(q.platform, q.platform)}</td>
          <td>
            <div class="ch-cell">
              ${av}
              <div>
                <a href="${esc(safeUrl(q.url))}" target="_blank" rel="noopener"><strong>${esc(q.label || q.channel)}</strong></a>
                ${q.error ? `<div style="font-size:11px;color:var(--warn)">${esc(q.error)}</div>` : ""}
              </div>
            </div>
          </td>
          <td>
            <div>${q.elapsed_minutes} / ${targetStr}${q.target_minutes > 0 ? ` (%${q.progress_percent})` : ""}</div>
            ${q.target_minutes > 0 ? `<div class="progress-bar" style="height:5px;width:110px;margin-top:3px"><div class="progress-fill" style="width:${q.progress_percent}%;background:${esc(platColor(q.platform))}"></div></div>` : ""}
          </td>
          <td><span class="q-badge q-badge-${esc(q.status)}">${esc(stText)}</span></td>
          <td>
            <div class="row-actions">
              <button class="btn btn-primary btn-sm" data-q-action="${esc(q.id)}" data-act="start" title="Hemen başlat">▶</button>
              <button class="btn btn-secondary btn-sm" data-q-action="${esc(q.id)}" data-act="${isPaused ? "resume" : "pause"}" title="${isPaused ? "Devam et" : "Duraklat"}">${isPaused ? "⏯" : "⏸"}</button>
              <button class="btn btn-secondary btn-sm" data-q-action="${esc(q.id)}" data-act="stop" title="Durdur">■</button>
              <button class="btn btn-secondary btn-sm" data-q-action="${esc(q.id)}" data-act="reset" title="Sıfırla">↺</button>
              <button class="btn btn-secondary btn-sm" data-q-move="${esc(q.id)}" data-dir="-1" ${idx === 0 ? "disabled" : ""}>↑</button>
              <button class="btn btn-secondary btn-sm" data-q-move="${esc(q.id)}" data-dir="1" ${idx === list.length - 1 ? "disabled" : ""}>↓</button>
              <button class="btn btn-danger-outline btn-sm" data-q-del="${esc(q.id)}" title="Sil">×</button>
            </div>
          </td>
        </tr>
      `;
    }).join("");
  }

  function renderChannels() {
    if (state.activeTab !== "channels") return;
    const plat = state.channelFilters.platform;
    const q = state.channelFilters.search.trim().toLowerCase();
    const list = (state.channels || []).filter((c) => {
      if (plat !== "all" && c.platform !== plat) return false;
      if (q && !(String(c.display_name || "").toLowerCase().includes(q) || String(c.game_name || "").toLowerCase().includes(q) || String(c.login || "").toLowerCase().includes(q))) {
        return false;
      }
      return true;
    });
    const tbody = $("channelsBody");
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-muted">${esc(t("channels_empty"))}</td></tr>`;
      return;
    }
    tbody.innerHTML = list.slice(0, 150).map((c) => {
      const av = c.avatar_url ? `<img class="channel-avatar" src="${esc(c.avatar_url)}" alt="" loading="lazy" />` : "";
      return `
        <tr>
          <td>${platBadge(c.platform, c.platform)}</td>
          <td>
            <div class="ch-cell">
              ${av}
              <div>
                <a href="${esc(safeUrl(c.url))}" target="_blank" rel="noopener"><strong>${esc(c.display_name || c.login)}</strong></a>
                <div style="font-size:11px;color:var(--text-dim);max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(c.title)}">${esc(c.title)}</div>
              </div>
            </div>
          </td>
          <td>${esc(c.game_name || "-")}</td>
          <td>${Number(c.viewers || 0).toLocaleString("tr-TR")}</td>
          <td>${c.drops_enabled ? `<span class="status-chip status-watching">✓ Drops</span>` : `<span class="status-chip">-</span>`}</td>
          <td>
            <div class="row-actions">
              <button class="btn btn-primary btn-sm" data-ch-watch="${esc(c.login)}" data-plat="${esc(c.platform)}">${esc(t("btn_watch"))}</button>
              <button class="btn btn-secondary btn-sm" data-ch-queue="${esc(c.login)}" data-plat="${esc(c.platform)}" data-label="${esc(c.display_name || c.login)}">+ Kuyruk</button>
            </div>
          </td>
        </tr>
      `;
    }).join("");
  }

  function renderSubRewards() {
    if (state.activeTab !== "subrewards") return;
    const raw = state.subFilters.showDismissed ? (state.subRewardsAll || []) : (state.snapshot?.sub_rewards || []);
    const list = raw.filter((s) => !state.subFilters.matchedOnly || s.matches_user_game);
    const grid = $("subRewardsGrid");
    if (!list.length) {
      grid.innerHTML = `<div class="empty-muted card" style="grid-column:1/-1">${esc(t("sub_empty"))}</div>`;
      return;
    }
    grid.innerHTML = list.map((s) => {
      const thumb = s.image_url ? `<img class="sub-card-thumb" src="${esc(s.image_url)}" alt="" loading="lazy" />` : "";
      const link = safeUrl(s.external_url || s.about_url || "");
      const rewardsTxt = (s.reward_names || []).length ? `<div class="sub-card-meta"><strong>Ödüller:</strong> ${esc(s.reward_names.join(", "))}</div>` : "";
      return `
        <article class="sub-card ${s.matches_user_game ? "matched" : ""}" style="${s.dismissed ? "opacity:0.55" : ""}">
          <div class="sub-card-head">
            ${thumb}
            <div>
              <div class="camp-badges">
                ${platBadge(s.platform, s.platform)}
                <span class="status-chip nav-badge-warn">💎 ${esc(s.rule_label || "Abonelik")}</span>
                ${s.matches_user_game ? `<span class="status-chip status-watching">${esc(s.match_reason || "Eşleşti")}</span>` : ""}
              </div>
              <div style="font-weight:700;margin-top:4px;">${esc(s.game_name)}</div>
              <div style="font-size:13px;">${esc(s.name)}</div>
              <div class="sub-card-meta">${esc(formatTimeLeft(s.status === "upcoming" ? s.starts_at : s.ends_at, s.status))}</div>
            </div>
          </div>
          ${s.summary ? `<div class="sub-card-meta">${esc(s.summary)}</div>` : ""}
          ${rewardsTxt}
          <div class="sub-card-actions">
            ${link !== "#" ? `<a class="btn btn-primary btn-sm" href="${esc(link)}" target="_blank" rel="noopener">${esc(t("btn_open_link"))}</a>` : ""}
            ${!s.dismissed ? `<button class="btn btn-secondary btn-sm" data-sub-dismiss="${esc(s.id)}">${esc(t("btn_dismiss"))}</button>` : ""}
          </div>
        </article>
      `;
    }).join("");
  }

  function openChannelsModal(camp) {
    state.modalCampaign = camp;
    $("channelsModalTitle").textContent = `${camp.game_name} — ${camp.name}`;
    const defMin = camp.total_remaining_minutes > 0 ? camp.total_remaining_minutes : 120;
    $("modalQueueMinutes").value = defMin;
    const previews = (camp.allowed_channels && camp.allowed_channels.length)
      ? camp.allowed_channels
      : (camp.allowed_channel_logins || []).map((lg) => ({ login: lg, display_name: lg, avatar_url: null, url: camp.platform === "twitch" ? `https://www.twitch.tv/${lg}` : `https://kick.com/${lg}` }));
    $("channelsModalBody").innerHTML = previews.length
      ? previews.map((ch) => `
          <div class="modal-ch-row">
            <div class="ch-cell">
              ${ch.avatar_url ? `<img class="channel-avatar" src="${esc(ch.avatar_url)}" alt="" loading="lazy" />` : ""}
              <div>
                <a href="${esc(safeUrl(ch.url))}" target="_blank" rel="noopener"><strong>${esc(ch.display_name || ch.login)}</strong></a>
                <div style="font-size:11px;color:var(--text-dim)">@${esc(ch.login)}</div>
              </div>
            </div>
            <div class="row-actions">
              <button class="btn btn-secondary btn-sm" data-modal-watch-ch="${esc(ch.login)}">${esc(t("btn_watch"))}</button>
              <button class="btn btn-primary btn-sm" data-modal-add-ch="${esc(ch.login)}">+ Kuyruk</button>
            </div>
          </div>
        `).join("")
      : `<div class="empty-muted">Özel kanal listesi yok.</div>`;
    $("channelsModal").classList.remove("hidden");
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
          <details class="manual-box">
            <summary>${esc(t("import_browser"))} / ${esc(t("import_cookies_txt"))}</summary>
            <div class="import-row">
              <select class="input input-sm" id="browserSel-${esc(p.platform)}" style="width:120px">
                <option value="auto">Otomatik</option>
                <option value="chrome">Chrome</option>
                <option value="edge">Edge</option>
                <option value="firefox">Firefox</option>
                <option value="brave">Brave</option>
                <option value="opera">Opera</option>
              </select>
              <button type="button" class="btn btn-secondary btn-sm" data-import-browser="${esc(p.platform)}">${esc(t("import_browser"))}</button>
            </div>
            <small style="display:block;margin:4px 0 8px;">Yerel tarayıcıdan çerez çekmek için isteğe bağlı <code>browser-cookie3</code> gerekir.</small>
            <form data-import-txt-form="${esc(p.platform)}" class="field-col">
              <label>Netscape <code>cookies.txt</code> veya JSON yapıştırın / dosya seçin:</label>
              <input type="file" accept=".txt,.json" data-import-file="${esc(p.platform)}" class="input input-sm" style="width:100%" />
              <textarea class="input" name="content" rows="3" placeholder="# Netscape HTTP Cookie File ... veya [{&quot;name&quot;:&quot;...&quot;,&quot;value&quot;:&quot;...&quot;}]"></textarea>
              <div><button type="submit" class="btn btn-primary btn-sm">İçe Aktar ve Bağlan</button></div>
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
    $("cfgAutoClaimPoints").checked = cfg.auto_claim_channel_points !== false;
    $("cfgPreempt").checked = cfg.preempt_higher_priority !== false;
    $("cfgAvailDropsCheck").checked = !!cfg.available_drops_check;
    $("cfgOnlineDelay").value = cfg.online_delay_seconds ?? 120;
    $("cfgConnQuality").value = cfg.connection_quality ?? 1;
    $("cfgBroadcasterLangs").value = (cfg.broadcaster_languages || []).join(", ");
    $("cfgRefreshMin").value = cfg.refresh_interval_minutes;
    $("cfgProgressSec").value = cfg.progress_poll_seconds;
    $("cfgStallMin").value = cfg.stall_rotate_minutes;
    $("cfgTwitchMode").value = cfg.twitch_watch_mode;
    $("cfgTwitchInterval").value = cfg.twitch_watch_interval_seconds;
    $("cfgKickMode").value = cfg.kick_watch_mode;
    $("cfgKickDropScope").value = cfg.kick_drop_scope || "all";
    $("cfgKickBrowserMedia").value = cfg.kick_browser_media_mode;
    $("cfgKickEnforceMute").checked = cfg.kick_browser_enforce_mute !== false;
    $("cfgKickHidePlayer").checked = cfg.kick_browser_hide_player !== false;
    $("cfgKickMiniPlayer").checked = !!cfg.kick_browser_mini_player;
    $("cfgKickPersistentProfile").checked = cfg.kick_browser_persistent_profile !== false;
    $("cfgKickInterval").value = cfg.kick_heartbeat_interval_seconds;
    $("cfgRefBitrate").value = String(Math.round(Number(cfg.reference_bitrate_mbps || 6)));
    $("cfgDesktopNotif").checked = !!cfg.desktop_notifications;
    $("cfgDiscordWebhook").value = cfg.discord_webhook_url || "";
    $("cfgTelegramToken").value = cfg.telegram_bot_token || "";
    $("cfgTelegramChat").value = cfg.telegram_chat_id || "";
    $("cfgRemindSubRewards").checked = cfg.remind_sub_rewards !== false;
    $("cfgRemindSubAll").checked = !!cfg.remind_sub_rewards_all_games;
    $("cfgAutostartOs").checked = !!cfg.autostart_os;
    $("cfgAutostartTray").checked = !!cfg.autostart_tray;
    $("cfgProxyUrl").value = cfg.proxy_url || "";
    $("cfgLogLevel").value = cfg.log_level || "INFO";
    $("cfgLogToFile").checked = !!cfg.log_to_file;
    $("cfgSteamIds").value = (cfg.steam_watch_ids || []).join("\n");
    $("cfgYoutubeChannels").value = (cfg.youtube_watch_channels || []).join("\n");
    $("cfgSoopChannels").value = (cfg.soop_watch_channels || []).join(", ");
    $("cfgVkvideoChannels").value = (cfg.vkvideo_watch_channels || []).join(", ");
    $("cfgBilibiliRooms").value = (cfg.bilibili_watch_rooms || []).join(", ");
    $("cfgDouyuRooms").value = (cfg.douyu_watch_rooms || []).join(", ");
    $("cfgFacebookChannels").value = (cfg.facebook_watch_channels || []).join(", ");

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
        renderQueue();
        renderSubRewards();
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
        } else if (action === "camp-channels") {
          const camp = state.campaigns.find((c) => c.platform === plat && c.id === actBtn.dataset.cid);
          if (camp) openChannelsModal(camp);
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
      return;
    }

    const impBrowser = ev.target.closest("[data-import-browser]");
    if (impBrowser) {
      const plat = impBrowser.dataset.importBrowser;
      const browser = $(`browserSel-${plat}`)?.value || "auto";
      impBrowser.disabled = true;
      try {
        const res = await api(`/api/auth/${plat}/import-browser`, { method: "POST", body: JSON.stringify({ browser }) });
        toast(`${plat} bağlandı: ${res.account.username}`, "ok");
        await loadCampaigns();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        impBrowser.disabled = false;
      }
      return;
    }

    const qAct = ev.target.closest("[data-q-action]");
    if (qAct) {
      try {
        await api(`/api/queue/${qAct.dataset.qAction}/action`, { method: "POST", body: JSON.stringify({ action: qAct.dataset.act }) });
        toast("Kuyruk güncellendi.", "ok");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const qMove = ev.target.closest("[data-q-move]");
    if (qMove) {
      await api(`/api/queue/${qMove.dataset.qMove}/move`, { method: "POST", body: JSON.stringify({ direction: Number(qMove.dataset.dir) }) }).catch(() => {});
      return;
    }

    const qDel = ev.target.closest("[data-q-del]");
    if (qDel) {
      await api(`/api/queue/${qDel.dataset.qDel}`, { method: "DELETE" }).catch((e) => toast(e.message, "err"));
      return;
    }

    const chWatch = ev.target.closest("[data-ch-watch]");
    if (chWatch) {
      try {
        await api(`/api/miner/${chWatch.dataset.plat}/watch`, { method: "POST", body: JSON.stringify({ channel_login: chWatch.dataset.chWatch }) });
        toast(`${chWatch.dataset.chWatch} izlemeye alındı.`, "ok");
        switchTab("dashboard");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const chQueue = ev.target.closest("[data-ch-queue]");
    if (chQueue) {
      try {
        await api("/api/queue", {
          method: "POST",
          body: JSON.stringify({ platform: chQueue.dataset.plat, target: chQueue.dataset.chQueue, label: chQueue.dataset.label || "", target_minutes: 120 }),
        });
        toast(`${chQueue.dataset.chQueue} kuyruğa eklendi.`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const subDis = ev.target.closest("[data-sub-dismiss]");
    if (subDis) {
      try {
        await api(`/api/sub-rewards/${encodeURIComponent(subDis.dataset.subDismiss)}/dismiss`, { method: "POST" });
        toast("Hatırlatma gizlendi.");
        if (state.subFilters.showDismissed) await loadSubRewards();
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const mAdd = ev.target.closest("[data-modal-add-ch]");
    if (mAdd && state.modalCampaign) {
      try {
        await api("/api/queue/add-campaign", {
          method: "POST",
          body: JSON.stringify({
            platform: state.modalCampaign.platform,
            campaign_id: state.modalCampaign.id,
            channel_login: mAdd.dataset.modalAddCh,
            target_minutes: Number($("modalQueueMinutes").value || 0),
          }),
        });
        toast(`${mAdd.dataset.modalAddCh} kuyruğa eklendi.`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    const mWatch = ev.target.closest("[data-modal-watch-ch]");
    if (mWatch && state.modalCampaign) {
      try {
        await api(`/api/miner/${state.modalCampaign.platform}/watch`, {
          method: "POST",
          body: JSON.stringify({ campaign_id: state.modalCampaign.id, channel_login: mWatch.dataset.modalWatchCh }),
        });
        $("channelsModal").classList.add("hidden");
        toast(`${mWatch.dataset.modalWatchCh} izleniyor.`, "ok");
        switchTab("dashboard");
      } catch (err) {
        toast(err.message, "err");
      }
      return;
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

    const impTxtForm = ev.target.closest("[data-import-txt-form]");
    if (impTxtForm) {
      ev.preventDefault();
      const plat = impTxtForm.dataset.importTxtForm;
      const content = String(new FormData(impTxtForm).get("content") || "").trim();
      if (!content) {
        toast("Önce cookies.txt veya JSON içeriği yapıştırın.", "err");
        return;
      }
      try {
        const res = await api(`/api/auth/${plat}/import-cookies-txt`, { method: "POST", body: JSON.stringify({ content }) });
        impTxtForm.reset();
        toast(`${plat} bağlandı: ${res.account.username}`, "ok");
        await loadCampaigns();
      } catch (err) {
        toast(err.message, "err");
      }
      return;
    }

    if (ev.target.id === "formAddQueue") {
      ev.preventDefault();
      const target = $("queueTarget").value.trim();
      if (!target) return;
      try {
        await api("/api/queue", {
          method: "POST",
          body: JSON.stringify({
            platform: $("queuePlatform").value,
            target,
            target_minutes: Number($("queueMinutes").value || 0),
          }),
        });
        $("queueTarget").value = "";
        toast("Kuyruğa eklendi.", "ok");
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
        auto_claim_channel_points: $("cfgAutoClaimPoints").checked,
        preempt_higher_priority: $("cfgPreempt").checked,
        available_drops_check: $("cfgAvailDropsCheck").checked,
        online_delay_seconds: Number($("cfgOnlineDelay").value),
        connection_quality: Number($("cfgConnQuality").value),
        broadcaster_languages: splitList($("cfgBroadcasterLangs").value).map((x) => x.toUpperCase()),
        refresh_interval_minutes: Number($("cfgRefreshMin").value),
        progress_poll_seconds: Number($("cfgProgressSec").value),
        stall_rotate_minutes: Number($("cfgStallMin").value),
        twitch_watch_mode: $("cfgTwitchMode").value,
        twitch_watch_interval_seconds: Number($("cfgTwitchInterval").value),
        kick_watch_mode: $("cfgKickMode").value,
        kick_drop_scope: $("cfgKickDropScope").value,
        kick_browser_media_mode: $("cfgKickBrowserMedia").value,
        kick_browser_enforce_mute: $("cfgKickEnforceMute").checked,
        kick_browser_hide_player: $("cfgKickHidePlayer").checked,
        kick_browser_mini_player: $("cfgKickMiniPlayer").checked,
        kick_browser_persistent_profile: $("cfgKickPersistentProfile").checked,
        kick_heartbeat_interval_seconds: Number($("cfgKickInterval").value),
        reference_bitrate_mbps: Number($("cfgRefBitrate").value),
        desktop_notifications: $("cfgDesktopNotif").checked,
        discord_webhook_url: $("cfgDiscordWebhook").value.trim(),
        telegram_bot_token: $("cfgTelegramToken").value.trim(),
        telegram_chat_id: $("cfgTelegramChat").value.trim(),
        remind_sub_rewards: $("cfgRemindSubRewards").checked,
        remind_sub_rewards_all_games: $("cfgRemindSubAll").checked,
        autostart_os: $("cfgAutostartOs").checked,
        autostart_tray: $("cfgAutostartTray").checked,
        proxy_url: $("cfgProxyUrl").value.trim(),
        log_level: $("cfgLogLevel").value,
        log_to_file: $("cfgLogToFile").checked,
        steam_watch_ids: splitList($("cfgSteamIds").value),
        youtube_watch_channels: splitList($("cfgYoutubeChannels").value),
        soop_watch_channels: splitList($("cfgSoopChannels").value),
        vkvideo_watch_channels: splitList($("cfgVkvideoChannels").value),
        bilibili_watch_rooms: splitList($("cfgBilibiliRooms").value),
        douyu_watch_rooms: splitList($("cfgDouyuRooms").value),
        facebook_watch_channels: splitList($("cfgFacebookChannels").value),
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
          telegram_bot_token: $("cfgTelegramToken").value.trim(),
          telegram_chat_id: $("cfgTelegramChat").value.trim(),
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

  document.addEventListener("change", (ev) => {
    const fileInp = ev.target.closest?.("[data-import-file]");
    if (fileInp && fileInp.files && fileInp.files[0]) {
      const reader = new FileReader();
      reader.onload = () => {
        const form = fileInp.closest("form");
        const ta = form?.querySelector('textarea[name="content"]');
        if (ta) ta.value = String(reader.result || "");
      };
      reader.readAsText(fileInp.files[0]);
    }
  });

  $("btnThemeToggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
    const next = cur === "light" ? "dark" : "light";
    applyTheme(next);
    if (state.snapshot) saveConfigPartial({ theme: next }, next === "light" ? "Açık tema aktif." : "Koyu tema aktif.");
  });

  $("langSelect").addEventListener("change", (ev) => {
    const code = ev.target.value;
    i18n.setLang(code);
    $("pageTitle").textContent = tabTitle(state.activeTab);
    renderHeaderAndSidebar();
    renderDashboardPlatforms();
    renderQueue();
    renderSubRewards();
    state.lastAccountsSig = "";
    renderAccounts();
    if (state.snapshot) saveConfigPartial({ language: i18n.getLang() }, "Dil güncellendi.");
  });

  $("btnQueueStart").addEventListener("click", async () => {
    try {
      const res = await api("/api/queue/start", { method: "POST", body: JSON.stringify({}) });
      const ok = Object.values(res.results || {}).includes("baslatildi");
      toast(ok ? "Kuyruk başlatıldı." : "Başlatılacak bağlı hesap/öğe yok.", ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnQueueStop").addEventListener("click", async () => {
    await api("/api/queue/stop", { method: "POST", body: JSON.stringify({}) }).catch(() => {});
    toast("Kuyruk durduruldu.");
  });

  $("channelsFilterPlat").addEventListener("change", (ev) => {
    state.channelFilters.platform = ev.target.value;
    renderChannels();
  });
  $("channelsSearch").addEventListener("input", (ev) => {
    state.channelFilters.search = ev.target.value;
    renderChannels();
  });
  $("btnReloadChannels").addEventListener("click", () => loadChannels());

  $("subFilterMatchedOnly").addEventListener("change", (ev) => {
    state.subFilters.matchedOnly = ev.target.checked;
    renderSubRewards();
  });
  $("subFilterShowDismissed").addEventListener("change", (ev) => {
    state.subFilters.showDismissed = ev.target.checked;
    loadSubRewards();
  });
  $("btnResetSubRewards").addEventListener("click", async () => {
    await api("/api/sub-rewards/reset", { method: "POST" }).catch(() => {});
    toast("Gizlenen abonelik hatırlatmaları sıfırlandı.", "ok");
    await loadSubRewards();
  });

  $("btnCloseChannelsModal").addEventListener("click", () => $("channelsModal").classList.add("hidden"));
  $("channelsModal").addEventListener("click", (ev) => {
    if (ev.target === $("channelsModal")) $("channelsModal").classList.add("hidden");
  });
  $("btnModalAddAll").addEventListener("click", async () => {
    if (!state.modalCampaign) return;
    try {
      const res = await api("/api/queue/add-campaign", {
        method: "POST",
        body: JSON.stringify({
          platform: state.modalCampaign.platform,
          campaign_id: state.modalCampaign.id,
          target_minutes: Number($("modalQueueMinutes").value || 0),
        }),
      });
      toast(`${res.count} kanal kuyruğa eklendi.`, "ok");
      $("channelsModal").classList.add("hidden");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnDownloadDump").addEventListener("click", () => {
    window.open("/api/debug/dump", "_blank", "noopener");
  });

  $("btnPanelLogout").addEventListener("click", async () => {
    disconnectWebSocket();
    await api("/api/panel-auth/logout", { method: "POST" }).catch(() => {});
    state.snapshot = null;
    state.campaigns = [];
    state.channels = [];
    state.subRewardsAll = null;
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
    applyTheme(localStorage.getItem("sdm_theme") || "dark");
    const langSel = $("langSelect");
    langSel.innerHTML = i18n.LANGUAGES.map((l) => `<option value="${esc(l.code)}">${esc(l.label)}</option>`).join("");
    langSel.value = i18n.getLang();
    i18n.applyDom();
    $("pageTitle").textContent = tabTitle(state.activeTab);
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
