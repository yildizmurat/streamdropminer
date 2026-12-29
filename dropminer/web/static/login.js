/* Panelin içindeki giriş penceresi: programın çalıştığı cihazda açılan tarayıcının görüntüsünü gösterir, hareketleri ona iletir. */
(() => {
  "use strict";

  const { t, $, esc, setHtml, toast, openModal, closeModal } = window.SDM;
  const V = window.SDM_VIEWS;

  const KEYS = new Set(["Enter", "Backspace", "Tab", "Delete", "Home", "End", "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"]);
  const SEND_GAP = 50; // ms; sürükleme ve kaydırma toplanarak gönderilir
  const MAX_RETRIES = 10;
  const stage = $("webLoginStage");
  const screen = $("webLoginScreen");
  const text = $("webLoginText");
  const FINAL = ["done", "error"];

  let socket = null;
  let plat = "";
  let status = "";
  let retries = 0;
  let retryTimer = null;
  let sentWidth = 0;
  let onDone = () => {};

  const isOpen = () => !$("webLoginModal").classList.contains("hidden");
  const send = (message) => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message)); };

  function show(state, message = "") {
    status = state;
    const waiting = { opening: "web_login_opening", checking: "web_login_checking", lost: "web_login_lost" }[state];
    $("webLoginCover").classList.toggle("hidden", state === "ready");
    $("webLoginCover").classList.toggle("seen", state === "checking" || state === "lost"); // görüntü arkada kalır
    setHtml($("webLoginCover"), state === "error"
      ? `<p>${esc(message)}</p><div class="actions"><button type="button" class="btn btn-primary btn-sm" data-action="web-login-retry">${esc(t("remote_retry"))}</button><button type="button" class="btn btn-sm" data-action="web-login-other">${esc(t("other_logins"))}</button></div>`
      : waiting ? `<p>${esc(t(waiting))}</p>` : "", true);
    if (state === "ready" && message) toast(message, "err");
  }

  function sendSize() {
    sentWidth = stage.clientWidth;
    send({ t: "size", w: sentWidth, h: stage.clientHeight, s: window.devicePixelRatio || 1 });
  }

  function disconnect() {
    clearTimeout(retryTimer);
    if (!socket) return;
    socket.onclose = null;
    socket.close();
    socket = null;
  }

  function connect() {
    disconnect();
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/login/${encodeURIComponent(plat)}`);
    ws.binaryType = "blob";
    socket = ws;
    ws.onopen = () => { retries = 0; sendSize(); };
    ws.onmessage = (ev) => (ev.data instanceof Blob ? draw(ev.data) : receive(JSON.parse(ev.data)));
    ws.onclose = (ev) => {
      socket = null;
      if (ev.code === 4401) {
        closeModal();
        window.SDM.lockPanel();
      } else if (!FINAL.includes(status)) reconnectSoon();
    };
  }

  /** Kullanıcı doğrulama kodu için başka uygulamaya geçince bağlantı kopabilir; pencere bir süre açık bekler. */
  function reconnectSoon() {
    if (retries >= MAX_RETRIES) {
      show("error", t("server_unreachable"));
      return;
    }
    retries += 1;
    show("lost");
    retryTimer = setTimeout(connect, 2000);
  }

  function receive(message) {
    if (message.type === "field") {
      text.type = message.kind === "password" ? "password" : "text";
      return;
    }
    $("webLoginHost").textContent = message.host || "";
    if (message.state === "done") {
      const name = plat;
      status = "done";
      close();
      onDone(name, message.message);
      return;
    }
    show(message.state, message.message);
  }

  let drawing = Promise.resolve();
  function draw(blob) {
    drawing = drawing.then(() => createImageBitmap(blob)).then((image) => {
      if (screen.width !== image.width || screen.height !== image.height) Object.assign(screen, { width: image.width, height: image.height });
      screen.getContext("2d").drawImage(image, 0, 0);
      image.close();
    }).catch(() => {}); // yarım kalan görüntünün yerine bir sonraki gelir
  }

  function open(platform) {
    plat = platform;
    retries = 0;
    text.value = "";
    text.type = "text";
    screen.getContext("2d").clearRect(0, 0, screen.width, screen.height);
    $("webLoginTitle").textContent = t("web_login_title", { name: V.platName(platform) });
    $("webLoginHost").textContent = "";
    openModal("webLoginModal");
    if (!V.state.snapshot.web_login_available) {
      show("error", t("web_login_missing", { cmd: "sudo apt install chromium xvfb" }));
      return;
    }
    show("opening");
    connect();
  }

  function close() {
    if (!FINAL.includes(status)) send({ t: "close" });
    disconnect();
    text.value = "";
    closeModal();
  }

  // --- Fare ve dokunma ---
  let pending = null;
  let pendingTimer = null;
  let press = null;
  let click = { at: 0, x: 0, y: 0, count: 0 };

  function point(ev) {
    const box = screen.getBoundingClientRect();
    return { x: (ev.clientX - box.left) / box.width, y: (ev.clientY - box.top) / box.height };
  }

  function flush() {
    clearTimeout(pendingTimer);
    pendingTimer = null;
    if (pending) send(pending);
    pending = null;
  }

  function later(message) {
    const same = pending?.k === "wheel" && message.k === "wheel";
    pending = same ? { ...message, dx: pending.dx + message.dx, dy: pending.dy + message.dy } : message;
    pendingTimer ??= setTimeout(flush, SEND_GAP);
  }

  function button(kind, ev) {
    flush();
    if (kind === "down") {
      const again = ev.timeStamp - click.at < 450 && Math.hypot(ev.clientX - click.x, ev.clientY - click.y) < 6;
      click = { at: ev.timeStamp, x: ev.clientX, y: ev.clientY, count: again ? click.count + 1 : 1 };
    }
    send({ t: "mouse", k: kind, ...point(ev), n: click.count });
  }

  screen.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0 || !ev.isPrimary) return;
    ev.preventDefault();
    stage.focus({ preventScroll: true });
    screen.setPointerCapture(ev.pointerId);
    press = { touch: ev.pointerType !== "mouse", scrolling: false, x: ev.clientX, y: ev.clientY };
    if (!press.touch) button("down", ev);
  });
  screen.addEventListener("pointermove", (ev) => {
    if (!press?.touch) {
      later({ t: "mouse", k: "move", ...point(ev) });
      return;
    }
    if (!ev.isPrimary) return;
    if (!press.scrolling && Math.hypot(ev.clientX - press.x, ev.clientY - press.y) < 9) return;
    press.scrolling = true;
    later({ t: "mouse", k: "wheel", ...point(ev), dx: press.x - ev.clientX, dy: press.y - ev.clientY });
    Object.assign(press, { x: ev.clientX, y: ev.clientY });
  });
  screen.addEventListener("pointerup", (ev) => {
    if (!press || !ev.isPrimary) return;
    const tapped = press.touch && !press.scrolling;
    if (tapped) {
      send({ t: "mouse", k: "move", ...point(ev) });
      button("down", ev);
    }
    if (tapped || !press.touch) button("up", ev);
    press = null;
  });
  screen.addEventListener("pointercancel", () => { press = null; });
  screen.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const unit = ev.deltaMode === 1 ? 32 : 1;
    later({ t: "mouse", k: "wheel", ...point(ev), dx: ev.deltaX * unit, dy: ev.deltaY * unit });
  }, { passive: false });

  // --- Klavye: bilgisayarda doğrudan resmin üstünde, telefonda alttaki kutudan yazılır ---
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.stopPropagation();
      $("webLoginModal").querySelector('[data-action="web-login-close"]').focus();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && !ev.getModifierState("AltGraph")) return;
    if (KEYS.has(ev.key)) send({ t: "key", k: ev.key });
    else if (ev.key.length === 1) send({ t: "text", v: ev.key });
    else return;
    ev.preventDefault();
    ev.stopPropagation();
  });
  document.addEventListener("paste", (ev) => {
    if (document.activeElement !== stage) return;
    ev.preventDefault();
    send({ t: "text", v: ev.clipboardData.getData("text").trim() });
  });
  $("webLoginType").addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (text.value) send({ t: "text", v: text.value });
    else send({ t: "key", k: "Enter" });
    text.value = "";
  });

  // Ekran klavyesi yalnızca yüksekliği değiştirir; sayfa o sırada yeniden boyutlanıp yazılanı kaydırmasın
  new ResizeObserver(() => { if (isOpen() && stage.clientWidth && stage.clientWidth !== sentWidth) sendSize(); }).observe(stage);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !isOpen() || socket || FINAL.includes(status)) return;
    retries = 0;
    connect();
  });

  window.SDM_LOGIN = { open, close, send, isOpen, retry: () => open(plat), onDone: (fn) => { onDone = fn; } };
})();
