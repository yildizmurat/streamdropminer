/* Ortak yardımcılar: biçimlendirme, simgeler, API çağrısı ve güvenli DOM güncelleme. */
(() => {
  "use strict";

  const i18n = window.SDM_I18N;
  const t = i18n.t;
  const $ = (id) => document.getElementById(id);

  const esc = (val) => String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");

  function safeUrl(val) {
    if (!val) return "";
    try {
      const u = new URL(String(val), location.href);
      return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : "";
    } catch {
      return "";
    }
  }

  /** Oyun adı anahtarı; motordaki `game_key` ile aynı kuralı uygular (noktalama ve ™ fark etmez). */
  const norm = (s) => {
    const text = String(s || "").trim().toLowerCase().replace(/[™®©'’`]/g, "");
    return text.replace(/[^\p{L}\p{N}]+/gu, " ").trim() || text;
  };

  function splitList(raw) {
    return String(raw || "").split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
  }

  // --- Simgeler (24×24, çizgisel) ---
  const ICONS = {
    home: '<path d="M4 11.5 12 5l8 6.5"/><path d="M6 10.5V19h12v-8.5"/>',
    compass: '<circle cx="12" cy="12" r="8.5"/><path d="m15.2 8.8-1.9 4.5-4.5 1.9 1.9-4.5z"/>',
    list: '<path d="M4 7h16M4 12h11M4 17h7"/>',
    radio: '<circle cx="12" cy="12" r="2"/><path d="M8.2 8.2a5.4 5.4 0 0 0 0 7.6M15.8 8.2a5.4 5.4 0 0 1 0 7.6M5.3 5.3a9.5 9.5 0 0 0 0 13.4M18.7 5.3a9.5 9.5 0 0 1 0 13.4"/>',
    box: '<path d="M4 8.5 12 4l8 4.5v7L12 20l-8-4.5z"/><path d="m4 8.5 8 4.5 8-4.5M12 13v7"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3.5v3M12 17.5v3M3.5 12h3M17.5 12h3M6 6l2.1 2.1M15.9 15.9 18 18M18 6l-2.1 2.1M8.1 15.9 6 18"/>',
    bell: '<path d="M6.5 16V11a5.5 5.5 0 0 1 11 0v5l1.5 2H5z"/><path d="M10 20.5h4"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4"/>',
    moon: '<path d="M19.5 14A8 8 0 0 1 10 4.5a8 8 0 1 0 9.500 9.500z"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    refresh: '<path d="M19 12a7 7 0 1 1-2.100-5"/><path d="M19.500 4v4h-4"/>',
    play: '<path d="M8 5.500v13l10.500-6.500z"/>',
    pause: '<path d="M9 6v12M15 6v12"/>',
    stop: '<rect x="6.500" y="6.500" width="11" height="11" rx="1.500"/>',
    pin: '<path d="M9 4h6l-1 6 3 3H7l3-3zM12 13v7"/>',
    x: '<path d="m6.500 6.500 11 11M17.500 6.500l-11 11"/>',
    up: '<path d="m7 14 5-5 5 5"/>',
    down: '<path d="m7 10 5 5 5-5"/>',
    grip: '<path d="M9 6h.01M9 12h.01M9 18h.01M15 6h.01M15 12h.01M15 18h.01" stroke-width="2.600"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.500-4.500"/>',
    external: '<path d="M13 5h6v6M19 5l-8 8M17 14v5H5V7h5"/>',
    hide: '<path d="M4 4l16 16M10 6.300A9 9 0 0 1 21 12a14 14 0 0 1-2.300 2.900M6.500 7.700A14 14 0 0 0 3 12c2.200 3.600 5.300 5.500 9 5.500a9 9 0 0 0 3.300-.6"/>',
    alert: '<path d="M12 4.500 3.500 19h17z"/><path d="M12 10v4M12 16.500h.01"/>',
    link: '<path d="M10 14a4 4 0 0 0 6 .4l2.500-2.500a4 4 0 0 0-5.700-5.700L11.500 7.500M14 10a4 4 0 0 0-6-.4l-2.500 2.500a4 4 0 0 0 5.700 5.700l1.300-1.300"/>',
    check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    reset: '<path d="M5 12a7 7 0 1 0 2.100-5"/><path d="M4.500 4v4h4"/>',
    gem: '<path d="M7 5h10l3.500 5L12 19.500 3.500 10z"/><path d="M3.500 10h17"/>',
    monitor: '<rect x="3.500" y="5" width="17" height="11" rx="1.500"/><path d="M9 20h6M12 16v4"/>',
    phone: '<rect x="7" y="3.500" width="10" height="17" rx="2"/><path d="M11 17.500h2"/>',
    bolt: '<path d="M13 3 6 13.500h5L10 21l7-10.500h-5z"/>',
  };

  const icon = (name) =>
    `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;

  function fillIcons(root = document) {
    root.querySelectorAll("i[data-icon]").forEach((el) => {
      el.outerHTML = icon(el.dataset.icon);
    });
  }

  // --- Sayı, süre, tarih ---
  const num = (n) => new Intl.NumberFormat(i18n.getLang()).format(Number(n) || 0);

  function bytes(value) {
    let n = Number(value || 0);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i += 1;
    }
    const digits = i === 0 || n >= 100 ? 0 : 1;
    return `${new Intl.NumberFormat(i18n.getLang(), { maximumFractionDigits: digits }).format(n)} ${units[i]}`;
  }

  /** Dakikayı en büyük iki birimle yazar: 3g 4sa, 2sa 26dk, 54dk */
  function duration(minutes) {
    const m = Math.max(0, Math.round(Number(minutes) || 0));
    const d = Math.floor(m / 1440);
    const h = Math.floor((m % 1440) / 60);
    const parts = [];
    if (d) parts.push(`${d}${t("u_d")}`);
    if (h) parts.push(`${h}${t("u_h")}`);
    if (!d && (m % 60 || !h)) parts.push(`${m % 60}${t("u_m")}`);
    return parts.join(" ");
  }

  const toDate = (iso) => {
    const d = iso ? new Date(iso) : null;
    return d && !Number.isNaN(d.getTime()) ? d : null;
  };

  const minutesUntil = (iso) => {
    const d = toDate(iso);
    return d ? (d.getTime() - Date.now()) / 60000 : null;
  };

  function day(iso) {
    const d = toDate(iso);
    return d ? new Intl.DateTimeFormat(i18n.getLang(), { day: "numeric", month: "short" }).format(d) : "";
  }

  function clock(iso, seconds = false) {
    const d = toDate(iso);
    if (!d) return "";
    const opts = { hour: "2-digit", minute: "2-digit", hour12: false };
    if (seconds) opts.second = "2-digit";
    return new Intl.DateTimeFormat(i18n.getLang(), opts).format(d);
  }

  function ago(iso) {
    const left = minutesUntil(iso);
    if (left === null) return "";
    const mins = Math.max(0, -left);
    return mins < 1 ? t("just_now") : t("ago", { time: duration(mins) });
  }

  // --- DOM ---
  const lastHtml = new WeakMap();
  const openDetails = new Set(); // açık bırakılan bölümler (data-keep); içerik yenilenince yine açık gelir

  function restoreDetails(root) {
    const kept = [...root.querySelectorAll("details[data-keep]")];
    if (root.matches("details[data-keep]")) kept.push(root);
    for (const el of kept) el.open = openDetails.has(el.dataset.keep);
  }
  document.addEventListener("toggle", (ev) => {
    const key = ev.target.dataset?.keep;
    if (key && ev.target.isConnected) openDetails[ev.target.open ? "add" : "delete"](key);
  }, true);

  /**
   * İçeriği yalnızca değiştiğinde yazar. Böylece canlı güncellemeler odağı, seçimi ve
   * yüklenmiş görselleri bozmaz; içinde yazı yazılan bölüm o an yenilenmez.
   */
  function setHtml(el, html, force = false) {
    if (!el || lastHtml.get(el) === html) return false;
    const focused = document.activeElement;
    const inside = focused && focused !== el && el.contains(focused) ? focused : null;
    if (!force && inside && /^(INPUT|TEXTAREA|SELECT)$/.test(inside.tagName) && inside.type !== "checkbox" && inside.type !== "radio") {
      return false;
    }
    const focusKey = inside?.dataset.fk;
    el.innerHTML = html;
    lastHtml.set(el, html);
    restoreDetails(el);
    if (focusKey) el.querySelector(`[data-fk="${CSS.escape(focusKey)}"]`)?.focus();
    return true;
  }

  /**
   * Kart listesini anahtara göre günceller: değişmeyen kartlar yerinde kalır, böylece
   * görseller yeniden yüklenmez ve açık/odaklı kartlar bozulmaz. items: [anahtar, html][]
   */
  function setList(el, items, emptyHtml = "") {
    if (!items.length) {
      setHtml(el, emptyHtml);
      return;
    }
    if (lastHtml.has(el)) resetHtml(el);
    const old = new Map([...el.children].map((node) => [node.dataset.key, node]));
    items.forEach(([key, html], i) => {
      let node = old.get(key);
      old.delete(key);
      const typing = node && node.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
      if (!node || (lastHtml.get(node) !== html && !typing)) {
        const tpl = document.createElement("template");
        tpl.innerHTML = html.trim();
        const fresh = tpl.content.firstElementChild;
        fresh.dataset.key = key;
        lastHtml.set(fresh, html);
        restoreDetails(fresh);
        if (node) {
          const focusKey = node.contains(document.activeElement) ? document.activeElement.dataset.fk : "";
          node.replaceWith(fresh);
          if (focusKey) fresh.querySelector(`[data-fk="${CSS.escape(focusKey)}"]`)?.focus();
        }
        node = fresh;
      }
      if (el.children[i] !== node) el.insertBefore(node, el.children[i] || null);
    });
    old.forEach((node) => node.remove());
  }

  function resetHtml(el) {
    lastHtml.delete(el);
    el.innerHTML = "";
  }

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast toast-${kind}`;
    el.textContent = message;
    const box = $("toastContainer");
    box.appendChild(el);
    while (box.children.length > 4) box.firstElementChild.remove();
    setTimeout(() => el.remove(), kind === "err" ? 7000 : 3800);
  }

  // --- Pencereler ---
  let opener = null; // pencere kapanınca odak, onu açan düğmeye döner

  function openModal(id) {
    if ($(id).classList.contains("hidden")) opener = document.activeElement;
    $(id).classList.remove("hidden");
    $(id).querySelector("[data-action='close-modal'], [data-action='web-login-close']").focus();
  }

  function closeModal() {
    const open = [...document.querySelectorAll("[data-dialog]:not(.hidden)")];
    open.forEach((el) => el.classList.add("hidden"));
    if (open.length && opener?.isConnected) opener.focus();
  }

  /** Sekme tuşu açık pencerenin dışına çıkmaz. */
  document.addEventListener("keydown", (ev) => {
    const dialog = ev.key === "Tab" && document.querySelector("[data-dialog]:not(.hidden)");
    if (!dialog) return;
    const items = [...dialog.querySelectorAll("a[href], button, input, select, textarea")].filter((el) => !el.disabled && el.getClientRects().length);
    const edge = ev.shiftKey ? items[0] : items.at(-1);
    if (document.activeElement !== edge && dialog.contains(document.activeElement)) return;
    ev.preventDefault();
    (ev.shiftKey ? items.at(-1) : items[0])?.focus();
  });

  let onLocked = () => {};

  async function api(path, options = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      ...options,
    }).catch(() => { throw new Error(t("server_unreachable")); });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401 && data.panel_auth_required) onLocked();
      throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
    }
    return data;
  }

  const post = (path, body) => api(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

  window.SDM = {
    t, i18n, $, esc, safeUrl, norm, splitList, icon, fillIcons, num, bytes, duration, toDate, minutesUntil, day, clock,
    ago, setHtml, setList, resetHtml, toast, api, post, openDetails, openModal, closeModal,
    onPanelLocked: (fn) => { onLocked = fn; },
    lockPanel: () => onLocked(),
  };
})();
