/* Strike · панель «Засідання» — віджет Matrix у шапці кімнати «Засідання». */
(function () {
  "use strict";
  const params = new URLSearchParams(location.search);
  const ROOM = params.get("room") || "";
  const WIDGET_ID = params.get("widgetId");
  const PARENT = params.get("parentUrl");
  const API = location.pathname.replace(/\/strike\/widget\/?.*$/, "") + "/strike/api";
  const app = document.getElementById("app");
  document.documentElement.dataset.theme = /dark/i.test(params.get("theme") || "") ? "dark" : "light";

  let session = null;
  let ctx = null;
  let convening = false;
  let timer = null;
  let toast = null;
  let questions = null;      // питання до розгляду з SPILKA (заяви на вступ, перевірені ШІ-агентом)
  let questionsAt = 0;

  // ---------- утиліти ----------
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
    return el;
  }
  const uaDate = (iso) => (iso && /^\d{4}-\d{2}-\d{2}$/.test(iso) ? iso.split("-").reverse().join(".") : iso || "");
  const pad = (n) => String(n).padStart(2, "0");
  function elapsed(fromTs) {
    const s = Math.max(0, Math.floor(Date.now() / 1000 - fromTs));
    return `${pad(Math.floor(s / 3600))}:${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}`;
  }
  function todayIso(offsetDays = 0) {
    const d = new Date(Date.now() + offsetDays * 864e5);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  async function call(method, path, body) {
    const res = await fetch(API + path, {
      method,
      headers: { "Content-Type": "application/json", ...(session ? { Authorization: "Bearer " + session.token } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (_) { /* порожня відповідь */ }
    if (res.status === 401 && session && path !== "/ui/session") { session = null; await login(); return call(method, path, body); }
    if (!res.ok) throw new Error((data && data.error) || `Помилка ${res.status}`);
    return data;
  }

  // ---------- вхід через OpenID (Element підтверджує автоматично завдяки модулю Strike) ----------
  let widgetApi = null;
  async function login() {
    if (!widgetApi) throw new Error("Панель відкрито поза Strike");
    const creds = await widgetApi.requestOpenIDConnectToken();
    session = await call("POST", "/ui/session", { openid: creds });
  }

  async function loadQuestions(force) {
    if (!force && Date.now() - questionsAt < 30000) return;
    questionsAt = Date.now();
    try { questions = await call("GET", `/ui/rooms/${encodeURIComponent(ROOM)}/questions`); }
    catch (_) { questions = questions || null; }       // SPILKA тимчасово недоступний — панель працює без розділу
  }

  async function refresh(forceQuestions) {
    try {
      ctx = await call("GET", "/ui/rooms/" + encodeURIComponent(ROOM));
      await loadQuestions(forceQuestions);
      if (!convening) render();
    } catch (e) {
      app.replaceChildren(h("div", { class: "notice error" }, e.message));
    }
  }

  // ---------- кнопки з підтвердженням ----------
  function confirmButton(label, confirmLabel, cls, action) {
    const btn = h("button", { class: cls, type: "button" }, label);
    let armed = null;
    btn.addEventListener("click", async () => {
      if (!armed) {
        btn.textContent = confirmLabel;
        btn.classList.add("confirming");
        armed = setTimeout(() => { armed = null; btn.textContent = label; btn.classList.remove("confirming"); }, 4000);
        return;
      }
      clearTimeout(armed); armed = null;
      await run(btn, action);
    });
    return btn;
  }
  function actionButton(label, cls, action) {
    const btn = h("button", { class: cls, type: "button" }, label);
    btn.addEventListener("click", () => run(btn, action));
    return btn;
  }
  async function run(btn, action) {
    btn.disabled = true;
    try {
      const msg = await action();
      toast = msg ? { text: msg, err: false } : null;
      await refresh(true);
    } catch (e) {
      toast = { text: e.message, err: true };
      render();
    } finally {
      btn.disabled = false;
    }
  }

  // ---------- основний вигляд ----------
  function statusChip(m) {
    if (!m) return h("span", { class: "chip" }, "Засідань не заплановано");
    if (m.status === "recording") return h("span", { class: "chip recording", "data-since": m.started_at }, "Йде запис · " + elapsed(m.started_at));
    if (m.status === "processing") return h("span", { class: "chip processing" }, "Запис обробляється…");
    const when = `${uaDate(m.date)} о ${m.time}`;
    return h("span", { class: "chip " + m.status }, (m.status === "announced" ? "Оголошено: " : "Скликано: ") + when);
  }

  function render() {
    const m = ctx.meeting;
    const can = ctx.can_manage;
    const children = [];
    children.push(h("div", { class: "bar" },
      h("div", { class: "title" }, "📋 Засідання", h("small", {}, ctx.unit.name)),
      statusChip(m)));

    if (can) {
      const b = [];
      const mid = m && m.id;
      if (!m || m.status === "scheduled" || m.status === "announced") {
        b.push(actionButton(m ? "Змінити" : "Скликати засідання", "", () => openConvene(m)));
        b.push(actionButton(m && m.status === "announced" ? "Оголосити ще раз" : "Оголосити про засідання", "secondary",
          async () => { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/announce`, { meeting_id: mid }); return "Учасникам надіслано запрошення"; }));
        b.push(confirmButton("Почати засідання", "Підтвердити: почати запис", "primary",
          async () => { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/start`, { meeting_id: mid }); return "Запис розпочато"; }));
        if (m) b.push(confirmButton("Скасувати", "Підтвердити скасування", "ghost danger",
          async () => { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/cancel`, { meeting_id: mid }); return "Засідання скасовано"; }));
      } else if (m.status === "recording") {
        b.push(confirmButton("Завершити засідання", "Підтвердити: завершити й зберегти запис", "rec",
          async () => { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/stop`, { meeting_id: mid }); return "Засідання завершено, запис обробляється"; }));
        b.push(actionButton("Нагадати учасникам", "ghost",
          async () => { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/announce`, { meeting_id: mid }); return "Нагадування надіслано"; }));
      }
      if (b.length) children.push(h("div", { class: "buttons" }, b));
    }

    if (m) {
      const agenda = (m.agenda || []);
      children.push(h("div", { class: "details" },
        h("div", { class: "meta" }, [m.place, m.attendance_count ? `у дзвінку відмічено: ${m.attendance_count}` : null].filter(Boolean).join(" · ")),
        agenda.length ? h("ol", {}, agenda.map((i) => h("li", {}, i.title, i.speaker ? h("span", { class: "sp" }, ` — доп. ${i.speaker}`) : null))) : null));
    }
    if (!m || m.status !== "processing") {
      children.push(h("div", { class: "hint" },
        m && m.status === "recording"
          ? "Засідання записується. Приєднатися — кнопка «Відеовиклик» (значок камери) у шапці кімнати."
          : can
            ? "Щоб почати засідання: натисніть «Відеовиклик» (значок камери) у шапці кімнати, приєднайтеся до дзвінка, потім — «Почати засідання»."
            : "Засідання проходять у відеодзвінку цієї кімнати. Скликає і веде засідання голова або секретар."));
    }
    const qs = (questions && questions.items) || [];
    if (qs.length) {
      const open = m && (m.status === "scheduled" || m.status === "announced") ? m : null;
      children.push(h("div", { class: "questions" },
        h("div", { class: "q-head" }, `Питання до розгляду (${qs.length})`),
        qs.map((q) => {
          const tools = [];
          if (can && !q.planned) {
            tools.push(actionButton(open ? "До порядку денного" : "Скликати засідання з цим питанням", "secondary small", async () => {
              if (!open) { openConvene(null, [q]); return null; }
              await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/convene`, {
                meeting_id: open.id, date: open.date, time: open.time, place: open.place,
                agenda: [...(open.agenda || []), { title: q.title, speaker: "", ref: q.ref }],
              });
              return `Питання додано до порядку денного засідання ${uaDate(open.date)}`;
            }));
          }
          if (can && q.delegable && q.bureau) {
            tools.push(confirmButton(`Передати: ${q.bureau.short || q.bureau.name}`, "Підтвердити передачу профбюро", "ghost small", async () => {
              const r = await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/delegate`, { ref: q.ref, title: q.title });
              return `Передано: ${r.unit_name || r.short}`;
            }));
          }
          if (q.doc_url) tools.push(h("a", { class: "q-link", href: q.doc_url, target: "_blank", rel: "noopener" }, "заява в SPILKA ↗"));
          return h("div", { class: "q" },
            h("div", { class: "q-title" }, q.title, q.planned ? h("span", { class: "chip scheduled q-chip" }, "у порядку денному") : null),
            h("details", {}, h("summary", {}, q.warnings ? `Перевірка ШІ-агента: є зауваження (${q.warnings})` : "Перевірка ШІ-агента"),
              h("ul", {}, (q.check || []).map((l) => h("li", {}, l)))),
            tools.length ? h("div", { class: "q-tools" }, tools) : null);
        })));
    }
    const recent = (ctx.recent || []).filter((r) => r.status === "done");
    if (recent.length) {
      children.push(h("div", { class: "recent" }, "Попередні: ",
        recent.slice(0, 3).map((r, i) => [i ? " · " : "", (r.held_on ? uaDate(r.held_on) : uaDate(r.date)) + " ",
          r.protocol_url ? h("a", { href: r.protocol_url, target: "_blank", rel: "noopener" }, "протокол ↗") : "запис передано в SPILKA"])));
    }
    if (toast) children.push(h("div", { class: "toast" + (toast.err ? " err" : "") }, toast.text));
    app.replaceChildren(...children);
  }

  // ---------- форма скликання ----------
  function itemRow(item) {
    const title = h("input", { type: "text", name: "title", maxlength: "500", placeholder: "Про …", value: item.title || "" });
    const speaker = h("input", { type: "text", name: "speaker", maxlength: "200", placeholder: "Доповідач", value: item.speaker || "" });
    const li = h("li", item.ref ? { "data-ref": item.ref, title: "Заява з SPILKA: рішення потрапить у відмітку про реєстрацію" } : {},
      h("div", { class: "row" }, title, speaker, h("div", { class: "tools" },
      h("button", { type: "button", class: "ghost small", title: "Вище", onclick: () => li.previousElementSibling && li.parentNode.insertBefore(li, li.previousElementSibling) }, "↑"),
      h("button", { type: "button", class: "ghost small", title: "Нижче", onclick: () => li.nextElementSibling && li.parentNode.insertBefore(li.nextElementSibling, li) }, "↓"),
      h("button", { type: "button", class: "ghost small danger", title: "Вилучити", onclick: () => li.remove() }, "✕"))));
    return li;
  }
  function readItems(form) {
    return [...form.querySelectorAll("[data-items] li")].map((li) => ({
      title: li.querySelector("[name=title]").value.trim(),
      speaker: li.querySelector("[name=speaker]").value.trim(),
      ...(li.dataset.ref ? { ref: li.dataset.ref } : {}),
    })).filter((i) => i.title);
  }

  function openConvene(existing, extra) {
    convening = true;
    const form = document.getElementById("t-convene").content.firstElementChild.cloneNode(true);
    const items = form.querySelector("[data-items]");
    const err = form.querySelector("[data-error]");
    form.date.value = existing ? existing.date : todayIso(1);
    form.time.value = existing ? existing.time : "18:00";
    form.place.value = existing ? existing.place : "Strike, кімната «Засідання»";
    const start = existing && existing.agenda && existing.agenda.length ? existing.agenda : (extra && extra.length ? [] : [{ title: "" }]);
    [...start, ...(extra || []).map((q) => ({ title: q.title, speaker: "", ref: q.ref }))].forEach((i) => items.append(itemRow(i)));
    if (existing) {
      form.querySelector("[data-title]").textContent = "Змінити засідання";
      form.querySelector("[data-submit]").textContent = "Зберегти";
    }
    form.querySelector("[data-add]").addEventListener("click", () => { const li = itemRow({}); items.append(li); li.querySelector("input").focus(); });
    form.querySelector("[data-close]").addEventListener("click", () => { convening = false; render(); });
    const aiBtn = form.querySelector("[data-ai]");
    const aiStatus = form.querySelector("[data-ai-status]");
    aiBtn.addEventListener("click", async () => {
      aiBtn.disabled = true; aiStatus.textContent = "Складаю…"; err.hidden = true;
      try {
        const res = await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/agenda-draft`, {
          date: form.date.value, time: form.time.value, hint: form.hint.value, agenda: readItems(form),
        });
        if (!res.items.length) throw new Error("ШІ не запропонував жодного питання");
        items.replaceChildren(...res.items.map(itemRow));
        aiStatus.textContent = res.source === "spilka" ? "Запропоновано ШІ SPILKA — перевірте й відредагуйте" : "Запропоновано (запасний ШІ Strike) — перевірте";
      } catch (e) {
        aiStatus.textContent = ""; err.textContent = e.message; err.hidden = false;
      } finally { aiBtn.disabled = false; }
    });
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const submit = form.querySelector("[data-submit]");
      submit.disabled = true; err.hidden = true;
      try {
        await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/convene`, {
          meeting_id: existing ? existing.id : null, date: form.date.value, time: form.time.value,
          place: form.place.value, agenda: readItems(form),
        });
        convening = false;
        toast = { text: existing ? "Зміни збережено" : "Засідання скликано. Щоб повідомити всіх — «Оголосити про засідання».", err: false };
        await refresh(true);
      } catch (e) {
        err.textContent = e.message; err.hidden = false;
      } finally { submit.disabled = false; }
    });
    if (existing) {
      const c = form.querySelector("[data-cancel-meeting]");
      c.hidden = false;
      c.addEventListener("click", async () => {
        if (!c.dataset.armed) { c.dataset.armed = "1"; c.textContent = "Підтвердити скасування"; return; }
        try { await call("POST", `/ui/rooms/${encodeURIComponent(ROOM)}/cancel`, { meeting_id: existing.id }); convening = false; await refresh(); }
        catch (e) { err.textContent = e.message; err.hidden = false; }
      });
    }
    app.replaceChildren(app.firstElementChild || "", form);
    form.date.focus();
  }

  // ---------- команди від модуля Strike у шапці кімнати ----------
  window.addEventListener("message", (ev) => {
    if (ev.source !== window.parent || !ev.data || typeof ev.data.strike !== "string") return;
    if (ev.data.strike === "open-convene" && ctx && ctx.can_manage) {
      const m = ctx.meeting;
      openConvene(m && (m.status === "scheduled" || m.status === "announced") ? m : null);
    }
  });

  // ---------- старт ----------
  async function boot() {
    if (!ROOM) { app.replaceChildren(h("div", { class: "notice" }, "Панель засідань працює лише всередині Strike.")); return; }
    if (!WIDGET_ID || !window.mxwidgets) { app.replaceChildren(h("div", { class: "notice" }, "Відкрийте кімнату «Засідання» в Strike.")); return; }
    widgetApi = new mxwidgets.WidgetApi(WIDGET_ID, PARENT ? new URL(PARENT).origin : null);
    widgetApi.on(`action:${mxwidgets.WidgetApiToWidgetAction.ThemeChange}`, (ev) => {
      ev.preventDefault();
      const name = (ev.detail.data && ev.detail.data.name) || "";
      document.documentElement.dataset.theme = /dark/i.test(name) ? "dark" : "light";
      widgetApi.transport.reply(ev.detail, {});
    });
    const ready = new Promise((resolve) => widgetApi.once("ready", resolve));
    widgetApi.start();
    await ready;
    try {
      await login();
      await refresh();
    } catch (e) {
      app.replaceChildren(h("div", { class: "notice error" }, "Не вдалося підтвердити вашу особу: " + e.message));
      return;
    }
    timer = setInterval(() => { if (!document.hidden) refresh(); }, 5000);
    setInterval(() => {
      const chip = document.querySelector(".chip.recording[data-since]");
      if (chip) chip.textContent = "Йде запис · " + elapsed(Number(chip.dataset.since));
    }, 1000);
  }
  boot().catch((e) => app.replaceChildren(h("div", { class: "notice error" }, e.message)));
})();
