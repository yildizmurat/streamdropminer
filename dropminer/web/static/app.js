/* Uygulama akışı: yönlendirme, veri yükleme, canlı bağlantı ve kullanıcı işlemleri. */
(() => {
  "use strict";

  const { t, i18n, $, esc, norm, icon, fillIcons, setHtml, resetHtml, toast, api, post, openDetails, openModal, closeModal } = window.SDM;
  const V = window.SDM_VIEWS;
  const S = window.SDM_SETTINGS;
  const L = window.SDM_LOGIN;
  const { state } = V;

  const PAGES = ["home", "discover", "games", "channels", "points", "inventory", "settings"];
  const DEFAULT_VIEW = { channels: "live", inventory: "progress", settings: "accounts" };

  // --- Tema ve dil ---
  function applyTheme(theme) {
    const mode = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = mode;
    localStorage.setItem("sdm_theme", mode);
    document.querySelector('meta[name="theme-color"]').content = mode === "light" ? "#f6f7f9" : "#0c0f14";
    setHtml($("btnThemeToggle"), icon(mode === "light" ? "moon" : "sun"));
  }

  function applyLanguage(code) {
    if (code === i18n.getLang()) return;
    i18n.setLang(code);
    document.title = pageTitle();
    setConnection(state.connection);
    applyView(localStorage.getItem("sdm_view") === "computer");
    V.renderShell();
    V.renderPage();
  }

  // --- Telefonda bilgisayar görünümü: sayfa bilgisayardaki genişliğiyle çizilir, parmakla yakınlaştırılır ---
  const viewport = document.querySelector('meta[name="viewport"]');
  const PHONE_VIEW = viewport.content;
  const isPhone = navigator.maxTouchPoints > 0 && Math.min(window.screen.width, window.screen.height) <= 760;

  function applyView(computer) {
    if (!isPhone) return;
    viewport.content = computer ? "width=1100, viewport-fit=cover" : PHONE_VIEW;
    localStorage.setItem("sdm_view", computer ? "computer" : "phone");
    $("btnView").classList.remove("hidden");
    $("btnView").dataset.computer = computer ? "1" : "";
    setHtml($("btnView"), icon(computer ? "phone" : "monitor"));
    $("btnView").title = t(computer ? "view_phone" : "view_computer");
    $("btnView").setAttribute("aria-label", $("btnView").title);
    if (computer) setTimeout(() => {
      if (window.innerWidth > 760) return;
      applyView(false);
      toast(t("view_failed"), "err");
    }, 700);
  }

  // --- Yönlendirme ---
  const pageTitle = () => `${t(`page_${state.page}`)} · streamdropminer`;

  function route() {
    const [, page, view = ""] = location.hash.split("/");
    const changed = state.page !== page;
    state.page = PAGES.includes(page) ? page : "home";
    const views = [...$(`page-${state.page}`).querySelectorAll("[data-view]")].map((el) => el.dataset.view);
    state.view = views.includes(view) || (state.page === "settings" && S.NAV.includes(view)) ? view : DEFAULT_VIEW[state.page] || "";
    for (const name of PAGES) $(`page-${name}`).hidden = name !== state.page;
    document.querySelectorAll("#mainNav a").forEach((a) => {
      if (a.dataset.page === state.page) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    $(`page-${state.page}`).querySelectorAll("[data-view]").forEach((el) => {
      el.hidden = el.dataset.view !== state.view;
    });
    $("bellPanel").classList.add("hidden");
    document.title = pageTitle();
    showCurrentTab();
    if (changed) window.scrollTo(0, 0);
    if (!state.snapshot) return; // İlk veri gelince start() sayfayı yeniden açar
    V.renderPage();
    if (state.page === "channels") loadChannels();
    if (state.page === "points") loadPoints();
    if (state.page === "inventory" && state.view === "history") loadHistory();
    if (state.page === "inventory" && state.view === "codes") loadCodes();
  }

  /** Dar ekranda sekmeler yana kayar; açık olan sekme görünür kalsın. */
  function showCurrentTab() {
    const nav = $("mainNav");
    const tab = nav.querySelector("[aria-current]");
    nav.scrollLeft = tab.offsetLeft - (nav.clientWidth - tab.offsetWidth) / 2;
  }

  const go = (path) => { location.hash = `#/${path}`; };

  // --- Veri ---
  async function loadCampaigns() {
    try {
      state.campaigns = (await api("/api/campaigns")).campaigns || [];
      V.renderPage();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  let channelsLoadedAt = 0;
  async function loadChannels() {
    channelsLoadedAt = Date.now();
    try {
      state.channels = (await api("/api/channels")).channels || [];
      if (state.page === "channels") V.renderChannels();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadHistory() {
    try {
      state.history = (await api("/api/history")).history || [];
      if (state.page === "inventory") V.renderInventory();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadCodes() {
    try {
      state.codes = (await api("/api/codes")).codes || [];
      if (state.page === "inventory") V.renderInventory();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  let pointsLoadedAt = 0;
  async function loadPoints(fetchPoints = () => api("/api/points")) {
    pointsLoadedAt = Date.now();
    try {
      state.points = await fetchPoints();
      if (state.page === "points") V.renderPoints();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadSubRewards() {
    try {
      state.subRewardsAll = (await api("/api/sub-rewards?include_dismissed=true")).sub_rewards || [];
      if (state.page === "inventory") V.renderInventory();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadAll() {
    try {
      const [snapshot, camps, logs] = await Promise.all([api("/api/state"), api("/api/campaigns"), api("/api/logs?limit=400")]);
      state.campaigns = camps.campaigns || [];
      state.logs = logs.logs || [];
      applySnapshot(snapshot);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // Taramayla veya ödül alımıyla değişen kampanya listesinin parmak izi
  const campaignsKey = (snap) => Object.values(snap.platforms || {})
    .map((p) => `${p.last_refresh_at}|${p.campaigns_count}|${p.ready_rewards_count}|${p.account.authenticated}`).join() + snap.claimed_total;

  // Kodla giriş arka planda tamamlanır; kod kaybolunca oturum yenilenmişse kullanıcıya bildirilir
  const codeLogins = new Map();
  function announceCodeLogins(snap) {
    for (const p of Object.values(snap.platforms || {})) {
      if (p.login_code) {
        if (!codeLogins.has(p.platform)) codeLogins.set(p.platform, p.account.last_verified_at);
      } else if (codeLogins.has(p.platform)) {
        if (p.account.authenticated && p.account.last_verified_at !== codeLogins.get(p.platform)) {
          toast(t("login_ok", { name: p.display_name, user: p.account.username }), "ok");
        }
        codeLogins.delete(p.platform);
      }
    }
  }

  function applySnapshot(snap) {
    const stale = state.snapshot && campaignsKey(state.snapshot) !== campaignsKey(snap);
    const claimed = state.snapshot && state.snapshot.claimed_total !== snap.claimed_total;
    const newCodes = state.snapshot && state.snapshot.codes_count !== snap.codes_count;
    state.snapshot = snap;
    for (const [plat, live] of Object.entries(snap.progress || {})) {
      const camp = V.findCampaign(plat, live.campaign_id);
      if (camp) camp.rewards = live.rewards;
    }
    for (const [plat, rows] of Object.entries(snap.live_channels || {})) {
      for (const [cid, live] of Object.entries(rows)) {
        const camp = V.findCampaign(plat, cid);
        if (camp) camp.live_channels = live;
      }
    }
    if (snap.config.theme !== document.documentElement.dataset.theme) applyTheme(snap.config.theme);
    applyLanguage(snap.config.language);
    V.renderShell();
    V.renderPage();
    announceCodeLogins(snap);
    if (stale) loadCampaigns();
    if (claimed) {
      state.history = null;
      if (state.page === "inventory" && state.view === "history") loadHistory();
    }
    if (newCodes && state.page === "inventory" && state.view === "codes") loadCodes();
    if (state.page === "channels" && Date.now() - channelsLoadedAt > 4000) loadChannels();
    if (state.page === "points" && Date.now() - pointsLoadedAt > 15000) loadPoints();
  }

  async function saveConfig(patch, message = t("saved")) {
    try {
      const res = await api("/api/config", { method: "PUT", body: JSON.stringify(patch) });
      state.snapshot = { ...state.snapshot, config: res.config };
      V.renderPage();
      toast(message, "ok");
      return true;
    } catch (err) {
      toast(t("save_failed", { error: err.message }), "err");
      resetHtml($("settingsForms"));
      V.renderPage();
      return false;
    }
  }

  /** Hesaba özel ayarı kaydeder; genel ayarlardan ayrı bir uçta durur. */
  async function saveAccount(plat, patch, message = t("saved")) {
    try {
      const res = await api(`/api/accounts/${encodeURIComponent(plat)}/settings`, { method: "PUT", body: JSON.stringify(patch) });
      const { config } = state.snapshot;
      state.snapshot = { ...state.snapshot, config: { ...config, account_settings: { ...config.account_settings, [plat]: res.settings } } };
      toast(message, "ok");
    } catch (err) {
      toast(t("save_failed", { error: err.message }), "err");
      resetHtml($("accountCards"));
    }
    V.renderPage();
  }

  const upNext = async (plat, body) => {
    const res = await post(`/api/accounts/${encodeURIComponent(plat)}/up-next`, body);
    state.snapshot = { ...state.snapshot, up_next: res.up_next };
    V.renderPage();
  };

  // --- Canlı bağlantı ---
  let ws = null;
  let wsTimer = null;

  function setConnection(kind) {
    state.connection = kind;
    $("wsDot").className = `live-dot live-${kind}`;
    $("wsDot").title = t(`ws_${kind}`);
  }

  function disconnect() {
    clearTimeout(wsTimer);
    if (ws) {
      ws.onclose = null;
      ws.close();
      ws = null;
    }
  }

  function connect(isRetry = false) {
    disconnect();
    setConnection(isRetry ? "reconnecting" : "connecting");
    const socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/events`);
    ws = socket;
    socket.onopen = () => {
      setConnection("online");
      if (isRetry) loadAll();
    };
    socket.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "state" && msg.state) applySnapshot(msg.state);
      else if (msg.type === "log" && msg.entry) {
        state.logs.push(msg.entry);
        if (state.logs.length > 400) state.logs.shift();
        if (state.page === "home" && state.snapshot) V.renderRecentLogs();
        if (state.page === "settings" && state.view === "logs") V.renderLogs();
      }
    };
    socket.onclose = (ev) => {
      ws = null;
      if (ev.code === 4401) {
        setConnection("locked");
        showLock();
        return;
      }
      setConnection("reconnecting");
      wsTimer = setTimeout(() => connect(true), 2500);
    };
  }

  // --- Panel kilidi ---
  let loginWays = { password: true, oidc: false };

  function showLock(error = "") {
    $("authOverlay").classList.remove("hidden");
    $("panelPasswordFields").hidden = !loginWays.password;
    $("panelPasswordInput").disabled = !loginWays.password;
    $("btnSso").classList.toggle("hidden", !loginWays.oidc);
    $("btnSso").classList.toggle("btn-primary", !loginWays.password);
    $("panelLoginHint").textContent = t(loginWays.password ? "panel_locked_hint" : loginWays.oidc ? "panel_locked_sso" : "panel_locked_none");
    $("panelLoginError").textContent = error;
    $("panelLoginError").classList.toggle("hidden", !error);
    $("panelPasswordInput").focus();
  }

  async function loadSession() {
    const auth = await api("/api/panel-auth/status").catch(() => null);
    if (auth) loginWays = state.session = auth;
    return auth;
  }

  async function lockPanel() {
    disconnect();
    await post("/api/panel-auth/logout").catch(() => {});
    location.reload(); // Kilitli panelde hiçbir veri ekranda ve bellekte kalmaz
  }

  // --- İşlemler ---
  async function copyText(text, done) {
    try {
      await navigator.clipboard.writeText(text);
      toast(done, "ok");
    } catch {
      toast(t("code_copy_failed"), "err");
    }
  }

  const games = (list = "") => [...V.listGames(list)];
  const hiddenGames = () => [...(V.config().excluded_games || [])];
  const without = (list, name) => list.filter((g) => norm(g) !== norm(name));
  /** Oyunlar sayfasında açık olan listenin yeni hali: ana liste ya da adlı bir liste. */
  const listPatch = (list, next) => (list ? { game_lists: { ...V.gameLists(), [list]: next } } : { priority_games: next });

  async function scan(btn) {
    btn.disabled = true;
    btn.classList.add("busy");
    const targets = V.platforms().filter((p) => p.enabled && (p.account.authenticated || p.supports_public_campaigns));
    const results = await Promise.allSettled(targets.map((p) => post(`/api/miner/${p.platform}/refresh`)));
    const failed = targets.filter((_, i) => results[i].status === "rejected").map((p) => p.display_name);
    await loadCampaigns();
    btn.disabled = false;
    btn.classList.remove("busy");
    if (failed.length) toast(t("scan_failed", { names: failed.join(", ") }), "err");
    else toast(t("scan_done"), "ok");
  }

  const ACTIONS = {
    start: async ({ plat }) => { await post(`/api/miner/${plat}/start`); toast(t("started", { name: V.platName(plat) }), "ok"); },
    stop: async ({ plat }) => { await post(`/api/miner/${plat}/stop`); toast(t("stopped", { name: V.platName(plat) })); },
    resume: async ({ plat }) => { await post(`/api/miner/${plat}/resume`); toast(`${V.platName(plat)}: ${t("attention_resumed")}`, "ok"); },
    refresh: async ({ plat }) => { await post(`/api/miner/${plat}/refresh`); await loadCampaigns(); toast(t("scan_done"), "ok"); },
    auto: async ({ plat }) => { await post(`/api/miner/${plat}/auto`); toast(t("auto_on"), "ok"); },
    scan: (_, btn) => scan(btn),

    "pin-toggle": ({ plat }) => {
      state.pinOpen = state.pinOpen === plat ? "" : plat;
      V.renderHome();
      document.querySelector('[data-form="pin"] input')?.focus();
    },
    "watch-camp": async ({ plat, cid }) => {
      await post(`/api/miner/${plat}/watch`, { campaign_id: cid });
      toast(t("watch_requested"), "ok");
      go("home");
    },
    "mine-next": async ({ plat, cid }) => {
      await upNext(plat, { action: "next", campaign_id: cid });
      toast(t("mine_next_done"), "ok");
    },
    "up-next-move": ({ plat, cid, dir }) => upNext(plat, { action: "move", campaign_id: cid, direction: Number(dir) }),
    "up-next-reset": ({ plat }) => upNext(plat, { action: "reset" }),
    "up-next-all": ({ plat }) => {
      state.upNextOpen = state.upNextOpen === plat ? "" : plat;
      V.renderHome();
    },
    "skip-game": ({ plat, game }) => saveAccount(plat, { skipped_games: [...without(V.accountSettings(plat).skipped_games, game), game] }, t("game_skipped", { name: game })),
    "unskip-game": ({ plat, game }) => saveAccount(plat, { skipped_games: without(V.accountSettings(plat).skipped_games, game) }),
    "watch-channel": async ({ plat, login }) => {
      await post(`/api/miner/${plat}/watch`, { channel_login: login });
      toast(t("pinned", { name: login }), "ok");
    },
    "queue-channel": async ({ plat, login, label }) => {
      await post("/api/queue", { platform: plat, target: login, label, target_minutes: 120 });
      toast(t("queued", { name: label }), "ok");
    },
    claim: async ({ plat, cid, rid }) => {
      const res = await post("/api/rewards/claim", { platform: plat, campaign_id: cid, reward_id: rid });
      toast(res.message || t(res.ok ? "claimed" : "claim_failed"), res.ok ? "ok" : "err");
      await loadCampaigns();
    },
    "camp-channels": async ({ plat, cid }) => {
      const camp = V.findCampaign(plat, cid);
      if (!camp) return;
      V.openChannels(camp);
      try {
        const res = await api(`/api/campaigns/${encodeURIComponent(cid)}/channels?platform=${encodeURIComponent(plat)}`);
        if (state.modalCampaign !== camp) return;
        state.modalChannels = res;
        if (res.error) toast(res.error, "err");
      } catch (err) {
        if (state.modalCampaign === camp) state.modalChannels = { channels: [], live: 0, total: 0 };
        throw err;
      } finally {
        V.renderCampaignChannels();
      }
    },

    "game-toggle": async ({ game }) => {
      const list = games();
      const next = without(list, game);
      if (next.length !== list.length) await saveConfig({ priority_games: next }, t("game_removed", { name: game }));
      else await saveConfig({ priority_games: [...list, game], excluded_games: without(hiddenGames(), game) }, t("game_added", { name: game }));
    },
    "game-remove": ({ game }) => {
      const list = V.activeList();
      return saveConfig(listPatch(list, without(games(list), game)), t("game_removed", { name: game }));
    },
    "game-hide": ({ game }) => saveConfig({ excluded_games: [...without(hiddenGames(), game), game], priority_games: without(games(), game) }, t("game_hidden", { name: game })),
    "game-unhide": ({ game }) => saveConfig({ excluded_games: without(hiddenGames(), game) }, t("game_unhidden", { name: game })),
    "game-move": ({ index, dir }) => moveGame(Number(index), Number(index) + Number(dir)),
    "games-list": ({ val }) => { state.games.list = val; V.renderGames(); },
    "list-account": ({ plat }) => {
      const list = V.activeList();
      const same = V.accountSettings(plat).game_list === list;
      if (same && !list) return undefined; // Ana listeden çıkmak için başka bir liste seçilir
      return saveAccount(plat, { game_list: same ? "" : list });
    },
    "list-delete": async () => {
      const name = V.activeList();
      const lists = { ...V.gameLists() };
      delete lists[name];
      state.games.list = "";
      await saveConfig({ game_lists: lists }, t("list_deleted", { name }));
    },
    "games-view": ({ val }) => {
      state.games.view = val;
      localStorage.setItem("sdm_games_view", val);
      V.renderGames();
    },
    "show-game": ({ game, segment }) => {
      Object.assign(state.discover, { search: game, segment, platform: "all", hideAdded: false, linkedOnly: false, channelOnly: false, limit: V.DISCOVER_PAGE });
      $("discoverSearch").value = game;
      $("discoverHideAdded").checked = false;
      $("discoverLinkedOnly").checked = false;
      $("discoverChannelOnly").checked = false;
      go("discover");
    },

    "discover-segment": ({ val }) => setDiscover({ segment: val }),
    "discover-platform": ({ val }) => setDiscover({ platform: val }),
    "discover-sort": ({ val }) => setDiscover({ sort: val }),
    "channels-platform": ({ val }) => { state.channelFilter.platform = val; V.renderChannels(); },
    "sub-view": ({ val }) => go(`${state.page}/${val}`),

    "points-refresh": () => loadPoints(() => post("/api/points/refresh")),

    "wizard-step": ({ dir }) => { state.wizardStep += Number(dir); S.renderWizard(true); },
    "wizard-skip": () => saveConfig({ setup_done: true }),
    "wizard-finish": async () => {
      if (!await saveConfig({ setup_done: true })) return;
      if (V.platforms().some((p) => p.account.authenticated)) await post("/api/miner/start");
      go("home");
    },

    "queue-item": async ({ id, act }) => {
      if (act === "delete") await api(`/api/queue/${id}`, { method: "DELETE" });
      else if (act === "up" || act === "down") await post(`/api/queue/${id}/move`, { direction: act === "up" ? -1 : 1 });
      else await post(`/api/queue/${id}/action`, { action: act });
    },
    "sub-dismiss": async ({ id }) => {
      await post(`/api/sub-rewards/${encodeURIComponent(id)}/dismiss`);
      if (state.subFilter.showDismissed) await loadSubRewards();
    },
    "modal-queue": async ({ login }) => {
      const camp = state.modalCampaign;
      await post("/api/queue/add-campaign", { platform: camp.platform, campaign_id: camp.id, channel_login: login, target_minutes: Number($("modalQueueMinutes").value || 0) });
      toast(t("queued", { name: login }), "ok");
    },
    "modal-watch": async ({ login }) => {
      const camp = state.modalCampaign;
      await post(`/api/miner/${camp.platform}/watch`, { campaign_id: camp.id, channel_login: login });
      closeModal();
      toast(t("pinned", { name: login }), "ok");
      go("home");
    },

    "account-menu": () => {
      V.renderAccountMenu();
      openModal("accountModal");
    },
    /** Boş hesap yeri varsa onu, yoksa yenisini açar; kodla giriş varsa kodu da hemen ister. */
    "account-new": async ({ plat }) => {
      let account = V.platforms().find((p) => V.baseOf(p.platform) === plat && !p.account.authenticated);
      if (!account) {
        const res = await post("/api/accounts", { platform: plat });
        await loadAll();
        account = state.snapshot.platforms[res.platform];
        toast(t("account_added", { name: account.display_name }), "ok");
      }
      closeModal();
      state.focusAccount = account.platform;
      go("settings/accounts");
      V.renderPage();
      if (V.hasCodeLogin(account)) {
        if (!account.login_code) await post(`/api/auth/${account.platform}/device`);
      } else if (account.login_spec?.supports_browser && !V.desktopWindow(account)) L.open(account.platform);
    },

    "steam-open": async () => {
      state.steam.picked.clear();
      openModal("steamModal");
      const { steam_profile: profile, steam_api_key: key } = state.snapshot.config;
      $("steamProfile").value = profile && `https://steamcommunity.com/${profile}`;
      $("steamKey").value = key;
      state.steam.data = await api("/api/steam/library");
      V.renderSteam();
    },
    "steam-read": async ({ val }) => {
      state.steam.busy = true;
      V.renderSteam();
      try {
        state.steam.data = await post("/api/steam/library/refresh", { source: val });
      } finally {
        state.steam.busy = false;
        V.renderSteam();
      }
    },
    "steam-pick-drops": () => {
      for (const g of state.steam.data.games) if (g.campaigns && !g.needs_link && !V.inActiveList(g.add_as)) state.steam.picked.add(g.add_as);
      V.renderSteam();
    },
    "steam-add": async () => {
      const list = V.activeList();
      const names = [...state.steam.picked];
      const hidden = hiddenGames().filter((h) => !names.some((n) => norm(n) === norm(h)));
      if (!await saveConfig({ ...listPatch(list, [...games(list), ...names]), excluded_games: hidden }, t("steam_added", { n: names.length }))) return;
      closeModal();
      S.renderWizard(true);
    },

    "account-ip": async ({ plat }) => {
      const seen = await post(`/api/accounts/${encodeURIComponent(plat)}/ip`);
      state.accountIps[plat] = [seen.ip, seen.country].filter(Boolean).join(" · ");
      V.renderPage();
    },
    "close-modal": () => closeModal(),
    "account-remove": async ({ plat }) => {
      const name = V.platName(plat);
      await api(`/api/accounts/${encodeURIComponent(plat)}`, { method: "DELETE" });
      await loadAll();
      toast(t("account_removed", { name }), "ok");
    },
    "auth-browser": async ({ plat }) => {
      toast(t("login_opening", { name: V.platName(plat) }));
      connected(plat, await post(`/api/auth/${plat}/browser`));
    },
    "web-login": ({ plat }) => L.open(plat),
    "web-login-close": () => L.close(),
    "web-login-retry": () => L.retry(),
    "web-login-other": () => { L.close(); go("settings/accounts"); },
    "web-login-back": () => L.send({ t: "back" }),
    "web-login-clear": () => L.send({ t: "clear" }),
    "web-login-enter": () => L.send({ t: "key", k: "Enter" }),
    "web-login-done": () => L.send({ t: "done" }),
    "auth-code": async ({ plat }) => { await post(`/api/auth/${plat}/device`); },
    "auth-code-cancel": async ({ plat }) => { await post(`/api/auth/${plat}/device/cancel`); },
    "copy-code": ({ val }) => copyText(val, t("code_copied")),
    "copy-address": ({ val }) => copyText(val, t("remote_copied")),
    "remote-restart": async () => {
      const res = await post("/api/remote/restart");
      toast(t(res.remote.named ? "remote_restarting" : "remote_restarting_quick"), "ok");
      state.snapshot = { ...state.snapshot, remote: res.remote };
      V.renderPage();
    },
    checkup: async () => {
      state.checkup = { ...state.checkup, busy: true };
      V.renderPage();
      try {
        state.checkup.result = await post("/api/check");
      } finally {
        state.checkup.busy = false;
        V.renderPage();
      }
    },
    "auth-validate": async ({ plat }) => {
      const res = await post(`/api/auth/${plat}/validate`);
      toast(t(res.ok ? "session_valid" : "session_invalid", { name: V.platName(plat) }), res.ok ? "ok" : "err");
    },
    "auth-logout": async ({ plat }) => {
      await post(`/api/auth/${plat}/logout`);
      toast(t("logged_out", { name: V.platName(plat) }));
      await loadCampaigns();
    },

    preset: ({ key, val }) => saveConfig({ [key]: [...(V.config()[key] || []), val] }),
    "telegram-pair": async () => {
      const res = await post("/api/telegram/pair");
      state.snapshot = { ...state.snapshot, telegram: res.telegram };
      V.renderPage();
    },
    "telegram-allow": ({ uid }) => {
      const who = state.snapshot.telegram.requests.find((r) => r.id === uid);
      return who && allowTelegramUser(uid, who.name || (who.username && `@${who.username}`));
    },
    "telegram-remove": ({ uid }) => {
      const { [uid]: name, ...rest } = V.config().telegram_allowed_users;
      return saveConfig({ telegram_allowed_users: rest }, t("tg_user_removed", { name: name || uid }));
    },
    "telegram-dismiss": async ({ uid }) => {
      const res = await post(`/api/telegram/requests/${uid}/dismiss`);
      state.snapshot = { ...state.snapshot, telegram: res.telegram };
      V.renderPage();
    },
    "test-notification": async () => { await post("/api/notifications/test"); toast(t("test_sent"), "ok"); },
    "debug-dump": () => {
      const link = Object.assign(document.createElement("a"), { href: "/api/debug/dump", download: "" });
      link.click();
    },
    "reset-stats": async () => { await post("/api/stats/reset"); toast(t("stats_reset"), "ok"); },
  };

  function allowTelegramUser(id, name = "") {
    return saveConfig({ telegram_allowed_users: { ...V.config().telegram_allowed_users, [id]: name } }, t("tg_user_allowed", { name: name || id }));
  }

  function setDiscover(patch) {
    Object.assign(state.discover, { limit: V.DISCOVER_PAGE }, patch);
    V.renderDiscover();
  }

  async function connected(plat, res) {
    toast(t("login_ok", { name: V.platName(plat), user: res.account.username }), "ok");
    await loadCampaigns();
  }

  function moveGame(from, to) {
    const name = V.activeList();
    const list = games(name);
    if (from === to || to < 0 || to >= list.length) return;
    list.splice(to, 0, ...list.splice(from, 1));
    return saveConfig(listPatch(name, list), t("order_saved"));
  }

  async function addGame(name, list = "") {
    if (!name || games(list).some((g) => norm(g) === norm(name))) return;
    await saveConfig({ ...listPatch(list, [...games(list), name]), excluded_games: without(hiddenGames(), name) }, t("game_added", { name }));
  }

  /** Geri alınamayan düğmeler ikinci tıklamada çalışır; birkaç saniye içinde basılmazsa eski haline döner. */
  function needsSecondClick(btn) {
    if (btn.dataset.confirm === undefined || btn.dataset.armed) return false;
    const label = btn.innerHTML;
    btn.dataset.armed = "1";
    btn.textContent = t("confirm_sure");
    setTimeout(() => {
      delete btn.dataset.armed;
      btn.innerHTML = label;
    }, 4000);
    return true;
  }

  document.addEventListener("click", async (ev) => {
    if (!ev.target.closest(".bell")) toggleBell(false);
    const btn = ev.target.closest("[data-action]");
    if (!btn || btn.disabled) return;
    const run = ACTIONS[btn.dataset.action];
    if (!run || needsSecondClick(btn)) return;
    try {
      const pending = run(btn.dataset, btn);
      if (pending instanceof Promise) {
        btn.disabled = true;
        await pending;
      }
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  // --- Formlar ---
  const FORMS = {
    pin: async (form, data, plat) => {
      if (!data.login) return;
      await post(`/api/miner/${plat}/watch`, { channel_login: data.login });
      state.pinOpen = "";
      form.querySelector("input").blur();
      V.renderHome();
      toast(t("pinned", { name: data.login }), "ok");
    },
    "steam-profile": async (_, data) => {
      if (await saveConfig({ steam_profile: data.profile, steam_api_key: data.api_key }) && data.profile) await ACTIONS["steam-read"]({ val: "profile" });
    },
    "account-connection": async (_, data, plat) => {
      const res = await api(`/api/accounts/${encodeURIComponent(plat)}/connection`, { method: "PUT", body: JSON.stringify(data) });
      document.activeElement?.blur(); // Alan odakta kaldıkça kart yenilenmez
      delete state.accountIps[plat];
      const { config } = state.snapshot;
      state.snapshot = { ...state.snapshot, config: { ...config, account_settings: { ...config.account_settings, [plat]: res.settings } } };
      V.renderPage();
      toast(t("saved"), "ok");
    },
    token: async (form, data, plat) => {
      const res = await post(`/api/auth/${plat}/token`, data);
      form.reset();
      await connected(plat, res);
    },
    "import-browser": async (_, data, plat) => connected(plat, await post(`/api/auth/${plat}/import-browser`, data)),
    "import-text": async (form, data, plat) => {
      if (!data.content) throw new Error(t("import_empty"));
      const res = await post(`/api/auth/${plat}/import-cookies-txt`, { content: data.content });
      form.reset();
      await connected(plat, res);
    },
    "telegram-user": async (form, data) => {
      form.reset();
      document.activeElement?.blur(); // Alan odakta kaldıkça bölüm yenilenmez
      await allowTelegramUser(data.id, data.name);
    },
    "panel-password": async (form, data) => {
      disconnect(); // Açık bağlantı eski şifreyle kurulmuştu
      try {
        const res = await post("/api/panel-auth/password", data);
        form.reset();
        document.activeElement?.blur(); // Alan odakta kaldıkça bölüm yenilenmez
        openDetails.delete("remote-password");
        await loadSession();
        state.snapshot = { ...state.snapshot, remote: res.remote };
        V.renderPage();
        toast(t("remote_pw_saved"), "ok");
      } finally {
        connect();
      }
    },
    panelLoginForm: async () => {
      try {
        await post("/api/panel-auth/login", { password: $("panelPasswordInput").value });
      } catch (err) {
        showLock(err.message);
        return;
      }
      $("panelPasswordInput").value = "";
      $("authOverlay").classList.add("hidden");
      await start();
    },
    formAddPriority: async () => {
      const name = $("inputAddPriority").value.trim();
      $("inputAddPriority").value = "";
      await addGame(name, V.activeList());
    },
    "wizard-game": async (form, data) => {
      form.reset();
      await addGame(data.game);
      S.renderWizard(true); // Alan odakta kaldığı için olağan yenileme bu bölümü atlar
    },
    "skip-game": async (form, data, plat) => {
      if (!data.game) return;
      form.reset();
      form.querySelector("input").blur();
      await ACTIONS["skip-game"]({ plat, game: data.game });
    },
    formAddList: async () => {
      const name = $("inputListName").value.trim();
      if (!name) return;
      if (Object.keys(V.gameLists()).some((n) => norm(n) === norm(name))) throw new Error(t("list_exists"));
      $("inputListName").value = "";
      state.games.list = name;
      await saveConfig({ game_lists: { ...V.gameLists(), [name]: [] } }, t("list_created", { name }));
    },
    formAddExcluded: async () => {
      const name = $("inputAddExcluded").value.trim();
      if (!name) return;
      $("inputAddExcluded").value = "";
      await ACTIONS["game-hide"]({ game: name });
    },
    formAddQueue: async () => {
      const target = $("queueTarget").value.trim();
      await post("/api/queue", { platform: $("queuePlatform").value, target, target_minutes: Number($("queueMinutes").value || 0) });
      $("queueTarget").value = "";
      toast(t("queued", { name: target }), "ok");
    },
  };

  document.addEventListener("submit", async (ev) => {
    const form = ev.target;
    const run = FORMS[form.dataset.form || form.id];
    if (!run) return;
    ev.preventDefault();
    const data = Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, String(v).trim()]));
    const btn = form.querySelector('[type="submit"]');
    btn.disabled = true;
    try {
      await run(form, data, form.dataset.plat);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  document.addEventListener("change", async (ev) => {
    const el = ev.target;
    if (el.dataset.setting) {
      const patch = S.readField(el);
      if (!patch) return;
      if (patch.remote_access === false && state.session.remote && !confirm(t("remote_off_confirm"))) {
        el.checked = true;
        return;
      }
      if (patch.theme) applyTheme(patch.theme);
      if (await saveConfig(patch) && patch.language) applyLanguage(patch.language);
    } else if (el.dataset.accountSetting) {
      await saveAccount(el.dataset.plat, S.readAccountField(el));
    } else if ("connection" in el.dataset) {
      el.form.dataset.kind = el.value;
    } else if (el.dataset.enablePlatform) {
      await saveConfig({ enabled_platforms: { [el.dataset.enablePlatform]: el.checked } });
    } else if (el.dataset.dataMode) {
      await saveConfig({ platform_data_modes: { [el.dataset.dataMode]: el.value } });
    } else if (el.dataset.steamGame) {
      state.steam.picked[el.checked ? "add" : "delete"](el.dataset.steamGame);
      V.renderSteam();
    } else if (el.name === "priority_mode") {
      await saveConfig({ priority_mode: el.value });
    } else if (el.matches("[data-import-file]") && el.files[0]) {
      el.form.elements.content.value = await el.files[0].text();
    }
  });

  // --- Sıralama: sürükle bırak (oklar klavye ve dokunmatik için) ---
  let dragFrom = -1;
  const clearDrop = () => document.querySelectorAll(".drop-before, .drop-after").forEach((el) => el.classList.remove("drop-before", "drop-after"));

  $("gamesList").addEventListener("dragstart", (ev) => {
    const card = ev.target.closest(".ranked");
    if (!card) return;
    dragFrom = Number(card.dataset.index);
    state.dragging = true;
    card.classList.add("dragging");
    ev.dataTransfer.effectAllowed = "move";
    ev.dataTransfer.setData("text/plain", card.dataset.key || "");
    ev.dataTransfer.setDragImage(card, 20, 20);
  });
  $("gamesList").addEventListener("dragover", (ev) => {
    const card = ev.target.closest(".ranked");
    if (!card || dragFrom < 0) return;
    ev.preventDefault();
    clearDrop();
    const box = card.getBoundingClientRect();
    card.classList.add(ev.clientY < box.top + box.height / 2 ? "drop-before" : "drop-after");
  });
  $("gamesList").addEventListener("drop", (ev) => {
    const card = ev.target.closest(".ranked");
    if (!card || dragFrom < 0) return;
    ev.preventDefault();
    const target = Number(card.dataset.index) + (card.classList.contains("drop-after") ? 1 : 0);
    const from = dragFrom;
    endDrag();
    moveGame(from, target > from ? target - 1 : target);
  });
  function endDrag() {
    dragFrom = -1;
    state.dragging = false;
    clearDrop();
    document.querySelectorAll(".dragging").forEach((el) => el.classList.remove("dragging"));
  }
  $("gamesList").addEventListener("dragend", () => {
    endDrag();
    if (state.page === "games") V.renderGames();
  });

  // --- Tekil düğme ve filtreler ---
  function toggleBell(open = $("bellPanel").classList.contains("hidden")) {
    $("bellPanel").classList.toggle("hidden", !open);
    $("btnBell").setAttribute("aria-expanded", String(open));
  }
  const guarded = (fn) => async () => {
    try {
      await fn();
    } catch (err) {
      toast(err.message, "err");
    }
  };

  $("btnBell").addEventListener("click", () => toggleBell());
  $("btnThemeToggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    applyTheme(next);
    if (state.snapshot) saveConfig({ theme: next }, t(`theme_${next}`));
  });
  $("btnPanelLogout").addEventListener("click", lockPanel);
  $("btnView").addEventListener("click", () => applyView(!$("btnView").dataset.computer));
  $("btnToggleAll").addEventListener("click", guarded(async () => {
    if (!V.config().watching_enabled) {
      await saveConfig({ watching_enabled: true });
      return;
    }
    if (state.snapshot.any_running) {
      await post("/api/miner/stop");
      toast(t("all_stopped"));
      return;
    }
    const res = await post("/api/miner/start");
    const started = Object.entries(res.results || {}).filter(([, v]) => v === "baslatildi").map(([k]) => V.platName(k));
    if (started.length) toast(t("started", { name: started.join(", ") }), "ok");
    else {
      toast(t("no_account_to_start"), "err");
      go("settings/accounts");
    }
  }));
  $("btnReloadChannels").addEventListener("click", loadChannels);
  $("btnQueueToggle").addEventListener("click", guarded(async () => {
    if (state.snapshot.queue_running) {
      await post("/api/queue/stop", {});
      return;
    }
    const res = await post("/api/queue/start", {});
    if (!Object.values(res.results || {}).includes("baslatildi")) toast(t("queue_nothing"), "err");
  }));
  $("btnModalAddAll").addEventListener("click", guarded(async () => {
    const camp = state.modalCampaign;
    const res = await post("/api/queue/add-campaign", { platform: camp.platform, campaign_id: camp.id, target_minutes: Number($("modalQueueMinutes").value || 0) });
    toast(t("queued", { name: t("n_channels", { n: res.count }) }), "ok");
    closeModal();
  }));
  document.querySelectorAll("[data-dialog]").forEach((el) => el.addEventListener("click", (ev) => { if (ev.target === el && !L.isOpen()) closeModal(); }));
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || L.isOpen()) return; // yarım kalan giriş yanlışlıkla kapanmasın
    closeModal();
    toggleBell(false);
  });
  $("btnResetSubRewards").addEventListener("click", guarded(async () => {
    await post("/api/sub-rewards/reset");
    await loadSubRewards();
  }));
  $("btnClearLogs").addEventListener("click", guarded(async () => {
    await post("/api/logs/clear");
    state.logs = [];
    V.renderLogs();
  }));

  const onInput = (id, fn) => $(id).addEventListener("input", (ev) => fn(ev.target));
  onInput("discoverSearch", (el) => setDiscover({ search: el.value }));
  onInput("discoverHideAdded", (el) => setDiscover({ hideAdded: el.checked }));
  onInput("discoverLinkedOnly", (el) => setDiscover({ linkedOnly: el.checked }));
  onInput("discoverChannelOnly", (el) => setDiscover({ channelOnly: el.checked }));
  onInput("modalChannelSearch", () => V.renderCampaignChannels());
  $("discoverMore").addEventListener("click", () => setDiscover({ limit: state.discover.limit + V.DISCOVER_PAGE }));
  onInput("steamSearch", (el) => { state.steam.search = el.value; V.renderSteam(); });
  onInput("steamOnlyDrops", (el) => { state.steam.onlyDrops = el.checked; V.renderSteam(); });
  onInput("channelsSearch", (el) => { state.channelFilter.search = el.value; V.renderChannels(); });
  onInput("channelsLiveOnly", (el) => { state.channelFilter.liveOnly = el.checked; V.renderChannels(); });
  onInput("subFilterMatchedOnly", (el) => { state.subFilter.matchedOnly = el.checked; V.renderInventory(); });
  onInput("subFilterShowDismissed", (el) => { state.subFilter.showDismissed = el.checked; loadSubRewards(); });
  onInput("logFilterPlatform", (el) => { state.logFilter.platform = el.value; V.renderLogs(); });
  onInput("logFilterLevel", (el) => { state.logFilter.level = el.value; V.renderLogs(); });
  onInput("logSearch", (el) => { state.logFilter.search = el.value; V.renderLogs(); });

  // Yüklenemeyen görselin yerine kartın baş harfi / simgesi kalır
  document.addEventListener("error", (ev) => { if (ev.target.tagName === "IMG") ev.target.remove(); }, true);
  window.addEventListener("hashchange", route);
  setInterval(() => { if (!document.hidden) V.renderPage(); }, 30000); // "kaldı / önce" süreleri taze kalsın

  // --- Başlangıç ---
  async function start() {
    await loadAll();
    route();
    connect();
  }

  /** Telegram mini uygulaması: Telegram, açan kişiyi adresin sonuna ekleyip imzalar; bununla şifresiz girilir. */
  const launch = new URLSearchParams(location.hash.slice(1));
  const inTelegram = launch.has("tgWebAppData");

  function telegramApp() {
    const call = (event, data = {}) => window.TelegramWebviewProxy?.postEvent(`web_app_${event}`, JSON.stringify(data));
    const inset = { safe_area_changed: 0, content_safe_area_changed: 0 };
    const receiveEvent = (event, data) => {
      if (!(event in inset)) return;
      inset[event] = Number(data?.top) || 0;
      document.documentElement.style.setProperty("--app-top", `${inset.safe_area_changed + inset.content_safe_area_changed}px`);
    };
    window.TelegramGameProxy = { receiveEvent };
    window.TelegramGameProxy_receiveEvent = receiveEvent;
    window.Telegram = { WebView: { receiveEvent } };
    call("ready");
    call("expand");
    call("setup_swipe_behavior", { allow_vertical_swipe: false }); // sayfayı kaydırırken uygulama kapanmasın
    if (!["android", "android_x", "ios"].includes(launch.get("tgWebAppPlatform"))) call("request_fullscreen"); // bilgisayarda tam genişlik
    call("request_safe_area");
    call("request_content_safe_area");
  }

  async function telegramLogin() {
    try {
      await post("/api/panel-auth/telegram", { init_data: launch.get("tgWebAppData") });
      return "";
    } catch (err) {
      return err.message;
    }
  }

  async function boot() {
    fillIcons();
    if (inTelegram) {
      telegramApp();
      history.replaceState(null, "", location.pathname);
    }
    applyTheme(localStorage.getItem("sdm_theme"));
    i18n.applyDom();
    applyView(localStorage.getItem("sdm_view") === "computer");
    window.SDM.onPanelLocked(() => showLock());
    L.onDone((plat, user) => connected(plat, { account: { username: user } }));
    route();
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
    const refused = inTelegram ? await telegramLogin() : "";
    const auth = await loadSession();
    const query = new URLSearchParams(location.search);
    if (query.has("login_error")) history.replaceState(null, "", location.pathname + location.hash);
    if (auth?.enabled && !auth.authenticated) showLock(query.get("login_error") || refused);
    else await start();
  }

  boot();
})();
