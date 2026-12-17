/*
 * Strike — модуль Element Web для ППОС ОНЕУ.
 *  • у шапці кімнат «Засідання»: кнопка панелі засідань, «Скликати засідання» (голові й секретарю),
 *    індикатор «● Запис», коли засідання записується;
 *  • автоматично довіряє віджету «Засідання» (без діалогів «Продовжити?» і «Підтвердити особу»);
 *  • ховає створення просторів, каталог кімнат і додавання інтеграцій (кімнати створює лише SPILKA);
 *  • «Домівка» — лише опис Strike: без списку кімнат і особистих розмов (і без бічної панелі зі списком);
 *    кімнату, відкриту з «Домівки» (сповіщення, посилання), показує в її просторі;
 *  • теми — лише «Як у системі», «Світла», «Темна» (власні теми Strike): вбудовані теми Element сховано, а «Як у системі»
 *    вмикає власні теми замість вбудованих;
 *  • значки біля аватарок (статус 💼, присутність) — без тла.
 * Без збірки: React береться з Element (window.React), як у вбудованих модулях.
 */
const React = window.React;
const h = React.createElement;
const CONFIG_KEY = "org.pposoneu.strike";
const MEETING_STATE = "org.pposoneu.strike.meeting";
const HIDDEN = new Set(["UIComponent.spaceCreation", "UIComponent.exploreRooms", "UIComponent.addIntegrations"]);
const HOME = "home-space";                 // ключ «Домівки» в Element (MetaSpace.Home)
const HOME_CONTEXT = "mx_space_context_" + HOME;
// відомі назви власних тем (до 04.12.2026 — «Strike» / «Strike (темна)») → світла чи темна
const KNOWN_THEMES = { "custom-Strike": "light", "custom-Strike (темна)": "dark", "custom-Світла": "light", "custom-Темна": "dark" };

const css = `
/* ── Стандарт dcentralized (SPILKA, VNESOK, PPOSwiki): прямі кути, Le Murmure у заголовках, акцент ліворуч ── */
:root { --strike-display: "Le Murmure", Cuprum, Roboto, system-ui, sans-serif; }
#matrixchat *:not([class*="avatar" i]):not([class*="presence" i]):not([class*="badge" i]):not([class*="toggle" i]):not([class*="radio" i]):not([class*="spinner" i]):not([class*="indicator" i]):not([class*="dot" i]):not([class*="Pill" i]):not(img):not(video):not(input[type="radio"]),
[id^="mx_Dialog"] *:not([class*="avatar" i]):not([class*="toggle" i]):not([class*="radio" i]):not([class*="badge" i]):not([class*="spinner" i]),
.mx_Dialog, .mx_Dialog_border, .mx_Dialog_lightbox,
.mx_ContextualMenu, .mx_ContextualMenu *:not([class*="avatar" i]), [role="menu"], [role="tooltip"],
.mx_AuthPage *:not([class*="avatar" i]) { border-radius: 0 !important; }
.mx_Dialog_title, .mx_Dialog_header h1, .mx_Heading_h1, .mx_Heading_h2, .mx_Heading_h3, .mx_Heading_h4,
.mx_AuthBody h1, .mx_AuthBody h2, .mx_HomePage h1, .mx_HomePage h2, .mx_HomePage h3,
.mx_SettingsTab_heading, .mx_SettingsSection_header h2, .mx_UserSettingsDialog .mx_TabbedView_tabLabel_text + h1,
.mx_RoomHeader_heading, .mx_RoomHeader .mx_RoomHeader_heading, .mx_SpaceRoomView h1, .mx_RightPanel h2 { font-family: var(--strike-display) !important; font-weight: 400 !important;
  letter-spacing: .03em; }
.mx_AuthBody h1, .mx_HomePage h1 { font-size: 2rem; }
/* активний пункт — смуга акценту ліворуч, як у меню SPILKA */
.mx_RoomTile_selected, [class*="RoomListItemView"][aria-selected="true"], .mx_SpaceButton_active,
.mx_TabbedView_tabLabel_active { box-shadow: inset 3px 0 0 var(--cpd-color-bg-accent-rest, #683993); }
.mx_AuthPage_modalBlur, .mx_AuthPage_modalContent { border-top: 3px solid #ad78e0; }
.mx_AuthHeaderLogo { width: 172px !important; max-width: 100%; padding: 0 !important; }
.mx_AuthHeaderLogo img { width: 100%; max-height: 120px; object-fit: contain; }
.cpd-theme-dark .mx_AuthHeaderLogo img,
.cpd-theme-dark .mx_HomePage_body img[src$="/logo.svg"] { content: url("/strike-assets/logo-on-dark.svg"); }

/* ── кнопки «Засідання» в шапці кімнати ── */
.strike-hdr { display: inline-flex; align-items: center; gap: 6px; margin-right: 4px; }
.strike-hdr button { font: inherit; font-size: 13px; line-height: 1; border-radius: 0; cursor: pointer;
  padding: 7px 12px; border: 1px solid var(--cpd-color-border-interactive-secondary, #c6cbd3);
  background: var(--cpd-color-bg-canvas-default, #fbfbfc); color: var(--cpd-color-text-primary, #1f1a2e); }
.strike-hdr button:hover { border-color: var(--cpd-color-bg-accent-rest, #683993); }
.strike-hdr button.strike-primary { background: var(--cpd-color-bg-action-primary-rest, #683993);
  color: var(--cpd-color-text-on-solid-primary, #fff); border-color: transparent; font-weight: 600; }
.strike-hdr button.strike-primary:hover { background: var(--cpd-color-bg-action-primary-hovered, #55297f); }
.strike-hdr button.strike-icon { padding: 6px 9px; font-size: 15px; }
.strike-hdr button.strike-on { background: var(--cpd-color-bg-subtle-secondary, #f3f4f6);
  box-shadow: inset 0 -3px 0 var(--cpd-color-bg-accent-rest, #683993); }
.strike-hdr button.strike-stop { background: var(--cpd-color-bg-critical-primary, #c62828); color: #fff; border-color: transparent; }
.strike-hdr button.strike-armed { box-shadow: 0 0 0 2px var(--cpd-color-border-critical-primary, #c62828) inset; }
.strike-hdr button:disabled { opacity: .6; cursor: progress; }
.strike-hdr .strike-proc { font-size: 13px; color: var(--cpd-color-text-secondary, #6b6578); padding: 0 6px; }
.strike-toast { position: fixed; z-index: 10000; top: 64px; right: 24px; max-width: 420px; padding: 10px 14px;
  border-radius: 0; font-size: 14px; background: var(--cpd-color-bg-canvas-default, #fbfbfc);
  color: var(--cpd-color-text-primary, #1f1a2e); box-shadow: 0 6px 24px rgba(0,0,0,.18);
  border-left: 4px solid var(--cpd-color-bg-accent-rest, #683993); }
.strike-toast.strike-toast-err { border-left-color: var(--cpd-color-bg-critical-primary, #c62828); }
.strike-hdr .strike-rec { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600;
  font-variant-numeric: tabular-nums; color: var(--cpd-color-text-critical-primary, #c62828); padding: 0 6px; }
.strike-hdr .strike-rec::before { content: ""; width: 9px; height: 9px; border-radius: 50%;
  background: currentColor; animation: strike-pulse 1.2s infinite; }
@keyframes strike-pulse { 50% { opacity: .25; } }

/* ── значки біля аватарок (статус 💼 під аватаркою в меню, присутність) — без тла, «прозорі» ── */
[class*="_iconStatusEmoji_"], .mx_PresenceIconView { background: transparent !important; }

/* ── теми: «Як у системі», «Світла», «Темна» — власні теми Strike; вбудовані теми Element сховано ── */
/* лише коли в config.json справді є обидві власні теми (клас ставить watchTheme) */
html.strike-themes #mx_QuickSettingsButton_themePickerDropdown__light,
html.strike-themes #mx_QuickSettingsButton_themePickerDropdown__dark,
html.strike-themes #mx_QuickSettingsButton_themePickerDropdown__light-high-contrast,
html.strike-themes .mx_ThemeChoicePanel_themeSelector:has(input[value="light"]),
html.strike-themes .mx_ThemeChoicePanel_themeSelector:has(input[value="dark"]),
html.strike-themes .mx_ThemeChoicePanel_themeSelector:has(input[value="light-high-contrast"]) { display: none !important; }

/* ── «Домівка»: без бічної панелі зі списком кімнат (панель просторів лишається) ── */
html.strike-at-home [data-group] > [data-panel]:has(.mx_LeftPanel_outerWrapper),
html.strike-at-home [data-group] > .mx_Separator,
html.strike-at-home .mx_MatrixChat > .mx_LeftPanel_outerWrapper { display: none !important; }

/* ── домашня сторінка (home.html): Element вирізає атрибути class, тож стилі — за будовою сторінки ── */
.mx_HomePage_body > div { max-width: 760px; margin: 0 auto; padding: 8px 24px 32px; }
.mx_HomePage_body > div > img { display: block; width: min(420px, 90%); height: auto; margin: 8px 0 18px; }
.mx_HomePage_body > div > h3 { color: var(--cpd-color-text-action-accent, #683993); margin: 22px 0 6px; font-size: 1.25rem; }
.mx_HomePage_body > div > div { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; margin: 14px 0; }
.mx_HomePage_body > div > div > div { border: 1px solid var(--cpd-color-border-interactive-secondary, #dfe2e7);
  border-top: 3px solid #ad78e0; padding: 10px 12px; background: var(--cpd-color-bg-subtle-secondary, #f3f4f6); }
.mx_HomePage_body > div > div b { display: block; margin-bottom: 4px; }
`;

function readMeetingState(api, roomId) {
  try {
    const room = api.client && api.client.getRoom && api.client.getRoom(roomId);
    if (room && typeof room.getStateEvents === "function") {
      const w = room.getStateEvents(MEETING_STATE);
      const list = w && "value" in w ? w.value : w;
      const ev = (list || []).find((e) => (e.stateKey ?? e.state_key ?? "") === "");
      if (ev) return ev.content || null;
    }
  } catch (_) { /* старіший API модулів */ }
  try {
    const cli = window.mxMatrixClientPeg && window.mxMatrixClientPeg.get();
    const ev = cli && cli.getRoom(roomId) && cli.getRoom(roomId).currentState.getStateEvents(MEETING_STATE, "");
    return ev ? ev.getContent() : null;
  } catch (_) {
    return null;
  }
}

function postToWidget(widget, widgetUrl, message, attempts = 15) {
  const origin = new URL(widgetUrl, location.href).origin;
  const marker = "widgetId=" + encodeURIComponent(widget.id);
  const tick = (left) => {
    const frame = [...document.querySelectorAll("iframe")].find((f) => (f.src || "").includes(marker));
    if (frame && frame.contentWindow) {
      // даємо віджету час завантажитися й авторизуватися
      setTimeout(() => frame.contentWindow.postMessage(message, origin), left === attempts ? 900 : 300);
      return;
    }
    if (left > 0) setTimeout(() => tick(left - 1), 300);
  };
  tick(attempts);
}

// ---------- доступ до strike-core з шапки (OpenID-токен поточного користувача) ----------
let session = null;
async function strikeCall(cfg, method, path, body) {
  const cli = window.mxMatrixClientPeg && window.mxMatrixClientPeg.get && window.mxMatrixClientPeg.get();
  if (!session || session.until < Date.now()) {
    if (!cli || !cli.getOpenIdToken) throw new Error("Відкрийте панель «Засідання», щоб керувати засіданням");
    const openid = await cli.getOpenIdToken();
    const r = await fetch(cfg.api_url + "/ui/session", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ openid }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || "Не вдалося підтвердити особу");
    session = { token: d.token, until: Date.now() + 11 * 3600 * 1000 };
  }
  const r = await fetch(cfg.api_url + path, {
    method, headers: { "Content-Type": "application/json", Authorization: "Bearer " + session.token },
    body: body ? JSON.stringify(body) : undefined,
  });
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) session = null;
  if (!r.ok) throw new Error(d.error || "Помилка " + r.status);
  return d;
}

function toast(text, isError) {
  const el = document.createElement("div");
  el.className = "strike-toast" + (isError ? " strike-toast-err" : "");
  el.textContent = text;
  document.body.append(el);
  setTimeout(() => el.remove(), isError ? 9000 : 4500);
}

function ConfirmButton({ label, confirm, className, onConfirm, title }) {
  const [armed, setArmed] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  React.useEffect(() => {
    if (!armed) return undefined;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  return h("button", {
    type: "button", className: className + (armed ? " strike-armed" : ""), disabled: busy, title,
    onClick: async () => {
      if (!armed) { setArmed(true); return; }
      setArmed(false); setBusy(true);
      try { await onConfirm(); } finally { setBusy(false); }
    },
  }, armed ? confirm : label);
}

function elapsed(ms) {
  const s = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  const p = (n) => String(n).padStart(2, "0");
  return (s >= 3600 ? Math.floor(s / 3600) + ":" : "") + p(Math.floor((s % 3600) / 60)) + ":" + p(s % 60);
}

function StrikeHeader({ api, roomId, widget, cfg }) {
  const [state, setState] = React.useState(() => readMeetingState(api, roomId));
  const [, force] = React.useReducer((x) => x + 1, 0);
  React.useEffect(() => {
    const t = setInterval(() => { setState(readMeetingState(api, roomId)); force(); }, 1000);
    return () => clearInterval(t);
  }, [roomId]);
  const userId = api.profile && api.profile.value ? api.profile.value.userId : undefined;
  const data = widget.data || {};
  const isManager = !!userId && (data.managers ? data.managers.includes(userId)
    : ((data.chairs || []).includes(userId) || (data.secretaries || []).includes(userId)));
  const inTop = api.widget.isAppInContainer(widget, "top", roomId);
  const status = (state && state.status) || "idle";
  const recording = status === "recording";
  const roomPath = "/ui/rooms/" + encodeURIComponent(roomId);

  const showPanel = () => {
    if (!api.widget.isAppInContainer(widget, "top", roomId)) api.widget.moveAppToContainer(widget, "top", roomId);
  };
  const act = async (path, okText) => {
    try {
      await strikeCall(cfg, "POST", roomPath + path, { meeting_id: state && state.meeting_id });
      toast(okText, false);
      setTimeout(() => setState(readMeetingState(api, roomId)), 800);
    } catch (e) {
      toast(e.message, true);
    }
  };
  const children = [];
  if (recording) {
    children.push(h("span", { key: "rec", className: "strike-rec", title: "Засідання записується" },
      "Запис" + (state.started_at ? " " + elapsed(state.started_at) : "")));
  } else if (status === "processing") {
    children.push(h("span", { key: "proc", className: "strike-proc" }, "Обробка запису…"));
  }
  children.push(h("button", {
    key: "panel", type: "button", className: "strike-icon" + (inTop ? " strike-on" : ""),
    title: inTop ? "Сховати панель засідань" : "Показати панель засідань",
    "aria-label": "Панель засідань",
    onClick: () => { inTop ? api.widget.moveAppToContainer(widget, "right", roomId) : showPanel(); force(); },
  }, "📋"));
  if (isManager) {
    if (recording) {
      children.push(h(ConfirmButton, {
        key: "stop", className: "strike-stop", label: "Завершити засідання", confirm: "Так, завершити й зберегти",
        title: "Зупинити запис; запис отримає секретар і SPILKA",
        onConfirm: () => act("/stop", "Засідання завершено, запис обробляється"),
      }));
    } else if (status !== "processing") {
      children.push(h("button", {
        key: "convene", type: "button", title: "Дата, час і порядок денний засідання",
        onClick: () => { showPanel(); force(); postToWidget(widget, cfg.widget_url, { strike: "open-convene" }); },
      }, "Скликати"));
      children.push(h(ConfirmButton, {
        key: "start", className: "strike-primary", label: "Почати засідання", confirm: "Так, почати запис",
        title: "Спершу приєднайтеся до відеовиклику в цій кімнаті",
        onConfirm: () => act("/start", "Засідання розпочато, йде запис"),
      }));
    }
  }
  return h("div", { className: "strike-hdr" }, children);
}

// ---------- «Домівка» — лише опис ----------
function spaceStore() {
  try { return window.mxSdkContext ? window.mxSdkContext.spaceStore : null; } catch (_) { return null; }
}

function watchHome() {
  const dispatcher = window.mxDispatcher;
  const sync = () => {
    const store = spaceStore();
    const atHome = !!store && store.activeSpace === HOME;
    document.documentElement.classList.toggle("strike-at-home", atHome);
    // Element запам'ятовує останню кімнату «Домівки» й відкриває її при поверненні — нам потрібен опис
    if (localStorage.getItem(HOME_CONTEXT)) localStorage.setItem(HOME_CONTEXT, "");
    return store;
  };
  if (dispatcher && dispatcher.register) {
    dispatcher.register((p) => {
      if (p.action !== "view_room" && p.action !== "view_home_page") return;
      setTimeout(() => {   // після обробки дії самим Element (SpaceStore)
        const store = sync();
        if (!store || store.activeSpace !== HOME || p.action !== "view_room") return;
        if (p.context_switch) {             // натиснули «Домівку» — показати опис, а не кімнату
          dispatcher.dispatch({ action: "view_home_page" });
          return;
        }
        const roomId = p.room_id || (window.mxSdkContext && window.mxSdkContext.roomViewStore.getRoomId());
        if (!roomId) return;
        // кімнату (особисту розмову) відкрили, перебуваючи в «Домівці», — перейти до її простору
        const target = (store.spacePanelSpaces || []).find((sp) => store.isRoomInSpace(sp.roomId, roomId));
        if (target) {
          localStorage.setItem("mx_space_context_" + target.roomId, roomId);
          store.setActiveSpace(target.roomId, false);
          sync();
        }
      }, 0);
    });
  }
  sync();
  setInterval(sync, 1000);   // запасний шлях: перемикання просторів не завжди йде через диспетчер
}

// ---------- теми ----------
// Власні теми беремо з того config.json, який Element справді завантажив (custom_themes), а не з припущень:
// якщо config і модуль розійшлися (напр. контейнер element не перезапущено після render), модуль нічого не ламає.
function themeIds(cfg) {
  let list = [];
  try { list = (window.mxSettingsStore && window.mxSettingsStore.getValue("custom_themes")) || []; } catch (_) { /* ще не готово */ }
  const have = new Set(list.map((t) => "custom-" + t.name));
  const want = cfg.themes || {};
  const pick = (mode) => {
    if (want[mode] && have.has(want[mode])) return want[mode];
    const t = list.find((x) => !!x.is_dark === (mode === "dark"));
    return t ? "custom-" + t.name : null;
  };
  const ids = { light: pick("light"), dark: pick("dark"), have };
  ids.ok = !!(ids.light && ids.dark);
  return ids;
}

// збережений на пристрої вибір власної теми, якої в config.json немає (стара чи нова назва), → наявна тема того ж
// типу (світла / темна). Невідому тему Element підміняє вбудованою світлою, тож справжнє значення видно лише
// в localStorage; змінюємо через сховище налаштувань Element (воно тримає копію в пам'яті)
function migrateTheme(ids) {
  try {
    const raw = JSON.parse(localStorage.getItem("mx_local_settings") || "null");
    const cur = raw && raw.theme;
    if (!cur || !String(cur).startsWith("custom-") || ids.have.has(cur)) return;
    const target = ids[KNOWN_THEMES[cur] || (/темн|dark/i.test(cur) ? "dark" : "light")];
    if (!target) return;
    const store = window.mxSettingsStore;
    if (store) store.setValue("theme", null, "device", target);
    else localStorage.setItem("mx_local_settings", JSON.stringify({ ...raw, theme: target }));
  } catch (_) { /* налаштування ще не готові — наступна перевірка */ }
}

// «Як у системі» Element виконує вбудованими темами light / dark (без кольорів і шрифтів Strike) — щойно таку тему
// застосовано, ставимо відповідну власну. Власна тема записує на <body> змінну --accent-color, вбудована — ні.
// Якщо дві зміни теми збіглися в часі (система перемкнулась саме тоді), Element може лишити ввімкненим не той файл
// стилів — тоді вмикаємо файл власної теми сами.
function watchTheme(cfg) {
  let last = 0;
  let timer = null;
  const check = () => {
    timer = null;
    const ids = themeIds(cfg);
    document.documentElement.classList.toggle("strike-themes", ids.ok);
    if (!ids.ok) return;                       // власних тем у config.json немає — Element працює як є
    migrateTheme(ids);
    const body = document.body;
    const dispatcher = window.mxDispatcher;
    if (!body || !dispatcher) return;
    const cls = [...body.classList].find((c) => c.startsWith("cpd-theme-"));
    if (!cls) return;
    const dark = cls.startsWith("cpd-theme-dark");
    if (!body.style.getPropertyValue("--accent-color")) {
      if (Date.now() - last < 3000) return;   // не зациклюватися, якщо власна тема не завантажилась
      last = Date.now();
      dispatcher.dispatch({ action: "recheck_theme", forceTheme: dark ? ids.dark : ids.light });
      return;
    }
    const links = [...document.querySelectorAll("link[data-mx-theme]")];
    const want = links.find((l) => l.dataset.mxTheme.toLowerCase() === (dark ? "dark-custom" : "light-custom"));
    if (!want || !want.sheet) return;
    if (want.disabled) want.disabled = false;
    links.forEach((l) => { if (l !== want && !l.disabled) l.disabled = true; });
  };
  const later = () => { if (!timer) timer = setTimeout(check, 400); };   // дати Element завершити свою зміну теми
  new MutationObserver(later).observe(document.body, { attributes: true, attributeFilter: ["class", "style"] });
  setInterval(check, 2000);   // тема могла змінитися без зміни класів <body> (напр. одразу після входу)
  check();
}

export default class StrikeModule {
  static moduleApiVersion = "^2.2.0";

  constructor(api) {
    this.api = api;
  }

  async load() {
    const cfg = this.api.config.get(CONFIG_KEY) || {};
    const type = cfg.widget_type || "org.pposoneu.strike.meeting";
    const url = cfg.widget_url || "";
    const isOurs = (w) => !!w && w.type === type && !!url && String(w.templateUrl || w.url || "").startsWith(url)
      && (!cfg.bot_user_id || (w.creatorUserId || w.creator_user_id) === cfg.bot_user_id);

    const style = document.createElement("style");
    style.textContent = css;
    document.head.append(style);
    // кольори Compound із web/brand.json (render → generated/brand/element.css): без шару CSS, тож сильніші за тему
    const brand = document.createElement("link");
    brand.rel = "stylesheet";
    brand.href = "/strike-brand/element.css";
    document.head.append(brand);

    const wl = this.api.widgetLifecycle;
    if (wl) {
      wl.registerPreloadApprover((w) => isOurs(w) || undefined);
      wl.registerIdentityApprover((w) => isOurs(w) || undefined);
      wl.registerCapabilitiesApprover((w, caps) => (isOurs(w) ? caps : undefined));
    }
    watchTheme(cfg);
    watchHome();
    if (this.api.customisations && this.api.customisations.registerShouldShowComponent) {
      this.api.customisations.registerShouldShowComponent((c) => (HIDDEN.has(c) ? false : undefined));
    }
    this.api.extras.addRoomHeaderButtonCallback((roomId) => {
      const widget = this.api.widget.getWidgetsInRoom(roomId).find(isOurs);
      if (!widget) return undefined;
      return h(StrikeHeader, { key: "strike-" + roomId, api: this.api, roomId, widget, cfg });
    });
  }
}
