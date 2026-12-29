/* Sayfa görünümleri: her fonksiyon durumu (state) okuyup ilgili bölümü çizer. */
(() => {
  "use strict";

  const {
    t, $, esc, safeUrl, norm, icon, num, bytes, duration, toDate, minutesUntil, day, clock, ago, setHtml, setList, openModal, i18n,
  } = window.SDM;

  const MARKS = {
    twitch: "T", kick: "K", chzzk: "Z", soop: "S", vkvideo: "V", bilibili: "B", douyu: "D", steam: "St", youtube: "Y", facebook: "F",
  };
  const DISCOVER_PAGE = 24;

  const state = {
    snapshot: null,
    session: { enabled: false, remote: false }, // bu oturum şifreyle mi açıldı, internetten mi geliyor
    campaigns: [],
    channels: [],
    history: null,
    subRewardsAll: null,
    codes: null,
    points: null,
    logs: [],
    page: "home",
    view: "",
    dragging: false,
    pinOpen: "",
    upNextOpen: "",
    wizardStep: 1,
    focusAccount: "", // Hesaplar sayfasında bir kez öne getirilecek kart
    accountIps: {},
    steam: { data: null, search: "", onlyDrops: false, picked: new Set(), busy: false },
    checkup: { busy: false, result: null },
    modalCampaign: null,
    modalChannels: null,
    discover: { segment: "active", platform: "all", sort: "ending", search: "", hideAdded: false, linkedOnly: false, channelOnly: false, limit: DISCOVER_PAGE },
    games: { view: localStorage.getItem("sdm_games_view") === "list" ? "list" : "cards", list: "" },
    channelFilter: { platform: "all", search: "", liveOnly: false },
    subFilter: { matchedOnly: false, showDismissed: false },
    logFilter: { platform: "all", level: "all", search: "" },
  };

  // --- Ortak parçalar ---
  // Hesap anahtarı ek hesaplarda "twitch:2" biçimindedir; ilk hesap platform adını taşır
  const baseOf = (key) => String(key).split(":")[0];

  /** Tüm hesaplar; aynı platformunkiler yan yana. */
  function platforms() {
    const all = Object.values(state.snapshot?.platforms || {});
    const order = all.filter((p) => p.slot === 1).map((p) => p.platform);
    return all.sort((a, b) => order.indexOf(baseOf(a.platform)) - order.indexOf(baseOf(b.platform)) || a.slot - b.slot);
  }
  const basePlatforms = () => platforms().filter((p) => p.slot === 1);
  const platform = (key) => state.snapshot?.platforms?.[key];
  const platName = (key) => (platform(key) || platform(baseOf(key)))?.display_name || key;
  const accountName = (p) => p.account.username || p.display_name;
  const config = () => state.snapshot?.config || {};
  const accountSettings = (key) => ({ game_list: "", skipped_games: [], mode: "drops_points", campaign_order: [], points_channels: [], connection: "", proxy_url: "", ...config().account_settings?.[key] });

  const gameLists = () => config().game_lists || {};
  const activeList = () => (Object.hasOwn(gameLists(), state.games.list) ? state.games.list : "");
  const listGames = (name) => (name ? gameLists()[name] : config().priority_games) || [];

  function markColors(key) {
    const hex = (platform(key) || platform(baseOf(key)))?.accent_color || "#7c8798";
    const [r, g, b] = [1, 3, 5].map((i) => (parseInt(hex.slice(i, i + 2), 16) / 255) ** 2.2);
    const dark = 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.2; // koyu ve beyaz yazıdan zemine karşı daha okunaklısı
    return `--pc:${hex};--pt:${dark ? "#0b0e14" : "#fff"}`;
  }

  function mark(key) {
    const [name, slot] = String(key).split(":");
    return `<span class="mark" style="${esc(markColors(key))}" title="${esc(platName(key))}">${esc(MARKS[name] || name.slice(0, 1).toUpperCase())}${slot ? `<i>${esc(slot)}</i>` : ""}</span>`;
  }
  const dot = (key) => `<span class="dot" style="${esc(markColors(key))}" title="${esc(platName(key))}"></span>`;

  const img = (url) => (safeUrl(url) ? `<img src="${esc(safeUrl(url))}" alt="" loading="lazy" />` : "");
  const art = (url, name, badge = "") =>
    `<div class="art"><span aria-hidden="true">${esc((name || "?").slice(0, 1).toUpperCase())}</span>${img(url)}${badge ? `<b class="mono">${esc(badge)}</b>` : ""}</div>`;
  const thumb = (url) => `<span class="thumb">${img(url) || icon("box")}</span>`;

  const link = (url, label, cls = "") => {
    const href = safeUrl(url);
    return href ? `<a class="${cls}" href="${esc(href)}" target="_blank" rel="noopener">${esc(label)}</a>` : `<span class="${cls}">${esc(label)}</span>`;
  };

  const pill = (text, kind = "") => `<span class="pill ${kind ? `pill-${kind}` : ""}">${esc(text)}</span>`;
  const empty = (text, action = "") => `<div class="empty">${esc(text)}${action}</div>`;

  function segments(items, active, action) {
    return items
      .map(([key, label, count]) =>
        `<button type="button" data-fk="${esc(action)}-${esc(key)}" data-action="${esc(action)}" data-val="${esc(key)}" aria-pressed="${key === active}">${esc(label)}${count === undefined ? "" : ` <span class="mono">${num(count)}</span>`}</button>`)
      .join("");
  }

  const pills = (items, active, action) =>
    items
      .map(([key, html]) => `<button type="button" class="pill-btn" data-fk="${esc(action)}-${esc(key)}" data-action="${esc(action)}" data-val="${esc(key)}" aria-pressed="${key === active}">${html}</button>`)
      .join("");

  function setStatus(id, text, kind = "ok") {
    setHtml($(id), text ? `<span class="status status-${kind}">${esc(text)}</span>` : "");
  }

  const minutesText = (r) => (r.required_minutes > 0 ? t("minutes", { n: num(r.required_minutes) }) : "");

  function progressBar(reward) {
    const pct = reward.progress_percent || 0;
    const extra = reward.required_minutes > 0 ? Math.min(100 - pct, ((reward.extra_minutes || 0) / reward.required_minutes) * 100) : 0;
    return `<div class="bar" role="progressbar" aria-valuenow="${Math.round(pct)}" aria-valuemin="0" aria-valuemax="100" aria-label="${esc(reward.name)}"><i style="width:${pct}%"></i>${extra > 0 ? `<i class="est" style="width:${extra.toFixed(1)}%"></i>` : ""}</div>`;
  }

  function timeLeft(camp) {
    if (camp.status === "expired") return t("ended_on", { date: day(camp.ends_at) });
    if (camp.status === "upcoming") {
      const until = minutesUntil(camp.starts_at);
      return until === null ? "" : until <= 0 ? t("starting") : `${t("starts_in", { time: duration(until) })} · ${day(camp.starts_at)}`;
    }
    const left = minutesUntil(camp.ends_at);
    if (left === null) return "";
    return left <= 0 ? t("ended_on", { date: day(camp.ends_at) }) : t("left_ends", { time: duration(left), date: day(camp.ends_at) });
  }

  const cannotFinish = (camp) => {
    const left = minutesUntil(camp.ends_at);
    return camp.status === "active" && left !== null && camp.total_remaining_minutes > 0 && left < camp.total_remaining_minutes;
  };

  const findCampaign = (plat, id) => state.campaigns.find((c) => c.platform === plat && c.id === id);
  const isLive = (c) => c.status === "active" && !c.is_finished;

  /** Birden çok hesapta görünen kampanyayı tek kayda indirir; `rows` her hesabın kendi kaydıdır. */
  function mergeAccounts(campaigns) {
    const merged = new Map();
    for (const c of campaigns) {
      const id = `${baseOf(c.platform)}|${c.id}`;
      if (merged.has(id)) merged.get(id).rows.push(c);
      else merged.set(id, { ...c, rows: [c] });
    }
    return [...merged.values()];
  }

  /** Kampanyaları oyuna göre toplar; aynı oyunun farklı platformlardaki kampanyaları tek kartta görünür. */
  function groupByGame(campaigns) {
    const groups = new Map();
    for (const c of campaigns) {
      const key = norm(c.game_name);
      let g = groups.get(key);
      if (!g) {
        g = { key, name: c.game_name, image: null, platforms: new Set(), campaigns: [] };
        groups.set(key, g);
      }
      g.image = g.image || c.image_url;
      g.platforms.add(baseOf(c.platform));
      g.campaigns.push(c);
    }
    return groups;
  }

  const listed = (name) => new Set((config()[name] || []).map(norm));

  // --- Uyarılar ---
  const hasCodeLogin = (p) => (p.capabilities || []).includes("device_login");
  const codeButton = (p) => `<button type="button" class="btn ${p.account.authenticated ? "" : "btn-primary"} btn-sm" data-action="auth-code" data-plat="${esc(p.platform)}">${esc(t("code_login"))}</button>`;

  const onThisComputer = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  /** Masaüstü penceresi yalnızca program bu bilgisayardaysa işe yarar; başka cihazdan bağlanınca pencere panelin içinde açılır. */
  const desktopWindow = (p) => onThisComputer && !!state.snapshot.browser_support_available && !!p.login_spec?.supports_browser;

  function loginButton(p, label = "login_window") {
    if (!p.login_spec?.supports_browser) return "";
    const own = desktopWindow(p);
    if (!own && hasCodeLogin(p)) return ""; // bu platformda yalnızca kodla giriş geçerli
    const busy = own && p.login_in_progress;
    const action = own ? `data-action="auth-browser" title="${esc(t("attention_window_hint"))}"` : 'data-action="web-login"';
    return `<button type="button" class="btn btn-sm ${p.account.authenticated || hasCodeLogin(p) ? "" : "btn-primary"}" ${action} data-plat="${esc(p.platform)}" ${busy ? "disabled" : ""}>${esc(t(busy ? "attention_window_open" : label))}</button>`;
  }

  /** Kodla giriş kutusu: kullanıcı kodu kendi tarayıcısında onaylar. */
  function loginCode(p) {
    const c = p.login_code;
    if (!c) return "";
    return `
      <div class="note login-code" role="status">
        <div>${esc(t("code_hint", { name: p.display_name }))}</div>
        ${p.slot > 1 ? `<div class="warn-text">${esc(t("code_hint_other"))}</div>` : ""}
        <output class="mono">${esc(c.code)}</output>
        <div class="actions">
          ${link(c.url, t("code_open", { name: p.display_name }), "btn btn-primary btn-sm")}
          <button type="button" class="btn btn-sm" data-action="copy-code" data-val="${esc(c.code)}">${esc(t("code_copy"))}</button>
          <button type="button" class="btn btn-ghost btn-sm" data-action="auth-code-cancel" data-plat="${esc(p.platform)}">${esc(t("attention_cancel"))}</button>
          <span class="muted small">${esc(t("code_until", { time: clock(c.expires_at) }))}</span>
        </div>
      </div>`;
  }

  function attention(p) {
    if (p.login_code) return loginCode(p);
    const a = p.attention;
    if (!a) return p.last_error ? `<div class="note note-danger">${esc(p.last_error)}</div>` : "";
    const plat = esc(p.platform);
    const buttons = [];
    const retryCls = () => (canOpenWindow ? "btn-sm" : "btn-primary btn-sm");
    const canOpenWindow = a.kind === "challenge" && desktopWindow(p); // doğrulama çerezi yalnızca masaüstü penceresinden alınabilir
    if (a.kind === "auth") buttons.push(hasCodeLogin(p) ? codeButton(p) : loginButton(p, "attention_login_window"));
    else if (canOpenWindow) buttons.push(loginButton(p, "attention_verify_window"));
    if (a.kind === "challenge" && a.action_url) buttons.push(link(a.action_url, t("attention_open_site"), "btn btn-sm"));
    if (a.kind === "auth") buttons.push(`<a class="btn btn-sm" href="#/settings/accounts">${esc(t("attention_login"))}</a>`);
    if (a.kind === "challenge" || a.kind === "connection") {
      if (a.mining_paused) {
        buttons.push(`<button type="button" class="btn ${retryCls()}" data-action="resume" data-plat="${plat}">${esc(t(a.kind === "challenge" ? "attention_resume" : "attention_retry"))}</button>`);
      } else if (!p.running) {
        buttons.push(`<button type="button" class="btn ${retryCls()}" data-action="refresh" data-plat="${plat}">${esc(t("attention_retry"))}</button>`);
      }
    }
    if (a.mining_paused && a.retry_at) {
      buttons.push(`<button type="button" class="btn btn-ghost btn-sm" data-action="stop" data-plat="${plat}">${esc(t("attention_cancel"))}</button>`);
    }
    return `
      <div class="note note-warn attention" role="status">
        <div><strong>${esc(t(`attention_${a.kind}`))}</strong> ${esc(a.message)}
          ${a.retry_at ? `<span class="muted">${esc(t("attention_retry_at"))}: <span class="mono">${esc(clock(a.retry_at))}</span></span>` : ""}</div>
        ${buttons.length ? `<div class="actions">${buttons.join("")}</div>` : ""}
      </div>`;
  }

  // --- Üst çubuk ---
  function renderShell() {
    const snap = state.snapshot;
    if (!snap) return;
    $("appVersion").textContent = `v${snap.version}`;
    $("btnPanelLogout").classList.toggle("hidden", !state.session.enabled);
    $("remoteWarnBanner").classList.toggle("hidden", !(snap.is_remote_exposed && !snap.panel_auth_enabled));
    const ready = platforms().reduce((a, p) => a + (p.ready_rewards_count || 0), 0);
    $("navReady").textContent = ready;
    $("navReady").classList.toggle("hidden", ready === 0);
    renderBell(ready);
  }

  function renderBell(ready) {
    const snap = state.snapshot;
    const items = platforms()
      .filter((p) => p.attention)
      .map((p) => `<a class="notice" href="#/home">${mark(p.platform)}<span><strong>${esc(t(`attention_${p.attention.kind}`))}</strong><small>${esc(p.display_name)} · ${esc(p.attention.message)}</small></span></a>`);
    if (ready > 0 && !config().auto_claim) {
      items.push(`<a class="notice" href="#/inventory/progress">${icon("box")}<span><strong>${esc(t("notice_ready", { n: ready }))}</strong><small>${esc(t("notice_ready_hint"))}</small></span></a>`);
    }
    const subs = Number(snap.sub_rewards_matched_count || 0);
    if (config().remind_sub_rewards && subs > 0) {
      items.push(`<a class="notice" href="#/inventory/subs">${icon("gem")}<span><strong>${esc(t("sub_banner_title"))}</strong><small>${esc(t("sub_banner_desc", { count: subs }))}</small></span></a>`);
    }
    $("bellCount").textContent = items.length;
    $("bellCount").classList.toggle("hidden", items.length === 0);
    setHtml($("bellPanel"), items.join("") || empty(t("no_notices")));
  }

  // --- Ana sayfa ---
  const accounts = () => platforms().filter((p) => p.enabled && p.account.authenticated);

  function renderHome() {
    const snap = state.snapshot;
    const accs = accounts();
    const watching = platforms().filter((p) => p.watch_session);
    const trouble = platforms().filter((p) => p.attention);
    const off = !config().watching_enabled;
    $("watchingOff").classList.toggle("hidden", !off);
    if (off) setStatus("homeStatus", t("status_watching_off"), "idle");
    else if (trouble.length) setStatus("homeStatus", t("status_attention", { n: trouble.length }), "warn");
    else if (watching.length) setStatus("homeStatus", t("status_mining", { n: watching.length, total: accs.length }));
    else if (snap.any_running) setStatus("homeStatus", t("status_waiting"), "idle");
    else setStatus("homeStatus", accs.length ? t("status_stopped") : t("status_no_account"), "idle");

    const btn = $("btnToggleAll");
    btn.className = `btn ${snap.any_running ? "" : "btn-primary"}`;
    btn.hidden = !off && !snap.any_running && !accs.length; // Hesap yokken başlatılacak bir şey yok
    setHtml(btn, off ? `${icon("play")}${esc(t("btn_watching_on"))}` : snap.any_running ? `${icon("stop")}${esc(t("btn_stop_all"))}` : `${icon("play")}${esc(t("btn_start_all"))}`);

    renderStats(accs, watching, trouble);
    $("miningCount").textContent = watching.length;
    setList($("miningCards"), watching.map((p) => [p.platform, miningCard(p)]), emptyMining(accs));
    renderAccountRows();
    renderUpNext();
    setHtml($("recentClaims"), (snap.claimed_history || []).slice(0, 6).map(claimRow).join("") || empty(t("no_claims")));
    renderRecentLogs();
  }

  function renderStats(accs, watching, trouble) {
    const snap = state.snapshot;
    const total = snap.bandwidth.total;
    const today = snap.today || {};
    const points = today.points_earned ? ` · ${t("points_today", { n: num(today.points_earned) })}` : "";
    const cell = (label, value, unit, sub) =>
      `<div class="stat"><span>${esc(label)}</span><p><b>${esc(value)}</b>${unit ? `<small>${esc(unit)}</small>` : ""}</p><span>${esc(sub)}</span></div>`;
    setHtml($("homeStats"), [
      cell(t("stat_watched"), duration((today.watch_seconds || 0) / 60), t("stat_today"), t("stat_total", { v: duration(total.watch_seconds / 60) }) + points),
      cell(t("stat_drops"), num(today.drops_claimed), t("stat_today"), t("stat_total", { v: `${num(snap.claimed_total)}${snap.claimed_total >= 200 ? "+" : ""}` })),
      cell(t("stat_data"), bytes(total.total_bytes), "", t("stat_saved", { v: bytes(total.saved_bytes) })),
      cell(t("stat_accounts"), num(watching.length), `/ ${num(accs.length)}`, trouble.length ? t("status_attention", { n: trouble.length }) : t("stat_healthy", { n: num(accs.length) })),
    ].join(""));
  }

  const emptyMining = (accs) => `<div class="panel">${accs.length
    ? empty(t(!config().watching_enabled ? "status_watching_off" : state.snapshot.any_running ? "empty_waiting" : "empty_stopped"))
    : empty(t("empty_no_account"), ` <a class="btn btn-primary btn-sm" href="#/settings/accounts">${esc(t("connect_account"))}</a>`)}</div>`;

  function sessionReward(p) {
    const ws = p.watch_session;
    const camp = ws.campaign_id ? findCampaign(p.platform, ws.campaign_id) : null;
    const reward = camp && (camp.rewards.find((r) => r.id === ws.active_reward_id) || camp.rewards.find((r) => !r.is_claimed && r.required_minutes > 0));
    return { camp, reward };
  }

  function rewardStrip(camp, activeId) {
    if (!camp || camp.rewards.length < 2) return "";
    return `<div class="strip">${camp.rewards.slice(0, 12).map((r) => `
      <span class="strip-item ${r.is_claimed ? "done" : ""} ${r.id === activeId ? "now" : ""}" title="${esc(r.name)} · ${esc(minutesText(r))}">${thumb(r.image_url)}${r.is_claimed ? icon("check") : ""}</span>`).join("")}</div>`;
  }

  function sessionControls(p) {
    const ws = p.watch_session;
    const plat = esc(p.platform);
    const pinOpen = state.pinOpen === p.platform;
    return `
      <div class="actions">
        ${ws?.manual_override ? `<button type="button" class="btn btn-sm" data-action="auto" data-plat="${plat}">${esc(t("btn_auto"))}</button>` : ""}
        <button type="button" class="btn btn-ghost btn-sm" data-fk="pin-${plat}" data-action="pin-toggle" data-plat="${plat}" aria-expanded="${pinOpen}">${icon("pin")}${esc(t("btn_pin"))}</button>
        ${p.running
          ? `<button type="button" class="btn btn-ghost btn-sm" data-action="stop" data-plat="${plat}">${icon("stop")}${esc(t("btn_stop"))}</button>`
          : `<button type="button" class="btn btn-sm" data-action="start" data-plat="${plat}">${icon("play")}${esc(t("btn_start"))}</button>`}
      </div>`;
  }

  const pinForm = (p) => state.pinOpen === p.platform
    ? `<form class="inline-form" data-form="pin" data-plat="${esc(p.platform)}">
        <input type="text" class="input" name="login" autocomplete="off" placeholder="${esc(t("pin_placeholder"))}" aria-label="${esc(t("pin_placeholder"))}" />
        <button type="submit" class="btn btn-primary btn-sm">${esc(t("btn_watch"))}</button>
      </form>`
    : "";

  function dailyFact(p) {
    const d = p.daily_reward;
    if (!d) return "";
    return d.status === "claimed" ? t("fact_daily_done") : t("fact_daily", { n: num(d.progress), total: num(d.threshold) });
  }

  /** Aynı yayında birlikte ilerleyen bütün ödüller; tek ödül varsa üstteki çubuk yeterlidir. */
  function togetherList(p) {
    const rows = state.snapshot.progress?.[p.platform]?.together || [];
    if (rows.length < 2) return "";
    return `
      <div class="together">
        <span class="label">${esc(t("together_title", { n: num(rows.length) }))}</span>
        <div class="together-list">${rows.slice(0, 8).map((r) => `
          <div class="together-item" title="${esc(r.campaign_name)}">${thumb(r.image_url)}
            <div class="mining-progress"><div class="mining-line"><span class="clip">${esc(r.name)}</span><span class="mono muted small">${r.extra_minutes ? "~" : ""}${num(r.current_minutes + r.extra_minutes)}/${num(r.required_minutes)}</span></div>${progressBar(r)}</div>
          </div>`).join("")}</div>
        ${rows.length > 8 ? `<span class="muted small">${esc(t("n_more", { n: rows.length - 8 }))}</span>` : ""}
      </div>`;
  }

  /** İkinci kanalda ilerleyen oyun; yalnızca "iki kanal birden" seçiliyken açılır. */
  function secondGame(p) {
    const side = state.snapshot.progress?.[p.platform]?.side;
    if (!side || !p.side_channel) return "";
    const r = side.reward;
    return `
      <div class="together">
        <span class="label">${esc(t("second_game", { game: side.game_name }))} · ${link(p.side_channel.url, p.side_channel.display_name || p.side_channel.login, "muted-link")}</span>
        <div class="together-item" title="${esc(side.campaign_name)}">${thumb(r.image_url)}
          <div class="mining-progress"><div class="mining-line"><span class="clip">${esc(r.name)}</span><span class="mono muted small">${num(r.current_minutes)}/${num(r.required_minutes)}</span></div>${progressBar(r)}</div>
        </div>
      </div>`;
  }

  function miningCard(p) {
    const ws = p.watch_session;
    const ch = ws.channel;
    const { camp, reward } = sessionReward(p);
    const game = ws.game_name || ch.game_name || t("live_stream");
    const minutes = reward ? reward.current_minutes + (reward.extra_minutes || 0) : 0;
    const left = reward ? Math.max(0, reward.required_minutes - minutes) : 0;
    const points = ws.purpose === "points";
    const tracked = (p.tier === "full" || camp?.reports_progress) && reward && !points;
    const more = camp ? camp.rewards.filter((r) => !r.is_claimed && r.required_minutes > 0 && r.id !== reward?.id).length : 0;
    const watched = Math.max(0, -(minutesUntil(ws.started_at) ?? 0));
    const facts = [
      more ? t("more_rewards", { n: more }) : "",
      ws.queue_item_id ? t("by_queue") : ws.manual_override ? t("by_pin") : "",
      p.multi_game ? t(`multi_game_${p.multi_game}`) : "",
      p.side_channel && !p.side_campaign_id ? t("fact_second_channel", { name: p.side_channel.display_name || p.side_channel.login }) : "",
      dailyFact(p),
      !tracked && camp?.watched_minutes ? t("fact_watched_today", { time: duration(camp.watched_minutes) }) : "",
      ch.viewers ? t("viewers", { n: num(ch.viewers) }) : "",
      ws.mode_label,
      p.video?.error ? t("video_failed") : p.video?.quality,
      ws.blocked_media_requests ? t("blocked_media", { n: num(ws.blocked_media_requests) }) : "",
    ].filter(Boolean);
    return `
      <article class="game-card" style="${esc(markColors(p.platform))}">
        ${art(camp?.image_url || ch.avatar_url, game)}
        <div class="card-body">
          <div class="title-row">
            <h3>${esc(game)}</h3>
            <span class="pill pill-ok pill-dot">${esc(t("state_watching"))}</span>
            <span class="muted clip">${esc(ws.campaign_name || "")}</span>
          </div>
          <div class="mining-row">
            <div class="who">${mark(p.platform)}<span class="clip">${esc(accountName(p))}</span></div>
            <div class="mining-progress">
              <div class="mining-line">
                <span class="clip"><strong>${esc(points ? t("watching_points") : reward?.name || ws.active_reward_name || t("watching_channel"))}</strong> · ${link(ch.url, ch.display_name, "muted-link")}</span>
                ${tracked ? `<span class="mono muted">${reward.extra_minutes ? "~" : ""}${num(minutes)}/${num(reward.required_minutes)}</span>` : ""}
              </div>
              ${tracked ? progressBar(reward) : `<div class="muted small">${esc(t(points ? "watching_points_hint" : "progress_on_site"))}</div>`}
            </div>
            <div class="time-left"><b class="mono">${esc(duration(tracked ? left : watched))}</b><small>${esc(t(tracked ? "left" : "watched"))}</small></div>
          </div>
          ${togetherList(p) || rewardStrip(camp, reward?.id)}
          ${secondGame(p)}
          ${attention(p)}
          ${pinForm(p)}
          <div class="card-foot"><span class="muted small">${facts.map(esc).join(" · ")}</span>${sessionControls(p)}</div>
        </div>
      </article>`;
  }

  function renderAccountRows() {
    const rest = platforms().filter((p) => p.enabled && !p.watch_session && (p.account.authenticated || p.attention));
    const missing = basePlatforms().filter((p) => p.enabled && !p.account.authenticated && !p.attention);
    const rows = rest.map((p) => `
      <div class="row account-row">
        <div class="who">${mark(p.platform)}<span class="clip">${esc(accountName(p))}</span></div>
        <div class="grow">
          <span class="${p.running ? "" : "muted"}">${esc(p.running ? p.status_message : p.paused_until ? t("paused_until", { time: clock(p.paused_until) }) : t(`state_${p.state}`))}</span>
          <span class="muted small">${[
            p.tier === "watchlist" ? "" : t("campaigns_n", { n: num(p.active_campaigns_count) }),
            p.ready_rewards_count ? t("notice_ready", { n: p.ready_rewards_count }) : "",
            dailyFact(p),
          ].filter(Boolean).map(esc).join(" · ")}</span>
          ${attention(p)}${pinForm(p)}
        </div>
        ${p.account.authenticated && !p.attention?.mining_paused ? sessionControls(p) : ""}
      </div>`);
    if (missing.length) {
      rows.push(`
        <div class="row account-row">
          <div class="marks">${missing.map((p) => mark(p.platform)).join("")}</div>
          <span class="grow muted">${esc(t("not_connected", { n: missing.length }))}</span>
          <a class="btn btn-sm" href="#/settings/accounts">${icon("plus")}${esc(t("connect_account"))}</a>
        </div>`);
    }
    $("accountRows").classList.toggle("hidden", rows.length === 0);
    setHtml($("accountRows"), rows.join(""));
  }

  const UP_NEXT_SHOWN = 5;

  function renderUpNext() {
    let total = 0;
    const blocks = Object.entries(state.snapshot.up_next || {}).map(([plat, rows]) => {
      const current = platform(plat)?.watch_session?.campaign_id;
      const items = rows
        .filter((row) => row.campaign_id !== current)
        .map((row) => {
          const camp = findCampaign(plat, row.campaign_id);
          return camp && { camp, reward: camp.rewards.find((r) => r.id === row.reward_id) || camp.rewards[0] };
        })
        .filter(Boolean);
      if (!items.length) return "";
      total += items.length;
      const open = state.upNextOpen === plat;
      const button = (action, label) => `<button type="button" class="btn btn-ghost btn-sm" data-fk="${action}-${esc(plat)}" data-action="${action}" data-plat="${esc(plat)}">${esc(label)}</button>`;
      return `
        <div class="upnext-account">${dot(plat)}<strong class="clip">${esc(accountName(platform(plat)))}</strong><span class="muted small">${esc(platName(plat))}</span></div>
        ${(open ? items : items.slice(0, UP_NEXT_SHOWN)).map(({ camp, reward }, i) => upNextItem(plat, camp, reward, i, items.length)).join("")}
        ${items.length > UP_NEXT_SHOWN || accountSettings(plat).campaign_order.length ? `<div class="upnext-foot">
          ${items.length > UP_NEXT_SHOWN ? button("up-next-all", open ? t("show_less") : t("n_more", { n: items.length - UP_NEXT_SHOWN })) : ""}
          ${accountSettings(plat).campaign_order.length ? button("up-next-reset", t("up_next_reset")) : ""}</div>` : ""}`;
    });
    $("upNextCount").textContent = total;
    setHtml($("upNext"), blocks.join("") || empty(t("up_next_empty")));
  }

  function upNextItem(plat, camp, reward, index, count) {
    const ends = minutesUntil(camp.ends_at);
    const ids = `data-plat="${esc(plat)}" data-cid="${esc(camp.id)}" data-game="${esc(camp.game_name)}"`;
    const button = (action, ico, label, extra = "", disabled = false) =>
      `<button type="button" class="icon-btn" data-fk="${esc(`${plat}-${camp.id}-${action}${extra}`)}" data-action="${action}" ${ids} ${extra} ${disabled ? "disabled" : ""} title="${esc(t(label))}" aria-label="${esc(camp.name)}: ${esc(t(label))}">${icon(ico)}</button>`;
    return `
      <div class="row upnext-item">
        <span class="mono muted">${index + 1}</span>
        <div class="grow">
          <strong class="clip">${esc(reward?.name || camp.name)}</strong>
          <span class="muted small clip">${esc(camp.game_name)} · ${esc(camp.name)}</span>
          <span class="muted small">${esc([reward && minutesText(reward), ends > 0 ? t("ends_in", { time: duration(ends) }) : ""].filter(Boolean).join(" · "))}${cannotFinish(camp) ? ` · <span class="warn-text">${esc(t("may_not_finish"))}</span>` : ""}</span>
          ${camp.channel_count ? `<span class="small ${camp.live_channels === 0 ? "warn-text" : "muted"}">${esc(camp.live_channels === 0 ? t("no_live_channel") : channelCount(camp))}</span>` : ""}
          <div class="icon-actions">
            ${button("up-next-move", "up", "move_up", 'data-dir="-1"', index === 0)}${button("up-next-move", "down", "move_down", 'data-dir="1"', index === count - 1)}
            ${index > 0 ? button("mine-next", "bolt", "mine_next") : ""}${button("watch-camp", "play", "watch_now")}${button("skip-game", "hide", "skip_game")}
          </div>
        </div>
      </div>`;
  }

  const claimRow = (r) => `
    <div class="row claim-row">
      ${mark(r.platform)}
      <div class="grow"><strong class="clip">${esc(r.reward_name)}</strong><span class="muted small clip">${esc(r.game_name)} · ${esc(r.campaign_name)}</span></div>
      <span class="mono muted small">${esc(minutesUntil(r.claimed_at) > -1440 ? clock(r.claimed_at) : day(r.claimed_at))}</span>
    </div>`;

  function renderFreshness() {
    const latest = platforms().map((p) => p.last_refresh_at).filter(Boolean).sort().pop();
    $("homeUpdated").textContent = latest ? t("scanned", { time: ago(latest) }) : "";
  }

  // --- Keşfet ---
  const SEGMENTS = {
    active: isLive,
    upcoming: (c) => c.status === "upcoming",
    finished: (c) => c.status === "active" && c.is_finished,
    expired: (c) => c.status === "expired",
  };

  const SORTS = {
    name: (a, b) => a.name.localeCompare(b.name, i18n.getLang()),
    newest: (a, b) => (b.newest || "").localeCompare(a.newest || ""),
    ending: (a, b) => (a.ending || "9999").localeCompare(b.ending || "9999"),
  };

  /** Platform süzgeci: 10 platformun hepsi görünür, listede karşılığı olmayanlar soluk kalır. */
  function platformPills(items, active, action) {
    const counts = new Map();
    for (const item of items) counts.set(baseOf(item.platform), (counts.get(baseOf(item.platform)) || 0) + 1);
    return pills([["all", esc(t("all"))], ...basePlatforms().map((p) => {
      const n = counts.get(p.platform) || 0;
      return [p.platform, `${dot(p.platform)}${esc(p.display_name)}${n ? `<b class="mono">${num(n)}</b>` : ""}`];
    })], active, action);
  }

  /** Seçilen platformdan hiç kampanya gelmediyse nedenini ve yapılacak işi söyler. */
  function platformEmpty(p) {
    const name = { name: p.display_name };
    const go = (view, label) => ` <a class="btn btn-primary btn-sm" href="#/settings/${view}">${esc(label)}</a>`;
    if (!p.enabled) return empty(t("plat_disabled", name), go("platforms", t("nav_set_platforms")));
    if (p.attention || p.login_code) return attention(p);
    if (!p.account.authenticated && !p.supports_public_campaigns) return empty(t("plat_needs_login", name), go("accounts", t("connect_account")));
    if (p.tier === "watchlist") return empty(t("plat_watchlist", name), go("platforms", t("nav_set_platforms")));
    return empty(t("plat_no_campaigns", name));
  }

  function renderDiscover() {
    const f = state.discover;
    const q = norm(f.search);
    const hidden = listed("excluded_games");
    const added = listed("priority_games");
    const visible = state.campaigns.filter((c) => !hidden.has(norm(c.game_name)));
    const count = (key) => mergeAccounts(visible.filter(SEGMENTS[key])).length;
    setHtml($("discoverSegments"), segments(
      ["active", "upcoming", "finished", "expired"].map((k) => [k, t(`seg_${k}`), count(k)]), f.segment, "discover-segment"));

    setHtml($("discoverPlatforms"), platformPills(mergeAccounts(visible.filter(SEGMENTS[f.segment])), f.platform, "discover-platform"));
    setHtml($("discoverSort"), pills(["ending", "newest", "name"].map((k) => [k, esc(t(`sort_${k}`))]), f.sort, "discover-sort"));

    const matches = visible.filter((c) => SEGMENTS[f.segment](c)
      && (f.platform === "all" || baseOf(c.platform) === f.platform)
      && (!f.linkedOnly || c.is_account_linked)
      && (!f.channelOnly || c.channel_count > 0)
      && !(f.hideAdded && added.has(norm(c.game_name)))
      && (!q || [c.game_name, c.name, ...c.rewards.map((r) => r.name)].some((s) => norm(s).includes(q))));
    const groups = [...groupByGame(mergeAccounts(matches)).values()];
    for (const g of groups) {
      g.newest = g.campaigns.map((c) => c.starts_at || "").sort().pop();
      g.ending = g.campaigns.map((c) => c.ends_at || "9999").sort()[0];
      g.campaigns.sort((a, b) => (a.ends_at || "9999").localeCompare(b.ends_at || "9999"));
    }
    groups.sort(SORTS[f.sort]);

    const games = groupByGame(visible.filter(isLive)).size;
    setStatus("discoverStatus", games ? t("games_with_drops", { n: num(games) }) : t("no_games_yet"), games ? "ok" : "idle");
    const noAccount = !accounts().length;
    const chosen = platform(f.platform);
    const silent = chosen && !state.campaigns.some((c) => baseOf(c.platform) === chosen.platform);
    setList($("discoverList"), groups.slice(0, f.limit).map((g) => [g.key, discoverCard(g, added)]),
      `<div class="panel">${silent ? platformEmpty(chosen) : empty(t(state.campaigns.length ? "discover_no_match" : "discover_empty"), noAccount ? ` <a class="btn btn-primary btn-sm" href="#/settings/accounts">${esc(t("connect_account"))}</a>` : "")}</div>`);
    $("discoverMore").classList.toggle("hidden", groups.length <= f.limit);
  }

  function discoverCard(g, added) {
    const isAdded = added.has(g.key);
    const game = esc(g.name);
    return `
      <article class="game-card">
        ${art(g.image, g.name)}
        <div class="card-body">
          <div class="title-row">
            <h3>${game}</h3>${[...g.platforms].map(dot).join("")}
            <div class="actions">
              <button type="button" class="btn btn-sm ${isAdded ? "btn-on" : ""}" data-fk="add-${game}" data-action="game-toggle" data-game="${game}" aria-pressed="${isAdded}">${isAdded ? icon("check") : icon("plus")}${esc(t(isAdded ? "added" : "add_to_games"))}</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="game-hide" data-game="${game}">${icon("hide")}${esc(t("btn_hide"))}</button>
            </div>
          </div>
          ${g.campaigns.map((c) => campaignBlock(c)).join("")}
        </div>
      </article>`;
  }

  function rewardItem(c, r) {
    const started = !r.is_claimed && r.current_minutes > 0;
    const side = r.is_claimed
      ? `<span class="ok-text">${icon("check")}</span>`
      : r.is_ready_to_claim && c.status !== "upcoming"
        ? `<button type="button" class="btn btn-primary btn-sm" data-action="claim" data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}" data-rid="${esc(r.id)}">${esc(t("btn_claim"))}</button>`
        : `<span class="mono muted small">${started ? `${num(r.current_minutes)}/${num(r.required_minutes)}` : esc(minutesText(r))}</span>`;
    return `<div class="reward ${r.is_claimed ? "done" : ""}" title="${esc(r.name)}">${thumb(r.image_url)}<div class="grow"><span class="clip">${esc(r.name)}</span>${started ? progressBar(r) : ""}</div>${side}</div>`;
  }

  /** Kampanyayı bir hesapta öne alan düğmeler; kampanya birden çok hesaptaysa hesap adıyla ayrılır. */
  function watchTools(c, named) {
    const ids = `data-plat="${esc(c.platform)}" data-cid="${esc(c.id)}"`;
    if (!named) {
      return `<button type="button" class="btn btn-ghost btn-sm" data-action="watch-camp" ${ids}>${icon("play")}${esc(t("watch_now"))}</button><button type="button" class="btn btn-ghost btn-sm" data-action="mine-next" ${ids}>${icon("bolt")}${esc(t("mine_next"))}</button>`;
    }
    const name = accountName(platform(c.platform));
    const button = (action, ico, label) => `<button type="button" class="icon-btn" data-action="${action}" ${ids} title="${esc(name)}: ${esc(t(label))}" aria-label="${esc(name)}: ${esc(t(label))}">${icon(ico)}</button>`;
    return `<span class="account-tools">${mark(c.platform)}<span class="small clip">${esc(name)}</span>${button("watch-camp", "play", "watch_now")}${button("mine-next", "bolt", "mine_next")}</span>`;
  }

  /** Kaç kanalın kampanyayı şu an verdiği biliniyorsa onu da yazar. */
  const channelCount = (c) => (c.live_channels == null || !isLive(c)
    ? t("n_channels", { n: num(c.channel_count) })
    : t("n_channels_live", { live: num(c.live_channels), n: num(c.channel_count) }));

  function campaignBlock(c) {
    const plat = esc(c.platform);
    const channels = c.channel_count || 0;
    const subs = (state.snapshot.sub_rewards || []).some((s) => norm(s.game_name) === norm(c.game_name));
    const skipped = !c.is_account_linked && config().skip_unlinked_campaigns;
    const minable = (c.rows || [c]).filter((r) => isLive(r) && r.total_remaining_minutes > 0 && platform(r.platform)?.account.authenticated);
    const tools = [
      ...minable.map((r) => watchTools(r, minable.length > 1)),
      channels ? `<button type="button" class="btn btn-ghost btn-sm" data-action="camp-channels" data-plat="${plat}" data-cid="${esc(c.id)}">${icon("radio")}${esc(channelCount(c))}</button>` : "",
      subs ? `<a class="btn btn-ghost btn-sm" href="#/inventory/subs">${icon("gem")}${esc(t("sub_reward"))}</a>` : "",
    ].join("");
    return `
      <div class="campaign">
        <div class="campaign-head">
          ${mark(c.rows?.length > 1 ? baseOf(c.platform) : c.platform)}<strong class="clip">${esc(c.name)}</strong>
          <span class="mono muted small campaign-time ${cannotFinish(c) ? "warn-text" : ""}" ${cannotFinish(c) ? `title="${esc(t("may_not_finish"))}"` : ""}>${esc(timeLeft(c))}</span>
        </div>
        ${c.is_account_linked || c.status === "expired" ? "" : `
          <div class="needs-link">${icon("alert")}<span>${esc(t(skipped ? "needs_link_skipped" : "needs_link"))}</span>${c.account_link_url ? link(c.account_link_url, t("link_account")) : ""}</div>`}
        ${channels && c.status !== "expired" ? `<div class="channel-only small muted">${icon("radio")}<span>${esc(t("channel_only_note"))}${isLive(c) && c.live_channels === 0 ? ` <span class="warn-text">${esc(t("no_live_channel"))}</span>` : ""}</span></div>` : ""}
        <div class="rewards">${c.rewards.map((r) => rewardItem(c, r)).join("") || `<span class="muted small">${esc(t("rewards_unknown"))}</span>`}</div>
        ${tools ? `<div class="campaign-tools">${tools}</div>` : ""}
      </div>`;
  }

  // --- Oyunlar ---
  function renderGames() {
    const cfg = config();
    const list = activeList();
    const games = listGames(list);
    const view = state.games.view;
    const latest = platforms().map((p) => p.last_refresh_at).filter(Boolean).sort().pop();
    setStatus("gamesStatus", `${t("games_n", { n: num(games.length) })}${latest ? ` · ${t("scanned", { time: ago(latest) })}` : ""}`, games.length ? "ok" : "idle");
    setHtml($("gamesView"), segments([["cards", t("view_cards")], ["list", t("view_list")]], view, "games-view"));
    const upNext = Object.values(state.snapshot.up_next || {});
    const waiting = upNext.reduce((sum, rows) => sum + rows.length, 0);
    setHtml($("watchRules"), ["only_listed_games", "skip_unlinked_campaigns", "multi_drop"].map((key) => `
      <label class="rule"><span><strong>${esc(t(`set_${key}`))}</strong><small>${esc(t(`set_${key}_hint`))}</small></span>
        <input type="checkbox" class="switch" role="switch" data-fk="rule-${key}" data-setting="${key}" ${cfg[key] ? "checked" : ""} /></label>`).join("")
      + (accounts().length ? `<p class="muted small">${esc(t("rules_result", { n: `${num(waiting)}${upNext.some((rows) => rows.length >= 12) ? "+" : ""}` }))}</p>` : ""));
    setHtml($("priorityModes"), ["ending_soonest", "lowest_availability"].map((m) => `
      <label class="mode"><input type="radio" name="priority_mode" value="${m}" ${cfg.priority_mode === m ? "checked" : ""} />
        <span><strong>${esc(t(`mode_${m}`))}</strong><small>${esc(t(`mode_${m}_hint`))}</small></span></label>`).join(""));
    setHtml($("hiddenGames"), (cfg.excluded_games || []).map((g) => `
      <span class="chip">${esc(g)}<button type="button" data-action="game-unhide" data-game="${esc(g)}" title="${esc(t("btn_unhide"))}" aria-label="${esc(t("btn_unhide"))}">${icon("x")}</button></span>`).join("")
      || `<span class="muted small">${esc(t("none"))}</span>`);
    setHtml($("discoveredGamesList"), (state.snapshot.discovered_games || []).map((g) => `<option value="${esc(g)}"></option>`).join(""));

    renderListBar(list);

    if (state.dragging) return;
    const groups = groupByGame(mergeAccounts(state.campaigns.filter((c) => c.status !== "expired")));
    $("gamesList").classList.toggle("compact", view === "list");
    setList($("gamesList"), games.map((g, i) => [norm(g), rankedGame(g, i, games.length, groups.get(norm(g)))]),
      `<div class="panel">${empty(t(cfg.only_listed_games ? "games_empty_only" : "games_empty"), ` <a class="btn btn-sm" href="#/discover">${esc(t("page_discover"))}</a>`)}</div>`);
  }

  function renderListBar(list) {
    const names = Object.keys(gameLists());
    setHtml($("gameLists"), segments([["", t("list_main"), listGames("").length], ...names.map((n) => [n, n, listGames(n).length])], list, "games-list"));
    $("gameLists").hidden = !names.length;
    const users = names.length ? accounts() : [];
    $("listTools").hidden = !names.length;
    setHtml($("listTools"), `
      ${users.length ? `<span class="label">${esc(t("list_accounts"))}</span><div class="pills">${users.map((p) => `
        <button type="button" class="pill-btn" data-fk="list-${esc(p.platform)}" data-action="list-account" data-plat="${esc(p.platform)}" aria-pressed="${accountSettings(p.platform).game_list === list}">${dot(p.platform)}${esc(accountName(p))}</button>`).join("")}</div>` : ""}
      ${list ? `<button type="button" class="btn btn-ghost btn-sm" data-action="list-delete" data-confirm>${icon("x")}${esc(t("btn_delete_list"))}</button>` : ""}`);
  }

  function rankedGame(name, index, total, group) {
    const compact = state.games.view === "list";
    const rank = String(index + 1).padStart(2, "0");
    const camps = (group?.campaigns || []).slice().sort((a, b) => Number(isLive(b)) - Number(isLive(a)) || (a.ends_at || "9999").localeCompare(b.ends_at || "9999"));
    const live = camps.filter(isLive);
    const mining = platforms().some((p) => norm(p.watch_session?.game_name) === norm(name));
    const status = mining
      ? `<span class="pill pill-ok pill-dot">${esc(t("state_watching"))}</span>`
      : pill(live.length ? t("campaigns_n", { n: num(live.length) }) : camps.some((c) => c.status === "upcoming") ? t("seg_upcoming") : camps.length ? t("seg_finished") : t("no_campaign"));
    const game = esc(name);
    const move = (dir, disabled) => `<button type="button" class="icon-btn" data-fk="move-${game}-${dir}" data-action="game-move" data-index="${index}" data-dir="${dir}" ${disabled ? "disabled" : ""} title="${esc(t(dir < 0 ? "move_up" : "move_down"))}" aria-label="${game}: ${esc(t(dir < 0 ? "move_up" : "move_down"))}">${icon(dir < 0 ? "up" : "down")}</button>`;
    return `
      <article class="game-card ranked" data-index="${index}">
        <div class="rank-tools">${move(-1, index === 0)}<span class="grip" draggable="true" title="${esc(t("drag"))}">${icon("grip")}</span>${move(1, index === total - 1)}</div>
        ${compact ? `<span class="mono rank">${rank}</span>` : art(group?.image, name, rank)}
        <div class="card-body">
          <div class="title-row"><h3>${game}</h3>${status}
            <div class="actions"><button type="button" class="btn btn-ghost btn-sm" data-action="game-remove" data-game="${game}">${icon("x")}${esc(t("btn_remove"))}</button></div>
          </div>
          ${compact ? "" : camps.slice(0, 5).map((c) => `
            <button type="button" class="camp-line" data-action="show-game" data-game="${game}" data-segment="${c.status === "upcoming" ? "upcoming" : c.is_finished ? "finished" : "active"}">
              ${mark(c.platform)}<span class="grow clip">${esc(c.name)}</span>
              <span class="mono muted small">${c.claimed_count}/${c.total_count} · ${esc(c.status === "upcoming" ? t("starts_on", { date: day(c.starts_at) }) : t("ends_on", { date: day(c.ends_at) }))}</span>
            </button>`).join("")}
          ${!compact && camps.length > 5 ? `<span class="muted small">${esc(t("n_more", { n: camps.length - 5 }))}</span>` : ""}
        </div>
      </article>`;
  }

  // --- Hesap ekleme ve Steam kitaplığı pencereleri ---
  function renderAccountMenu() {
    setHtml($("accountMenu"), basePlatforms().filter((p) => p.enabled).map((base) => {
      const users = platforms().filter((p) => baseOf(p.platform) === base.platform && p.account.authenticated);
      return `
        <div class="row">${mark(base.platform)}
          <div class="grow"><strong>${esc(base.display_name)}</strong><span class="muted small clip">${esc(users.map(accountName).join(", ") || t("account_not_connected"))}</span></div>
          <button type="button" class="btn btn-sm" data-action="account-new" data-plat="${esc(base.platform)}" aria-label="${esc(base.display_name)}: ${esc(t("add_account_btn"))}">${icon("plus")}${esc(t("add_account_btn"))}</button>
        </div>`;
    }).join(""));
  }

  /** Arama ve süzgece uyan, henüz listede olmayanları işaretlenebilir gösteren kitaplık satırları. */
  function steamRows() {
    const { data, search, onlyDrops } = state.steam;
    const q = norm(search);
    return (data?.games || []).filter((g) => (!onlyDrops || g.campaigns) && (!q || norm(g.name).includes(q) || norm(g.add_as).includes(q)));
  }
  const inActiveList = (name) => listGames(activeList()).some((g) => norm(g) === norm(name));

  /** Profilden okunan listenin ne kadarının bulunduğunu açıklar. */
  function steamProfileNote(data) {
    const values = { name: data.profile_name, n: num(data.games.length), total: num(data.total) };
    if (data.complete) return t("steam_profile_full", values);
    return [t("steam_profile_part", values), data.unchecked ? t("steam_profile_checking", { n: num(data.unchecked) }) : ""].filter(Boolean).join(" ");
  }

  function renderSteam() {
    const { data, picked, busy } = state.steam;
    const read = (source, label, on) => `<button type="button" class="btn btn-sm ${data?.source === source ? "" : "btn-primary"}" data-action="steam-read" data-val="${source}" ${busy || !on ? "disabled" : ""}>${icon(data?.source === source ? "refresh" : "box")}${esc(t(label))}</button>`;
    setHtml($("steamSources"), `
      ${data?.accounts.length ? read("account", "steam_from_account", true) : `<button type="button" class="btn btn-sm btn-primary" data-action="account-new" data-plat="steam">${icon("plus")}${esc(t("steam_sign_in"))}</button>`}
      ${data?.local_available ? read("local", "steam_from_pc", true) : ""}
      ${data?.updated_at ? `<span class="muted small">${esc(t("steam_status", { n: num(data.games.length), time: ago(data.updated_at) }))}</span>` : ""}`, true);
    setHtml($("steamNote"), esc(busy ? t("steam_reading") : data?.source === "profile" ? steamProfileNote(data) : ""));
    const rows = steamRows();
    setHtml($("steamList"), rows.slice(0, 300).map((g) => {
      const added = inActiveList(g.add_as);
      return `
        <label class="row steam-row ${added ? "added" : ""}">
          <input type="checkbox" data-steam-game="${esc(g.add_as)}" ${added || picked.has(g.add_as) ? "checked" : ""} ${added ? "disabled" : ""} />
          <span class="thumb">${img(`https://cdn.cloudflare.steamstatic.com/steam/apps/${encodeURIComponent(g.appid)}/capsule_184x69.jpg`) || icon("box")}</span>
          <span class="grow"><strong class="clip">${esc(g.name)}</strong><span class="muted small clip">${[
            norm(g.name) === norm(g.add_as) ? "" : t("steam_as", { name: g.add_as }),
            g.playtime_minutes ? t("steam_played", { time: duration(g.playtime_minutes) }) : "",
          ].filter(Boolean).map(esc).join(" · ")}</span></span>
          ${g.needs_link ? (g.link_url ? link(g.link_url, t("needs_link"), "warn-text small") : `<span class="warn-text small">${esc(t("needs_link"))}</span>`) : ""}
          ${g.campaigns ? pill(t("campaigns_n", { n: num(g.campaigns) }), g.needs_link ? "" : "ok") : ""}${added ? pill(t("steam_in_list")) : ""}
        </label>`;
    }).join("") || empty(t(data?.games.length ? "steam_no_match" : "steam_empty")), true);
    const drops = (data?.games || []).some((g) => g.campaigns && !g.needs_link && !inActiveList(g.add_as));
    setHtml($("steamFoot"), `
      ${drops ? `<button type="button" class="btn btn-ghost" data-action="steam-pick-drops">${esc(t("steam_pick_drops"))}</button>` : ""}
      <button type="button" class="btn btn-primary" data-action="steam-add" ${picked.size ? "" : "disabled"}>${esc(t("steam_add", { n: num(picked.size) }))}</button>`, true);
  }

  // --- Kanallar ---
  function renderChannels() {
    const queue = state.snapshot.queue || [];
    const view = state.view === "queue" ? "queue" : "live";
    setHtml($("channelsSegments"), segments([["live", t("tracked_channels"), state.channels.length], ["queue", t("watch_queue"), queue.length]], view, "sub-view"));
    const rt = platforms().find((p) => p.realtime)?.realtime;
    if (rt) setStatus("channelsStatus", t(rt.connected ? "realtime_on" : "realtime_connecting", { n: num(rt.topics) }), rt.connected ? "ok" : "warn");
    else setStatus("channelsStatus", t("realtime_off"), "idle");
    const keep = $("queuePlatform").value;
    if (setHtml($("queuePlatform"), platforms().map((p) => `<option value="${esc(p.platform)}">${esc(p.account.username ? `${p.display_name} · ${p.account.username}` : p.display_name)}</option>`).join("")) && platform(keep)) $("queuePlatform").value = keep;
    if (view === "queue") renderQueue(queue);
    else renderChannelTable();
  }

  function renderChannelTable() {
    const f = state.channelFilter;
    const q = norm(f.search);
    setHtml($("channelsPlatforms"), platformPills(state.channels, f.platform, "channels-platform"));
    const list = state.channels.filter((c) => (f.platform === "all" || baseOf(c.platform) === f.platform)
      && (!f.liveOnly || c.is_live)
      && (!q || [c.display_name, c.login, c.game_name].some((s) => norm(s).includes(q))));
    setHtml($("channelsBody"), list.slice(0, 200).map(channelRow).join("") || `<tr><td colspan="5">${empty(t("channels_empty"))}</td></tr>`);
  }

  function channelRow(c) {
    const status = c.watching
      ? pill(t("state_watching"), "ok")
      : c.pending_online ? pill(t("ch_checking"), "warn") : c.is_live ? "" : pill(t("ch_offline"));
    return `
      <tr class="${c.is_live ? "" : "offline"} ${c.watching ? "watching" : ""}">
        <td><div class="who">${mark(c.platform)}<div class="cell"><span class="title-row">${link(c.url, c.display_name || c.login, "strong")}${status}${c.acl_based ? pill(t("ch_special"), "accent") : ""}</span><span class="muted small clip"><span class="narrow-only">${esc(c.game_name ? `${c.game_name} · ` : "")}</span>${esc(c.title)}</span></div></div></td>
        <td class="clip">${esc(c.game_name || "—")}</td>
        <td class="num mono">${c.priority_rank ?? "—"}</td>
        <td class="num mono">${c.is_live ? num(c.viewers) : "—"}</td>
        <td><div class="icon-actions">
          <button type="button" class="icon-btn" data-action="watch-channel" data-plat="${esc(c.platform)}" data-login="${esc(c.login)}" title="${esc(t("watch_now"))}" aria-label="${esc(c.display_name)}: ${esc(t("watch_now"))}">${icon("play")}</button>
          <button type="button" class="icon-btn" data-action="queue-channel" data-plat="${esc(c.platform)}" data-login="${esc(c.login)}" data-label="${esc(c.display_name || c.login)}" title="${esc(t("add_to_queue"))}" aria-label="${esc(c.display_name)}: ${esc(t("add_to_queue"))}">${icon("plus")}</button>
        </div></td>
      </tr>`;
  }

  function renderQueue(queue) {
    const running = !!state.snapshot.queue_running;
    setHtml($("btnQueueToggle"), running ? `${icon("stop")}${esc(t("btn_queue_stop"))}` : `${icon("play")}${esc(t("btn_queue_start"))}`);
    setHtml($("queueList"), queue.map((item, i) => {
      const paused = item.status === "paused" || item.status === "stopped";
      const id = esc(item.id);
      const btn = (act, ico, label, disabled = false) => `<button type="button" class="icon-btn" data-fk="q-${id}-${act}" data-action="queue-item" data-id="${id}" data-act="${act}" ${disabled ? "disabled" : ""} title="${esc(t(label))}" aria-label="${esc(t(label))}">${icon(ico)}</button>`;
      const kind = { live: "ok", retry: "warn", finished: "accent" }[item.status] || "";
      return `
        <div class="row queue-row">
          <div class="who">${mark(item.platform)}<div class="cell"><span class="title-row">${link(item.url, item.label || item.channel, "strong")}${pill(t(`q_${item.status}`), kind)}</span>${item.error ? `<span class="small warn-text clip">${esc(item.error)}</span>` : ""}</div></div>
          <div class="queue-progress"><span class="mono small muted">${num(item.elapsed_minutes)}/${item.target_minutes > 0 ? num(item.target_minutes) : "∞"}</span>${item.target_minutes > 0 ? `<div class="bar"><i style="width:${item.progress_percent}%"></i></div>` : ""}</div>
          <div class="icon-actions">
            ${btn("start", "play", "watch_now")}${btn(paused ? "resume" : "pause", paused ? "refresh" : "pause", paused ? "btn_resume" : "btn_pause")}${btn("stop", "stop", "btn_stop")}${btn("reset", "reset", "btn_reset")}
            ${btn("up", "up", "move_up", i === 0)}${btn("down", "down", "move_down", i === queue.length - 1)}${btn("delete", "x", "btn_remove")}
          </div>
        </div>`;
    }).join("") || empty(t("queue_empty")));
  }

  const MODAL_CHANNELS_SHOWN = 100;

  function openChannels(camp) {
    state.modalCampaign = camp;
    state.modalChannels = null;
    $("channelsModalTitle").textContent = `${camp.game_name} — ${camp.name}`;
    $("modalQueueMinutes").value = camp.total_remaining_minutes || 120;
    $("modalChannelSearch").value = "";
    renderCampaignChannels();
    openModal("channelsModal");
  }

  /** Kampanyanın kanalları: ödülü şu an verenler önde, yayını kapalı olanlar sonda. */
  function renderCampaignChannels() {
    const data = state.modalChannels;
    if (!data) {
      setHtml($("channelsModalBody"), empty(t("loading")));
      return;
    }
    const q = norm($("modalChannelSearch").value);
    const rows = data.channels.filter((ch) => !q || norm(ch.login).includes(q) || norm(ch.display_name).includes(q));
    const status = (ch) => (ch.gives_drops ? pill(t("ch_gives_drops"), "ok") : pill(t(ch.is_live ? "ch_other_game" : "ch_offline")));
    setHtml($("channelsModalBody"), `
      <p class="dialog-note pad-top muted small">${esc(t("n_channels_live", { live: num(data.live), n: num(data.total) }))}</p>
      ${rows.slice(0, MODAL_CHANNELS_SHOWN).map((ch) => `
      <div class="row">
        <div class="grow cell"><span class="title-row">${link(ch.url, ch.display_name || ch.login, "strong")}${status(ch)}</span>
          ${ch.is_live ? `<span class="muted small clip">${esc([ch.game_name, t("viewers", { n: num(ch.viewers) })].filter(Boolean).join(" · "))}</span>` : ""}</div>
        <button type="button" class="btn btn-sm" data-action="modal-watch" data-login="${esc(ch.login)}">${esc(t("btn_watch"))}</button>
        <button type="button" class="btn btn-sm" data-action="modal-queue" data-login="${esc(ch.login)}">${esc(t("add_to_queue"))}</button>
      </div>`).join("") || empty(t("none"))}
      ${rows.length > MODAL_CHANNELS_SHOWN ? `<p class="dialog-note pad-top muted small">${esc(t("n_more", { n: num(rows.length - MODAL_CHANNELS_SHOWN) }))}</p>` : ""}`);
  }

  // --- Envanter ---
  function renderInventory() {
    const snap = state.snapshot;
    const view = ["codes", "history", "subs"].includes(state.view) ? state.view : "progress";
    const open = state.campaigns.filter((c) => c.ready_count > 0 || (c.status === "active" && !c.is_finished && c.rewards.some((r) => !r.is_claimed && r.current_minutes > 0)));
    setStatus("inventoryStatus", t("inventory_status", { today: num(snap.today?.drops_claimed), total: `${num(snap.claimed_total)}${snap.claimed_total >= 200 ? "+" : ""}` }), snap.claimed_total ? "ok" : "idle");
    setHtml($("inventorySegments"), segments([
      ["progress", t("in_progress"), open.length], ["codes", t("tab_codes"), snap.codes_count], ["history", t("history"), snap.claimed_total], ["subs", t("sub_rewards"), snap.sub_rewards_count],
    ], view, "sub-view"));
    if (view === "progress") renderProgress(open);
    else if (view === "codes") renderCodes();
    else if (view === "history") renderHistory();
    else renderSubRewards();
  }

  function renderCodes() {
    setHtml($("inventoryCodes"), (state.codes || []).map((c) => `
      <div class="row code-row">
        ${mark(c.platform)}
        <div class="grow"><strong class="clip">${esc(c.title)}</strong><span class="muted small">${esc(day(c.created_at))}</span></div>
        <code class="code">${esc(c.code)}</code>
        <div class="actions">
          <button type="button" class="btn btn-sm" data-action="copy-code" data-val="${esc(c.code)}">${esc(t("code_copy"))}</button>
          ${safeUrl(c.url) ? link(c.url, t("code_redeem"), "btn btn-ghost btn-sm") : ""}
        </div>
      </div>`).join("") || empty(t("codes_empty")));
  }

  function renderProgress(open) {
    const card = (c) => `<article class="game-card slim">${art(c.image_url, c.game_name)}<div class="card-body"><div class="title-row"><h3>${esc(c.game_name)}</h3></div>${campaignBlock(c)}</div></article>`;
    const section = (title, list) => list.length ? `<div class="section-head"><h2>${esc(title)}</h2><span class="count">${list.length}</span></div>${list.map(card).join("")}` : "";
    // Oyun hesabı bağlanana kadar teslim edilmeyen ödüller ayrı bölümde bekler
    const waits = (c) => c.ready_count > 0 && !c.is_account_linked && !!c.account_link_url;
    const ready = open.filter((c) => c.ready_count > 0 && !waits(c));
    const active = open.filter((c) => c.ready_count === 0);
    const unlinked = state.campaigns.filter((c) => waits(c)
      || (isLive(c) && c.ready_count === 0 && !active.includes(c) && !c.is_account_linked && listed("priority_games").has(norm(c.game_name))));
    setHtml($("inventoryProgress"), section(t("ready_to_claim"), ready) + section(t("needs_link"), unlinked) + section(t("in_progress"), active)
      || `<div class="panel">${empty(t("inventory_empty"))}</div>`);
  }

  function renderHistory() {
    const items = state.history || state.snapshot.claimed_history || [];
    const days = new Map();
    for (const r of items) {
      const d = toDate(r.claimed_at);
      const key = d ? new Intl.DateTimeFormat(i18n.getLang(), { day: "numeric", month: "long", year: "numeric" }).format(d) : "";
      if (!days.has(key)) days.set(key, []);
      days.get(key).push(r);
    }
    setHtml($("inventoryHistory"), [...days].map(([label, rows]) => `
      <div class="panel"><div class="panel-head"><h2>${esc(label)}</h2><span class="count">${rows.length}</span></div>${rows.map(claimRow).join("")}</div>`).join("")
      || `<div class="panel">${empty(t("no_claims"))}</div>`);
  }

  function renderSubRewards() {
    const f = state.subFilter;
    const list = ((f.showDismissed ? state.subRewardsAll : null) || state.snapshot.sub_rewards || []).filter((s) => !f.matchedOnly || s.matches_user_game);
    setHtml($("subRewardsGrid"), list.map((s) => `
      <article class="game-card slim ${s.dismissed ? "offline" : ""}">
        ${art(s.image_url, s.game_name)}
        <div class="card-body">
          <div class="title-row"><h3>${esc(s.game_name)}</h3>${s.matches_user_game ? pill(s.match_reason, "ok") : ""}
            <div class="actions">
              ${safeUrl(s.external_url || s.about_url) ? link(s.external_url || s.about_url, t("btn_open_link"), "btn btn-sm") : ""}
              ${s.dismissed ? "" : `<button type="button" class="btn btn-ghost btn-sm" data-action="sub-dismiss" data-id="${esc(s.id)}">${icon("hide")}${esc(t("btn_hide"))}</button>`}
            </div>
          </div>
          <div class="campaign">
            <div class="campaign-head">${mark(s.platform)}<strong class="clip">${esc(s.name)}</strong><span class="mono muted small campaign-time">${esc(timeLeft(s))}</span></div>
            <span class="warn-text small">${esc(s.rule_label)}</span>
            ${s.summary ? `<p class="muted small">${esc(s.summary)}</p>` : ""}
            ${s.reward_names?.length ? `<p class="small">${esc(s.reward_names.join(", "))}</p>` : ""}
          </div>
        </div>
      </article>`).join("") || `<div class="panel">${empty(t("sub_empty"))}</div>`);
  }

  // --- Puanlar ---
  function renderPoints() {
    const data = state.points;
    setStatus("pointsStatus", t("points_status", { n: num(state.snapshot.today?.points_earned) }), state.snapshot.today?.points_earned ? "ok" : "idle");
    setHtml($("pointsAccounts"), (data?.accounts || []).filter((a) => platform(a.platform)).map((a) => {
      const p = platform(a.platform);
      const watching = new Set([p.watch_session?.channel.login, p.side_channel?.login].filter(Boolean).map(norm));
      return `
        <div class="panel table-wrap">
          <div class="panel-head">${mark(a.platform)}<h2>${esc(accountName(p))}</h2>${pill(t(`acc_mode_${accountSettings(a.platform).mode}`))}<a href="#/settings/accounts">${esc(t("account_prefs"))}</a></div>
          ${a.channels.length ? `<table class="table points-table"><thead><tr>
            <th>${esc(t("col_channel"))}</th><th class="num">${esc(t("col_balance"))}</th><th class="num">${esc(t("col_earned"))}</th><th class="num">${esc(t("col_updated"))}</th></tr></thead><tbody>
            ${a.channels.map((c) => `<tr class="${watching.has(norm(c.login)) ? "watching" : ""}">
              <td class="clip">${link(c.url, c.display_name || c.login, "strong")}</td>
              <td class="num mono">${c.balance === null ? "—" : num(c.balance)}</td>
              <td class="num mono ${c.earned ? "ok-text" : "muted"}">${c.earned ? `+${num(c.earned)}` : "—"}</td>
              <td class="num muted small">${esc(ago(c.updated_at))}</td></tr>`).join("")}</tbody></table>` : empty(t("points_empty"))}
        </div>`;
    }).join("") || (data ? `<div class="panel">${empty(t("points_no_account"), ` <a class="btn btn-primary btn-sm" href="#/settings/accounts">${esc(t("connect_account"))}</a>`)}</div>` : ""));
  }

  // --- Günlük ---
  const logLine = (e, short = false) => `
    <div class="log-line log-${esc(e.level)}"><span class="mono muted">${esc(clock(e.timestamp, !short))}</span>${short ? "" : `<b class="mono">${esc(e.level)}</b>`}<span class="log-src">${esc(e.platform === "system" ? t("system") : platName(e.platform))}</span><span class="log-msg">${esc(e.message)}</span></div>`;

  function renderRecentLogs() {
    setHtml($("recentLogs"), state.logs.filter((e) => e.level !== "DEBUG").slice(-7).reverse().map((e) => logLine(e, true)).join("") || empty(t("no_logs")));
  }

  function renderLogs() {
    const f = state.logFilter;
    const q = norm(f.search);
    const el = $("logTerminal");
    setHtml(el, state.logs
      .filter((e) => (f.platform === "all" || e.platform === f.platform) && (f.level === "all" || e.level === f.level) && (!q || norm(e.message).includes(q)))
      .map((e) => logLine(e)).join("") || empty(t("no_logs")));
    if ($("logAutoScroll").checked) el.scrollTop = el.scrollHeight;
  }

  function renderPage() {
    if (!state.snapshot) return;
    const pages = { home: renderHome, discover: renderDiscover, games: renderGames, channels: renderChannels, points: renderPoints, inventory: renderInventory, settings: window.SDM_SETTINGS.render };
    pages[state.page]?.();
    if (state.page === "home") renderFreshness();
    window.SDM_SETTINGS.renderWizard();
  }

  window.SDM_VIEWS = {
    state, mark, dot, pill, link, empty, attention, hasCodeLogin, codeButton, desktopWindow, loginButton, loginCode, platforms, basePlatforms, baseOf, platName, accountName, accountSettings,
    config, gameLists, activeList, listGames, findCampaign, DISCOVER_PAGE,
    renderShell, renderPage, renderHome, renderDiscover, renderGames, renderChannels, renderPoints, renderInventory, renderLogs, renderRecentLogs, renderFreshness, openChannels, renderCampaignChannels,
    renderAccountMenu, renderSteam, inActiveList,
  };
})();
