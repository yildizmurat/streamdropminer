/* Ayarlar sayfası: alanlar aşağıdaki şemadan çizilir ve değiştiği anda kaydedilir. */
(() => {
  "use strict";

  const { t, i18n, $, esc, splitList, icon, clock, setHtml, bytes, duration } = window.SDM;
  const V = window.SDM_VIEWS;

  const toggle = (key) => ({ key, type: "toggle" });
  const number = (key, min, max, unit) => ({ key, type: "number", min, max, unit });
  const text = (key, placeholder = "", type = "text") => ({ key, type, placeholder });
  const time = (key) => ({ key, type: "time" });
  const list = (key, placeholder = "", extra = {}) => ({ key, type: "list", placeholder, ...extra });
  const select = (key, options) => ({ key, type: "select", options });

  // Saat dilimleri tarayıcının bildiği adlardan gelir; boş değer bilgisayarın saatidir
  const ZONES = [["", "opt_tz_local"], ...(Intl.supportedValuesOf?.("timeZone") || []).map((z) => [z, z.replaceAll("_", " ")])];

  const SECTIONS = {
    general: [
      ["appearance", [
        { key: "language", type: "select", options: i18n.LANGUAGES.map((l) => [l.code, l.label]) },
        select("theme", [["dark", "theme_dark"], ["light", "theme_light"]]),
      ]],
      ["mining", [
        toggle("watching_enabled"),
        toggle("auto_start_mining"),
        toggle("auto_claim"),
        toggle("daily_claim_sweep"),
        toggle("only_listed_games"),
        toggle("skip_unlinked_campaigns"),
        toggle("multi_drop"),
        select("multi_game", [["off", "opt_multi_game_off"], ["turns", "opt_multi_game_turns"], ["two", "opt_multi_game_two"]]),
        number("multi_game_minutes", 15, 240, "u_min"),
        toggle("skip_unfinishable"),
        toggle("auto_claim_channel_points"),
        toggle("include_badges_emotes"),
        toggle("simultaneous_mining"),
      ]],
      ["sleep", [toggle("sleep_enabled"), time("sleep_start"), time("sleep_end"), select("timezone", ZONES)]],
      ["switching", [
        toggle("realtime_updates"),
        toggle("preempt_higher_priority"),
        toggle("available_drops_check"),
        number("online_delay_seconds", 0, 600, "u_sec"),
        number("stall_rotate_minutes", 3, 60, "u_min"),
        number("refresh_interval_minutes", 3, 120, "u_min"),
        number("progress_poll_seconds", 30, 300, "u_sec"),
        number("connection_quality", 1, 6),
        list("broadcaster_languages", "TR, EN", { upper: true, inline: true }),
      ]],
    ],
    watching: [
      ["quota", [
        select("data_mode", [["zero", "opt_data_zero"], ["lowest", "opt_data_lowest"]]),
        { key: "platform_data_modes", type: "data-modes" },
        { key: "reference_bitrate_mbps", type: "select", numeric: true, options: [["3", "720p · 3 Mbps"], ["6", "1080p60 · 6 Mbps"], ["8", "1080p60 · 8 Mbps"]] },
        { key: "quota_table", type: "quota" },
      ]],
      ["Twitch", [
        select("twitch_watch_mode", [["hls_head", "opt_hls_head"], ["hls_head_and_spade", "opt_hls_spade"]]),
        select("twitch_drop_scope", [["streamers_first", "opt_scope_first"], ["all", "opt_scope_mixed"], ["streamers_only", "opt_scope_only"], ["general_only", "opt_scope_general"]]),
        number("twitch_watch_interval_seconds", 15, 60, "u_sec"),
        toggle("twitch_second_channel"),
        toggle("twitch_watch_streaks"),
        toggle("twitch_follow_raids"),
        toggle("twitch_collect_codes"),
      ]],
      ["Kick", [
        select("kick_watch_mode", [["ws_hls", "opt_ws_hls"], ["browser_lite", "opt_browser_lite"]]),
        select("kick_drop_scope", [["all", "opt_scope_all"], ["streamers_first", "opt_scope_first"], ["streamers_only", "opt_scope_only"], ["general_only", "opt_scope_general"]]),
        number("kick_heartbeat_interval_seconds", 15, 90, "u_sec"),
        toggle("kick_daily_reward"),
      ]],
      ["kick_lite", [
        toggle("kick_browser_enforce_mute"),
        toggle("kick_browser_hide_player"),
        toggle("kick_browser_mini_player"),
        toggle("kick_browser_persistent_profile"),
      ]],
    ],
    platforms: [
      ["enabled_platforms", [{ key: "enabled_platforms", type: "platforms" }]],
      ["watchlists", [
        list("steam_watch_ids", "76561198…"),
        list("youtube_watch_channels", "@valorantesports", { presets: [["@valorantesports", "VALORANT"], ["@lolesports", "LoL Esports"], ["@BrawlStarsEsports", "Brawl Stars"], ["@PUBGEsports", "PUBG Esports"]] }),
        list("soop_watch_channels"),
        list("vkvideo_watch_channels", "live.vkvideo.ru/…"),
        list("bilibili_watch_rooms", "6, 7734200"),
        list("douyu_watch_rooms", "138243"),
        list("facebook_watch_channels", "FacebookGaming"),
      ]],
    ],
    notifications: [
      ["notifications", [
        toggle("desktop_notifications"),
        text("discord_webhook_url", "https://discord.com/api/webhooks/…", "url"),
        text("ntfy_url", "https://ntfy.sh/…", "url"),
        text("ntfy_token", "tk_…", "password"),
        text("json_webhook_url", "https://…", "url"),
        { key: "test_notification", type: "button", action: "test-notification", label: "btn_test_notification" },
      ]],
      ["telegram", [
        text("telegram_bot_token", "123456:ABC-DEF…", "password"),
        { key: "telegram_link", type: "telegram" },
        toggle("telegram_commands"),
        { key: "telegram_users", type: "telegram-users" },
        text("telegram_chat_id", "123456789"),
      ]],
      ["daily_summary", [toggle("daily_summary"), time("daily_summary_time")]],
      ["sub_rewards", [toggle("remind_sub_rewards"), toggle("remind_sub_rewards_all_games")]],
    ],
    system: [
      ["startup", [toggle("autostart_os"), toggle("autostart_tray")]],
      ["remote", [
        { ...toggle("remote_access"), blocked: (on) => !on && !V.state.snapshot.remote?.ready },
        { key: "remote_panel", type: "remote" },
        text("tunnel_token", "eyJ…", "password"),
        number("tunnel_port", 1024, 65535),
      ]],
      ["network", [text("proxy_url", "http://127.0.0.1:8080")]],
      ["checkup", [{ key: "checkup", type: "checkup" }]],
      ["diagnostics", [
        select("log_level", ["DEBUG", "INFO", "WARNING", "ERROR"].map((v) => [v, v])),
        toggle("log_to_file"),
        { key: "debug_dump", type: "button", action: "debug-dump", label: "btn_download" },
        { key: "reset_stats", type: "button", action: "reset-stats", label: "btn_reset" },
      ]],
    ],
  };

  const NAV = ["accounts", "general", "watching", "platforms", "notifications", "system", "logs"];
  const FIELDS = new Map(Object.values(SECTIONS).flat().flatMap(([, fields]) => fields).map((f) => [f.key, f]));

  const autoClaimed = () => V.platforms().filter((p) => p.slot === 1 && (p.capabilities || []).includes("auto_claim")).map((p) => p.display_name).join(", ");

  // Yalnızca çevirisi olan ipuçları gösterilir
  function hint(key) {
    const id = `set_${key}_hint`;
    const val = t(id, key === "auto_claim" ? { platforms: autoClaimed() } : {});
    return val === id ? "" : val;
  }

  const optionLabel = (label) => (/^(opt|theme)_/.test(label) ? t(label) : label);

  function control(f, value) {
    const attrs = `id="cfg-${f.key}" data-fk="cfg-${f.key}" data-setting="${f.key}"`;
    switch (f.type) {
      case "toggle":
        return `<input type="checkbox" class="switch" role="switch" ${attrs} ${value ? "checked" : ""} ${f.blocked?.(value) ? "disabled" : ""} />`;
      case "number":
        return `<span class="with-unit"><input type="number" class="input input-num" ${attrs} min="${f.min}" max="${f.max}" step="1" required value="${esc(value)}" />${f.unit ? `<span class="muted small">${esc(t(f.unit))}</span>` : ""}</span>`;
      case "select": {
        const current = f.numeric ? String(Math.round(value)) : String(value);
        const options = f.options.some(([v]) => v === current) ? f.options : [[current, current], ...f.options];
        return `<select class="input" ${attrs}>${options.map(([v, l]) => `<option value="${esc(v)}" ${v === current ? "selected" : ""}>${esc(optionLabel(l))}</option>`).join("")}</select>`;
      }
      case "list": {
        const items = value || [];
        if (f.inline) return `<input type="text" class="input" ${attrs} value="${esc(items.join(", "))}" placeholder="${esc(f.placeholder)}" />`;
        const presets = (f.presets || []).filter(([v]) => !items.some((x) => x.toLowerCase() === v.toLowerCase()));
        return `<div class="field-wide"><textarea class="input" rows="${Math.min(6, Math.max(2, items.length))}" ${attrs} placeholder="${esc(f.placeholder)}">${esc(items.join("\n"))}</textarea>
          ${presets.length ? `<div class="chips">${presets.map(([v, l]) => `<button type="button" class="btn btn-sm" data-action="preset" data-key="${f.key}" data-val="${esc(v)}">${icon("plus")}${esc(l)}</button>`).join("")}</div>` : ""}</div>`;
      }
      case "time":
        return `<input type="time" class="input input-time" ${attrs} required value="${esc(value)}" />`;
      case "platforms":
        return `<div class="platform-toggles">${V.basePlatforms().map((p) => `<label class="check">${V.mark(p.platform)}<span class="grow">${esc(p.display_name)}</span><input type="checkbox" class="switch" role="switch" data-fk="plat-${esc(p.platform)}" data-enable-platform="${esc(p.platform)}" ${p.enabled ? "checked" : ""} /></label>`).join("")}</div>`;
      case "data-modes":
        return dataModes();
      case "quota":
        return quotaTable();
      case "telegram":
        return telegramLink();
      case "telegram-users":
        return telegramUsers();
      case "remote":
        return remotePanel();
      case "checkup":
        return checkup();
      case "button":
        return `<button type="button" class="btn btn-sm" data-action="${f.action}">${esc(t(f.label))}</button>`;
      default:
        return `<input type="${f.type}" class="input" ${attrs} value="${esc(value)}" placeholder="${esc(f.placeholder)}" autocomplete="off" />`;
    }
  }

  /** Bot kurulumunun o anki adımı: bot oluşturma, sohbeti bağlama veya bağlantı durumu. */
  function telegramLink() {
    const cfg = V.config();
    const bot = V.state.snapshot.telegram || {};
    if (!cfg.telegram_bot_token) {
      return `<p class="muted small">${esc(t("tg_setup"))}</p><div>${V.link("https://t.me/BotFather", t("tg_open_botfather"), "btn btn-sm")}</div>`;
    }
    const error = bot.error ? `<div class="note note-danger">${esc(bot.error)}</div>` : "";
    if (bot.pairing) {
      return `${error}<div class="note login-code" role="status">
        <div>${esc(t("tg_pair_hint", { name: bot.username }))}</div>
        <output class="mono plain">/start ${esc(bot.pairing.code)}</output>
        <div class="actions">${V.link(bot.pairing.url, t("tg_open"), "btn btn-primary btn-sm")}
          <button type="button" class="btn btn-sm" data-action="copy-code" data-val="/start ${esc(bot.pairing.code)}">${esc(t("code_copy"))}</button>
          <span class="muted small">${esc(t("code_until", { time: clock(bot.pairing.expires_at) }))}</span></div></div>`;
    }
    const status = !cfg.telegram_chat_id ? `<span class="muted small">${esc(t("tg_not_linked"))}</span>`
      : bot.state === "connected" ? V.pill(t("tg_connected", { name: bot.username }), "ok")
        : V.pill(t(bot.state === "connecting" ? "tg_connecting" : "tg_alerts_only"));
    const notes = bot.state === "connected" ? ["tg_panel_hint", bot.joins_groups ? "tg_groups_open" : "tg_groups_closed"] : [];
    return `${error}<div class="telegram-link">${bot.error ? "" : status}
      <button type="button" class="btn btn-sm ${cfg.telegram_chat_id ? "" : "btn-primary"}" data-action="telegram-pair">${esc(t("tg_pair"))}</button></div>
      ${notes.map((key) => `<p class="muted small">${esc(t(key))}</p>`).join("")}`;
  }

  /** Bota yazabilen kişiler, izin bekleyenler ve kimlikle ekleme alanı. */
  function telegramUsers() {
    const cfg = V.config();
    const button = (action, id, label, extra = "") => `<button type="button" class="btn btn-sm ${extra}" data-action="${action}" data-uid="${esc(id)}">${esc(t(label))}</button>`;
    const row = (id, name, note, buttons) => `<li><span class="grow"><span>${esc(name || id)}</span> <span class="muted small mono">${esc(note)}</span></span><span class="actions">${buttons}</span></li>`;
    const allowed = Object.entries(cfg.telegram_allowed_users).map(([id, name]) => row(id, name, name ? id : "", button("telegram-remove", id, "btn_remove")));
    const requests = (V.state.snapshot.telegram?.requests || []).map((r) => row(r.id, r.name, [r.username && `@${r.username}`, r.name && r.id].filter(Boolean).join(" · "), button("telegram-allow", r.id, "tg_allow", "btn-primary") + button("telegram-dismiss", r.id, "tg_dismiss")));
    const field = (name, label, extra) => `<input type="text" class="input" name="${name}" data-fk="tg-user-${name}" placeholder="${esc(label)}" aria-label="${esc(label)}" autocomplete="off" ${extra} />`;
    return `<div><strong>${esc(t("tg_users"))}</strong><small>${esc(t("tg_users_hint"))}</small></div>
      ${allowed.length ? `<ul class="people">${allowed.join("")}</ul>` : `<p class="muted small">${esc(t("tg_users_empty"))}</p>`}
      ${requests.length ? `<div class="note" role="status"><strong>${esc(t("tg_requests"))}</strong><ul class="people">${requests.join("")}</ul></div>` : ""}
      <form class="inline-form people-form" data-form="telegram-user">
        ${field("id", t("tg_user_id"), `required inputmode="numeric" pattern="[1-9][0-9]{0,19}" title="${esc(t("tg_user_id_hint"))}"`)}
        ${field("name", t("tg_user_name"), 'maxlength="64"')}
        <button type="submit" class="btn btn-sm">${esc(t("btn_add"))}</button></form>
      <p class="muted small">${esc(t("tg_users_how"))}</p>`;
  }

  const CHECK_TONES = { error: "danger", warn: "warn", ok: "ok" };

  /** Hata denetimi: düğme ve son denetimin bulguları, en önemlisi üstte. */
  function checkup() {
    const { busy, result } = V.state.checkup;
    const lang = document.documentElement.lang === "tr" ? "tr" : "en"; // bulgular programdan bu iki dilde gelir
    const row = (f) => `<li class="finding">${V.pill(t(`check_${f.state}`), CHECK_TONES[f.state])}<span class="grow"><strong>${esc(f.title[lang])}</strong> <span class="muted">${esc(f.detail[lang])}</span></span></li>`;
    const c = result?.counts;
    const summary = !result ? "" : `<div role="status"><strong>${esc(c.error || c.warn ? t("check_summary", { errors: c.error, warnings: c.warn }) : t("check_clean"))}</strong> <span class="muted small">${esc(clock(result.checked_at))}</span></div><ul class="people">${result.findings.map(row).join("")}</ul>`;
    return `<p class="muted small">${esc(t("check_hint"))}</p>
      <div class="actions actions-start"><button type="button" class="btn btn-sm ${result ? "" : "btn-primary"}" data-action="checkup" ${busy ? "disabled" : ""}>${esc(t(busy ? "check_busy" : "btn_check"))}</button></div>${summary}`;
  }

  const MIN_PASSWORD = 10;

  /** Uzaktan erişim: cloudflared kurulumu, tünelin durumu, adresi ve panel şifresi. */
  function remotePanel() {
    const r = V.state.snapshot.remote || {};
    const on = V.config().remote_access;
    const restart = `<button type="button" class="btn btn-sm" data-action="remote-restart">${esc(t("remote_retry"))}</button>`;
    // Çalışan tüneli yeniden başlatmak bağlı olanları düşürür; ikinci tıklama istenir
    const restartLive = `<button type="button" class="btn btn-sm" data-action="remote-restart" data-confirm>${esc(t("remote_restart"))}</button>`;
    let status = "";
    if (!r.installed) {
      status = `<div class="note note-warn login-code"><div>${esc(t("remote_install", { cmd: "winget install --id Cloudflare.cloudflared" }))}</div>
        <div class="actions">${V.link("https://developers.cloudflare.com/tunnel/downloads/", t("remote_download"), "btn btn-sm")}${on ? restart : ""}</div></div>`;
    } else if (on && r.error) {
      status = `<div class="note note-danger login-code" role="alert"><div>${esc(r.error)}</div><div class="actions">${restart}</div></div>`;
    } else if (on && r.state === "connected") {
      status = `<div class="note login-code" role="status">
        <div>${V.pill(t("remote_on"), "ok")}</div>
        <output class="mono plain">${esc(r.url)}</output>
        <div class="actions">${V.link(r.url, t("remote_open"), "btn btn-primary btn-sm")}
          <button type="button" class="btn btn-sm" data-action="copy-address" data-val="${esc(r.url)}">${esc(t("remote_copy"))}</button>${restartLive}</div>
        ${r.named ? "" : `<div class="muted small">${esc(t("remote_quick_note"))}</div>`}</div>`;
    } else if (on) {
      status = `<div class="telegram-link">${V.pill(t("remote_starting"))}${restart}</div>`;
    }
    return status + remotePassword(r);
  }

  function remotePassword(r) {
    if (r.password === "env") return `<p class="muted small">${esc(t("remote_pw_env"))}</p>`;
    const field = (name, label, extra) => `<input type="password" class="input" name="${name}" data-fk="remote-${name}" required placeholder="${esc(label)}" aria-label="${esc(label)}" ${extra} />`;
    const form = `<form class="inline-form password-form" data-form="panel-password">
      ${r.password && V.state.session.enabled ? field("current", t("remote_pw_current"), 'autocomplete="current-password"') : ""}
      ${field("password", t("remote_pw_new"), `autocomplete="new-password" minlength="${MIN_PASSWORD}" maxlength="200"`)}
      <button type="submit" class="btn btn-sm ${r.ready ? "" : "btn-primary"}">${esc(t("remote_pw_save"))}</button></form>`;
    if (r.password) {
      return `<details data-keep="remote-password"><summary>${esc(t("remote_pw_change"))}</summary>
        <p class="muted small">${esc(t("remote_pw_change_hint"))}</p>${form}</details>`;
    }
    return `<div class="field-wide"><strong>${esc(t("panel_password"))}</strong><small>${esc(t("remote_pw_hint", { n: MIN_PASSWORD }))}</small>${form}</div>`;
  }

  /** Platform başına veri kullanımı; boş seçim genel ayarı izler. */
  function dataModes() {
    const cfg = V.config();
    const general = t("opt_data_general", { mode: t(`opt_data_${cfg.data_mode}`) });
    return `<div><strong>${esc(t("data_modes_title"))}</strong><small>${esc(t("data_modes_hint"))}</small></div><div class="platform-toggles data-modes">${V.basePlatforms().map((p) => {
      const id = `mode-${esc(p.platform)}`;
      const current = cfg.platform_data_modes[p.platform] || "";
      const choice = (p.capabilities || []).includes("lowest_quality")
        ? `<select class="input" id="${id}" data-fk="${id}" data-data-mode="${esc(p.platform)}">${[["", general], ["zero", t("opt_data_zero")], ["lowest", t("opt_data_lowest")]].map(([v, l]) => `<option value="${v}" ${v === current ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`
        : `<span class="muted small">${esc(t("data_signal_only"))}</span>`;
      return `<div class="data-mode">${V.mark(p.platform)}<label class="grow" for="${id}">${esc(p.display_name)}</label>${choice}</div>`;
    }).join("")}</div>`;
  }

  function quotaTable() {
    const all = V.state.snapshot.bandwidth.platforms || {};
    const rows = Object.entries(all).filter(([, b]) => b.total_bytes > 0);
    if (!rows.length) return `<span class="muted small">${esc(t("no_data_yet"))}</span>`;
    return `<table class="table"><thead><tr><th>${esc(t("platform"))}</th><th class="num">${esc(t("watched"))}</th><th class="num">${esc(t("stat_data"))}</th></tr></thead><tbody>${rows
      .map(([k, b]) => `<tr><td>${V.mark(k)} ${esc(V.platName(k))}</td><td class="num mono">${esc(duration((b.watch_seconds || 0) / 60))}</td><td class="num mono">${esc(bytes(b.total_bytes))}</td></tr>`).join("")}</tbody></table>`;
  }

  function fieldRow(f, cfg) {
    const wide = ["platforms", "quota"].includes(f.type) || (f.type === "list" && !f.inline);
    if (["platforms", "data-modes", "quota", "telegram", "telegram-users", "remote", "checkup"].includes(f.type)) return `<div class="setting wide">${control(f)}</div>`;
    const h = hint(f.key);
    return `<div class="setting ${wide ? "wide" : ""}"><label for="cfg-${f.key}"><strong>${esc(t(`set_${f.key}`))}</strong>${h ? `<small>${esc(h)}</small>` : ""}</label>${control(f, cfg[f.key])}</div>`;
  }

  function groupTitle(key) {
    const label = t(`group_${key}`);
    return label === `group_${key}` ? key : label;
  }

  let shownForm = "";

  function renderForms(section) {
    const cfg = V.config();
    const form = `${section}/${document.documentElement.lang}`;
    const changed = form !== shownForm; // Bölüm veya dil değiştiyse odaktaki alan yenilemeyi engellemez
    shownForm = form;
    setHtml($("settingsForms"), SECTIONS[section].map(([title, fields]) => `
      <section class="panel"><div class="panel-head"><h2>${esc(groupTitle(title))}</h2></div>${fields.map((f) => fieldRow(f, cfg)).join("")}</section>`).join(""), changed);
  }

  // --- Hesaplar ---
  const MODES = ["drops", "drops_points", "points"];

  /** Hesaba özel seçimler: ne toplanacağı, oyun listesi, atlanan oyunlar ve puan kanalları. */
  function accountPrefs(p) {
    const plat = esc(p.platform);
    const s = V.accountSettings(p.platform);
    const points = (p.capabilities || []).includes("channel_points");
    const attrs = (key) => `id="acc-${plat}-${key}" data-fk="acc-${plat}-${key}" data-account-setting="${key}" data-plat="${plat}"`;
    const row = (key, label, note, body) => `<div class="setting"><label for="acc-${plat}-${key}"><strong>${esc(label)}</strong>${note ? `<small>${esc(note)}</small>` : ""}</label>${body}</div>`;
    const choice = (key, items, value) => `<select class="input" ${attrs(key)}>${items.map(([v, l]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
    const listName = s.game_list || t("list_main");
    return `
      <details class="account-prefs" data-keep="prefs-${plat}">
        <summary>${esc(t("account_prefs"))} · ${esc([points && t(`acc_mode_${s.mode}`), listName].filter(Boolean).join(" · "))}</summary>
        ${points ? row("mode", t("acc_mode"), t("acc_mode_hint"), choice("mode", MODES.map((m) => [m, t(`acc_mode_${m}`)]), s.mode)) : ""}
        ${row("game_list", t("acc_list"), "", choice("game_list", [["", t("list_main")], ...Object.keys(V.gameLists()).map((n) => [n, n])], s.game_list))}
        ${row("skip", t("acc_skipped"), "", `<div class="field-wide">
          ${s.skipped_games.length ? `<div class="chips">${s.skipped_games.map((g) => `<span class="chip">${esc(g)}<button type="button" data-action="unskip-game" data-plat="${plat}" data-game="${esc(g)}" title="${esc(t("btn_remove"))}" aria-label="${esc(g)}: ${esc(t("btn_remove"))}">${icon("x")}</button></span>`).join("")}</div>` : ""}
          <form class="inline-form" data-form="skip-game" data-plat="${plat}"><input type="text" class="input" id="acc-${plat}-skip" name="game" list="discoveredGamesList" autocomplete="off" placeholder="${esc(t("hide_game_placeholder"))}" /><button type="submit" class="btn btn-sm">${esc(t("btn_add"))}</button></form></div>`)}
        ${points ? row("points_channels", t("acc_points_channels"), t("acc_points_channels_hint"), `<input type="text" class="input" ${attrs("points_channels")} value="${esc(s.points_channels.join(", "))}" autocomplete="off" />`) : ""}
      </details>`;
  }

  /** Hesabın internete hangi yoldan çıkacağı: genel ayar, proxy'siz, kendi proxy'si ya da kendi VPN'i. */
  function accountConnection(p) {
    const plat = esc(p.platform);
    const s = V.accountSettings(p.platform);
    const { available, saved, accounts } = V.state.snapshot.vpn;
    const tunnel = accounts[p.platform];
    const kinds = [["", t("conn_general")], ["direct", t("conn_direct")], ["proxy", t("conn_proxy")], ["vpn", t(available ? "conn_vpn" : "conn_vpn_missing")]];
    const state = tunnel ? V.pill(t(`vpn_${tunnel.state}`), { ready: "ok", error: "danger" }[tunnel.state] || "warn") : "";
    const seen = V.state.accountIps[p.platform];
    return `
      <details data-keep="net-${plat}">
        <summary>${esc(t("acc_connection"))} · ${esc(t(`conn_${s.connection || "general"}`))} ${state}</summary>
        <form class="account-net" data-form="account-connection" data-plat="${plat}" data-kind="${esc(s.connection)}" autocomplete="off">
          <label><span class="small">${esc(t("acc_connection"))}</span><select class="input" name="connection" data-connection>${kinds.map(([v, l]) => `<option value="${v}" ${v === s.connection ? "selected" : ""} ${v === "vpn" && !available && v !== s.connection ? "disabled" : ""}>${esc(l)}</option>`).join("")}</select></label>
          <label class="for-proxy"><span class="small">${esc(t("set_proxy_url"))}</span><input type="text" class="input" name="proxy_url" value="${esc(s.proxy_url)}" placeholder="socks5://user:password@host:1080" autocapitalize="off" spellcheck="false" /></label>
          <label class="for-vpn"><span class="small">${esc(t("acc_wireguard"))}</span><textarea class="input mono" name="wireguard" rows="5" spellcheck="false" placeholder="[Interface]&#10;PrivateKey = …"></textarea><span class="muted small">${esc(t(saved.includes(p.platform) ? "acc_wireguard_saved" : "acc_wireguard_hint"))}</span></label>
          ${tunnel?.error ? `<div class="note note-danger">${esc(tunnel.error)}</div>` : ""}
          <div class="inline-form"><button type="submit" class="btn btn-sm btn-primary">${esc(t("btn_save"))}</button><button type="button" class="btn btn-sm" data-action="account-ip" data-plat="${plat}">${esc(t("acc_ip_show"))}</button>${seen ? `<span class="mono small">${esc(seen)}</span>` : ""}</div>
          <p class="muted small">${esc(t("acc_connection_hint"))}</p>
        </form>
      </details>`;
  }

  /** Hesap alanının değerini API'nin beklediği biçimde verir. */
  function readAccountField(el) {
    const key = el.dataset.accountSetting;
    return { [key]: key === "points_channels" ? splitList(el.value) : el.value };
  }

  /** Platformun bütün hesapları bağlıysa yenisini eklemeye izin verir. */
  function addAccountRow(base) {
    const family = V.platforms().filter((p) => V.baseOf(p.platform) === base.platform);
    if (!family.every((p) => p.account.authenticated)) return null;
    return [`add-${base.platform}`, `<div><button type="button" class="btn btn-sm" data-action="account-new" data-plat="${esc(base.platform)}">${icon("plus")}${esc(t("add_account", { name: base.display_name }))}</button></div>`];
  }

  function accountCard(p) {
    const acc = p.account;
    const spec = p.login_spec || {};
    const plat = esc(p.platform);
    const fields = spec.fields || [{ name: "token", label: "Token" }];
    const browserBtn = V.loginButton(p, acc.authenticated ? "login_again" : "login_window");
    return `
      <article class="panel account-card">
        <div class="row">
          <div class="who">${V.mark(p.platform)}<div class="cell"><strong>${esc(p.display_name)}</strong><span class="muted small clip">${esc(acc.authenticated ? acc.username || "" : t(`tier_${p.tier}`))}</span></div></div>
          <span class="grow">${acc.authenticated ? V.pill(t("connected"), "ok") : ""}</span>
          <div class="actions">${V.hasCodeLogin(p) && !p.login_code ? V.codeButton(p) : ""}${browserBtn}
            ${acc.authenticated ? `<button type="button" class="btn btn-sm" data-action="auth-validate" data-plat="${plat}">${esc(t("btn_validate"))}</button><button type="button" class="btn btn-ghost btn-sm" data-action="auth-logout" data-plat="${plat}">${esc(t("btn_logout"))}</button>` : ""}
            ${p.slot > 1 ? `<button type="button" class="btn btn-ghost btn-sm" data-action="account-remove" data-plat="${plat}" data-confirm>${esc(t("account_remove"))}</button>` : ""}
          </div>
        </div>
        ${V.loginCode(p)}
        ${acc.error ? `<div class="note note-danger">${esc(acc.error)}</div>` : ""}
        ${acc.authenticated && p.tier !== "watchlist" ? accountPrefs(p) : ""}
        ${accountConnection(p)}
        <details data-keep="logins-${plat}">
          <summary>${esc(t("other_logins"))}</summary>
          <div class="login-ways">
            <form data-form="token" data-plat="${plat}">
              <h3>${esc(t("login_token"))}</h3>
              ${spec.steps?.length ? `<ol class="muted small">${spec.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}
              ${fields.map((f) => `<label><span class="small">${esc(f.label)}</span><input type="password" class="input" name="${esc(f.name)}" placeholder="${esc(f.placeholder || "")}" autocomplete="off" /></label>`).join("")}
              <button type="submit" class="btn btn-sm">${esc(t("btn_connect"))}</button>
            </form>
            <div>
              <h3>${esc(t("import_browser"))}</h3>
              <form class="inline-form" data-form="import-browser" data-plat="${plat}">
                <select class="input" name="browser" aria-label="${esc(t("import_browser"))}">${[["auto", t("automatic")], ["chrome", "Chrome"], ["edge", "Edge"], ["firefox", "Firefox"], ["brave", "Brave"], ["opera", "Opera"]].map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join("")}</select>
                <button type="submit" class="btn btn-sm">${esc(t("btn_import"))}</button>
              </form>
              <p class="muted small">${esc(t("import_browser_hint"))}</p>
              <h3>${esc(t("import_cookies_txt"))}</h3>
              <form data-form="import-text" data-plat="${plat}">
                <input type="file" accept=".txt,.json" data-import-file aria-label="${esc(t("import_cookies_txt"))}" />
                <textarea class="input" name="content" rows="3" placeholder="# Netscape HTTP Cookie File" aria-label="${esc(t("import_cookies_txt"))}"></textarea>
                <button type="submit" class="btn btn-sm">${esc(t("btn_import"))}</button>
              </form>
            </div>
          </div>
          ${acc.authenticated ? `<p class="muted small mono">${esc([acc.user_id && `ID ${acc.user_id}`, acc.last_verified_at && `${t("verified")} ${clock(acc.last_verified_at)}`].filter(Boolean).join(" · "))}</p>` : ""}
        </details>
      </article>`;
  }

  function render() {
    const view = NAV.includes(V.state.view) ? V.state.view : "accounts";
    setHtml($("settingsNav"), NAV.map((k) => `<a href="#/settings/${k}" ${k === view ? 'aria-current="page"' : ""}>${esc(t(`nav_set_${k}`))}</a>`).join(""));
    $("settingsForms").hidden = !SECTIONS[view];
    if (SECTIONS[view]) renderForms(view);
    else if (view === "logs") {
      setHtml($("logFilterPlatform"), `<option value="all">${esc(t("all_platforms"))}</option><option value="system">${esc(t("system"))}</option>${V.platforms().map((p) => `<option value="${esc(p.platform)}">${esc(p.display_name)}</option>`).join("")}`);
      $("logFilterPlatform").value = V.state.logFilter.platform;
      V.renderLogs();
    } else {
      const cards = V.basePlatforms().flatMap((base) => [
        ...V.platforms().filter((p) => V.baseOf(p.platform) === base.platform).map((p) => [p.platform, accountCard(p)]), addAccountRow(base)]);
      window.SDM.setList($("accountCards"), cards.filter(Boolean));
      setHtml($("discoveredGamesList"), (V.state.snapshot.discovered_games || []).map((g) => `<option value="${esc(g)}"></option>`).join(""));
      const card = [...$("accountCards").children].find((el) => el.dataset.key === V.state.focusAccount);
      if (card) {
        V.state.focusAccount = "";
        card.scrollIntoView({ block: "center" });
        card.classList.add("flash");
      }
    }
  }

  // --- İlk kurulum ---
  const WIZARD_STEPS = 3;

  function wizardStep(step) {
    const cfg = V.config();
    if (step === 1) {
      const rows = V.basePlatforms().filter((p) => ["twitch", "kick"].includes(p.platform)).map((p) => {
        const button = p.account.authenticated ? V.pill(p.account.username || t("connected"), "ok")
          : p.login_code ? "" : V.hasCodeLogin(p) ? V.codeButton(p) : V.loginButton(p);
        return `<div class="row">${V.mark(p.platform)}<strong class="grow">${esc(p.display_name)}</strong>${button}${V.loginCode(p)}</div>`;
      });
      return [t("wiz_accounts"), t("wiz_accounts_hint"), `
        <div class="wizard-list">${rows.join("")}</div>
        <label class="check"><span class="muted">${esc(t("set_language"))}</span>${control(FIELDS.get("language"), cfg.language)}</label>`];
    }
    if (step === 2) {
      return [t("wiz_games"), t("wiz_games_hint"), `
        <form class="search-add" data-form="wizard-game">${icon("search")}<input type="text" name="game" data-fk="wizard-game" list="discoveredGamesList" autocomplete="off" placeholder="${esc(t("add_game_placeholder"))}" aria-label="${esc(t("add_game_placeholder"))}" /><button type="submit" class="btn btn-sm">${esc(t("btn_add"))}</button></form>
        <div><button type="button" class="btn btn-sm" data-action="steam-open">${icon("plus")}${esc(t("steam_open"))}</button></div>
        ${cfg.priority_games.length ? `<div class="chips">${cfg.priority_games.map((g, i) => `<span class="chip"><span class="mono muted">${i + 1}</span>${esc(g)}<button type="button" data-action="game-toggle" data-game="${esc(g)}" title="${esc(t("btn_remove"))}" aria-label="${esc(g)}: ${esc(t("btn_remove"))}">${icon("x")}</button></span>`).join("")}</div>` : ""}`];
    }
    const options = ["only_listed_games", "skip_unlinked_campaigns", "auto_start_mining", "auto_claim", "desktop_notifications", "sleep_enabled"];
    return [t("wiz_options"), "", `<div class="wizard-list">${options.map((k) => fieldRow(FIELDS.get(k), cfg)).join("")}</div>`];
  }

  function renderWizard(force = false) {
    const open = V.config().setup_done === false;
    $("setupWizard").hidden = !open;
    if (!open) return;
    const step = V.state.wizardStep;
    const [title, note, body] = wizardStep(step);
    setHtml($("discoveredGamesList"), (V.state.snapshot.discovered_games || []).map((g) => `<option value="${esc(g)}"></option>`).join(""));
    setHtml($("wizardBody"), `
      <div class="wizard-head"><h2>${esc(title)}</h2><span class="muted small">${esc(t("wiz_title"))} · ${esc(t("wiz_step", { n: step, total: WIZARD_STEPS }))}</span></div>
      ${note ? `<p class="muted">${esc(note)}</p>` : ""}
      ${body}
      <div class="wizard-foot">
        <button type="button" class="btn btn-ghost" data-action="wizard-skip">${esc(t("btn_skip_setup"))}</button>
        ${step > 1 ? `<button type="button" class="btn" data-action="wizard-step" data-dir="-1">${esc(t("btn_back"))}</button>` : ""}
        ${step < WIZARD_STEPS
          ? `<button type="button" class="btn btn-primary" data-action="wizard-step" data-dir="1">${esc(t("btn_next"))}</button>`
          : `<button type="button" class="btn btn-primary" data-action="wizard-finish">${esc(t("btn_finish"))}</button>`}
      </div>`, force);
  }

  /** Bir ayar alanının değerini okur; geçersizse nedenini gösterir, kayıtlı değere döner ve null verir. */
  function readField(el) {
    const f = FIELDS.get(el.dataset.setting);
    if (!f) return null;
    if (!el.checkValidity()) {
      window.SDM.toast(el.validationMessage, "err");
      el.value = V.config()[f.key];
      return null;
    }
    let value = el.value.trim();
    if (f.type === "toggle") value = el.checked;
    else if (f.type === "number" || f.numeric) value = Number(value);
    else if (f.type === "list") value = splitList(f.upper ? value.toUpperCase() : value);
    return { [f.key]: value };
  }

  window.SDM_SETTINGS = { render, renderWizard, readField, readAccountField, NAV };
})();
