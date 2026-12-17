/*!
 * SPILKA · ППОС ОНЕУ (ЄДРПОУ 35991611) — корпоративна збірка Paperless-ngx.
 * Сторінки: «Бланки» (каталог, автозаповнення, додатки, підписання, архів), «Журнали» (журнали реєстрації
 * вхідних, вихідних і внутрішніх документів — веде ШІ-діловод, редагує профком), «ШІ-діловод», «Права доступу»,
 * «Інструкція» (текст + PDF, заміна версії), «Основні документи» (чинні редакції Статуту, Положень,
 * Інструкції — теги «Чинна редакція» / «Втратила чинність»), «Реєстр членів» (зашифрований, імпорт архіву),
 * «Налаштування ППОС» (лише Голова).
 * Без збирача: чистий JS + Bootstrap 5 (стилі Paperless-ngx). Монтується компонентом Angular.
 */
(() => {
  'use strict';
  const BASE = (document.querySelector('base')?.href || document.baseURI || '/').replace(/\/?$/, '/');
  const API = BASE + 'corp/api/';
  const COOKIE_PREFIX = document.querySelector('meta[name="cookie_prefix"]')?.content || '';
  const KIND_FIN = ['zvit', 'kosht'];
  let root = null;
  let ctx = null; // стан змонтованої сторінки

  // ------------------------------------------------------------------ утиліти
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const $ = (sel, el = root) => el.querySelector(sel);
  const $$ = (sel, el = root) => Array.from(el.querySelectorAll(sel));
  const dt = (s) => (s ? new Date(s).toLocaleString('uk-UA', { dateStyle: 'short', timeStyle: 'short' }) : '—');
  const dnum = (s) => (s ? `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}` : '—');
  const nf = new Intl.NumberFormat('uk-UA', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const uah = (v) => (v === null || v === undefined || v === '' || Number.isNaN(+v) ? '—' : `${nf.format(+v)} ₴`);
  const clone = (o) => JSON.parse(JSON.stringify(o ?? null));
  const ROMAN = { I: 'I', II: 'II', III: 'III', IV: 'IV', V: 'V', VI: 'VI', VII: 'VII', VIII: 'VIII', IX: 'IX', X: 'X', XI: 'XI', XII: 'XII', XIII: 'XIII' };

  function csrf() {
    const m = document.cookie.match(new RegExp('(?:^|; )' + COOKIE_PREFIX.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + 'csrftoken=([^;]+)'));
    return m ? decodeURIComponent(m[1]) : '';
  }
  async function api(path, { method = 'GET', body, form } = {}) {
    const opt = { method, credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' } };
    if (form) opt.body = form;
    else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    const res = await fetch(API + path.replace(/^\//, ''), opt);
    const text = await res.text();
    let data; try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text.slice(0, 300) }; }
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || data));
    return data;
  }
  const url = (path) => API + path.replace(/^\//, '');
  function toast(msg, type = 'ok') {
    let wrap = document.querySelector('.corp-toast-wrap');
    if (!wrap) { wrap = document.createElement('div'); wrap.className = 'corp-toast-wrap'; document.body.appendChild(wrap); }
    const t = document.createElement('div'); t.className = `corp-toast ${type}`; t.textContent = msg; wrap.appendChild(t);
    setTimeout(() => t.remove(), type === 'err' ? 9000 : 4500);
  }
  async function act(btn, fn, okMsg) {
    const old = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + old; }
    try { const r = await fn(); if (okMsg) toast(okMsg); return r; } catch (e) { toast(e.message, 'err'); try { e.corpShown = true; } catch { /* */ } throw e; } finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
  }
  const quiet = (p) => p.catch(() => {});
  function modal(title, html, buttons = [], { wide = false } = {}) {
    const back = document.createElement('div'); back.className = 'corp-modal-back';
    back.innerHTML = `<div class="corp-modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true"><div class="hd"><span>${esc(title)}</span><button type="button" class="btn-close" aria-label="Закрити"></button></div><div class="bd">${html}</div><div class="ft"></div></div>`;
    const close = () => back.remove();
    back.querySelector('.btn-close').addEventListener('click', close);
    back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });
    const ft = back.querySelector('.ft');
    for (const b of buttons) {
      const el = document.createElement('button'); el.type = 'button'; el.className = `btn btn-sm ${b.cls || 'btn-outline-secondary'}`; el.innerHTML = b.label;
      el.addEventListener('click', async () => { try { const keep = await b.onClick?.(back, el); if (!keep) close(); } catch (e) { toast(e.message, 'err'); } });
      ft.appendChild(el);
    }
    if (!buttons.length) { const el = document.createElement('button'); el.className = 'btn btn-sm btn-outline-secondary'; el.textContent = 'Закрити'; el.onclick = close; ft.appendChild(el); }
    document.body.appendChild(back);
    return back;
  }
  // куди потрапив архів із паролями Strike
  const credWhere = (c) => {
    const to = [...(c.sent_to_strike || []), ...(c.emailed_to || [])];
    return to.length ? `архів надіслано: ${to.join(', ')} (копія — у теці export\\credentials сервера Strike)` : 'архів — у теці export\\credentials сервера Strike';
  };
  // результат «На підпис»: хто отримав документ у Strike; кому не доставлено — особисті посилання для передачі вручну
  function signResult(res) {
    toast(res.sent ? `Надіслано на підпис: ${res.sent}` : 'Документ на підписі', 'ok');
    if (res.strike?.length) toast(`В особисті повідомлення Strike: ${res.strike.join(', ')}`, 'ok');
    const why = `немає акаунта Strike${res.mail_configured ? '' : ' (пошту вимкнено)'}`;
    if (res.not_sent?.length && !res.links?.length) toast(`Не доставлено: ${res.not_sent.join(', ')} — ${why}`, 'info');
    if (!res.links?.length) return;
    const m = modal('Передайте посилання на підпис', `<div class="small-note mb-2">Цим підписантам документ не доставлено. Передайте кожному його особисте посилання.</div>${res.links.map((l) => `<div class="mb-2"><div class="small"><b>${esc(l.position)}</b>: ${esc(l.name || l.email)}${l.name && l.email ? ` <span class="muted">${esc(l.email)}</span>` : ''}</div><div class="input-group input-group-sm"><input class="form-control" readonly value="${esc(l.link)}"><button type="button" class="btn btn-outline-secondary" data-copy="${esc(l.link)}" title="Копіювати"><i class="bi bi-clipboard"></i></button></div></div>`).join('')}`, [], { wide: true });
    m.querySelectorAll('[data-copy]').forEach((b) => b.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy); toast('Скопійовано', 'ok'); } catch { b.previousElementSibling.select(); }
    }));
  }
  const card = (title, body, { id = '', tools = '', cls = '' } = {}) =>
    `<div class="card ${cls}" ${id ? `id="${id}"` : ''}><div class="card-header d-flex align-items-center gap-2"><h3 class="card-title flex-grow-1">${title}</h3>${tools}</div><div class="card-body">${body}</div></div>`;
  function md(text) {
    const lines = esc(text || '').split('\n'); const out = []; let list = null; let tag = 'ul';
    // посилання: [текст](https://…) і «голі» https://… — у новій вкладці (текст уже екрановано esc)
    const inline = (s) => s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
      .replace(/(^|[\s(«])(https?:\/\/[^\s<)»]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>')
      .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`(.+?)`/g, '<code>$1</code>')
      .replace(/(^|[\s(«])[_*]([^_*\n]+?)[_*](?=[\s.,:;)»!?]|$)/g, '$1<i>$2</i>');
    const flush = () => { if (list) { out.push(`<${tag}>${list.join('')}</${tag}>`); list = null; } };
    for (const l of lines) {
      const m = l.match(/^\s*([-*•]|\d+[.)])\s+(.*)$/);
      if (m) {
        const t = /\d/.test(m[1]) ? 'ol' : 'ul';
        if (list && t !== tag) flush();
        tag = t; (list ||= []).push(`<li>${inline(m[2])}</li>`); continue;
      }
      flush();
      const h = l.match(/^(#{1,4})\s+(.*)$/);
      if (h) out.push(`<p><b>${inline(h[2])}</b></p>`); else if (l.trim()) out.push(`<p>${inline(l)}</p>`);
    }
    flush();
    return out.join('');
  }
  const badge = (status, label) => `<span class="badge st-${esc(status)}">${esc(label || status)}</span>`;
  const SIG_LABEL = { pending: 'очікує', sent: 'надіслано', signed: 'підписано', rejected: 'повернуто', canceled: 'скасовано' };
  // Підрозділи за індексом п. 9.7 (01, 02 … 11-feup … 14): JS упорядковує ключі-числа «10», «12» раніше за «01»
  const unitKey = (c) => { const [h, t = ''] = String(c).split('-'); return [Number.isNaN(+h) ? 99 : +h, t]; };
  const unitEntries = (units) => Object.entries(units || {}).sort(([a], [b]) => { const [x, y] = [unitKey(a), unitKey(b)]; return x[0] - y[0] || x[1].localeCompare(y[1]); });
  const cap = (x) => (x ? x[0].toUpperCase() + x.slice(1) : '');
  // Вид підрозділу (як у рушії, corp/strike.py → unit_kind): для нових комісій зберігається явно
  const KIND_LABEL = { profkom: 'профспілковий комітет', profburo: 'профбюро', commission: 'постійна комісія', temp_commission: 'тимчасова комісія', working_group: 'робоча група' };
  const KIND_WORD = { profburo: 'профбюро', commission: 'комісію', temp_commission: 'комісію', working_group: 'робочу групу' };
  // Зміна особи на посаді → Strike: та сама пошта — акаунт передається з новим паролем; інша пошта — новий акаунт, старий деактивується
  const normName = (x) => String(x || '').normalize('NFKC').toLocaleLowerCase('uk').replace(/[’ʼ`´]/g, "'").replace(/\s+/g, ' ').trim();
  const strikeChanges = (items) => items.flatMap(({ title, oldName, newName, oldEmail, newEmail }) => {
    const out = [];
    const oe = String(oldEmail || '').trim().toLowerCase(); const ne = String(newEmail || '').trim().toLowerCase();
    if (oe && ne && oe !== ne) out.push(`• ${title}: пошта ${oe} → ${ne} — новий акаунт Strike, старий буде деактивовано (якщо ця пошта більше ні в кого не вказана)`);
    else if (normName(oldName) && normName(newName) && normName(oldName) !== normName(newName)) out.push(`• ${title}: ${oldName} → ${newName} — якщо це нова особа, Strike передасть їй акаунт ${oe || ne || ''} з новим паролем: попередник утратить доступ, його сеанси й особисті розмови буде прибрано`);
    return out;
  });
  const confirmStrike = (lines) => {
    if (!lines.length || !ctx?.status?.strike) return true;
    return confirm(`Зміна посадових осіб:\n${lines.join('\n')}\n\nНові облікові дані Strike прийдуть Голові зашифрованим архівом в особисті повідомлення Strike (і збережуться в теці export\\credentials сервера). Виправлення написання імені (регістр, одна-дві літери) акаунт не змінює.\n\nЗберегти?`);
  };
  const unitKindOf = (code, u) => (u?.kind || (code === '02' ? 'profkom' : ['01', '03', '12'].includes(code) ? null : code.startsWith('11') ? 'profburo' : code.startsWith('13') ? 'temp_commission' : 'commission'));
  const all = () => (ctx?.catalog?.categories || []).flatMap((c) => c.blanks);
  // Рівні доступу: director — Голова (усе), member — профком (усе, крім налаштувань), guest — гість (власні документи)
  const role = () => ctx?.status?.user?.role;
  const isDirector = () => role() === 'director';
  const isStaff = () => ['director', 'member'].includes(role());
  const isGuest = () => role() === 'guest';
  const canEdit = () => ['director', 'member', 'guest'].includes(role());
  // Звіт (45) і Кошторис (44) на півріччя складаються лише в VNESOK (Голова, Головний бухгалтер) — тут лише перегляд
  const canCreate = (b) => !!b && b.kind !== 'reference' && canEdit() && !KIND_FIN.includes(b.kind);
  const myEmail = () => (ctx?.status?.user?.email || '').toLowerCase();
  // Перехід усередині застосунку: маршрутизатор Angular (без перезавантаження), інакше — звичайний.
  function navigate(path) {
    const ev = new CustomEvent('ppos-corp-navigate', { detail: String(path).replace(/^\/+/, ''), cancelable: true });
    if (document.dispatchEvent(ev)) window.location.href = BASE + String(path).replace(/^\/+/, '');
  }
  const openDoc = (id) => navigate(`corp/blanky?doc=${id}`);
  function linkHandler(e) {
    const a = e.target.closest('a[href]');
    if (!a || a.target === '_blank' || a.hasAttribute('download') || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
    const href = a.href;
    if (!href.startsWith(BASE) || href.includes('/corp/api/') || href.includes('/corp/sign/') || a.getAttribute('href').startsWith('#')) return;
    e.preventDefault(); navigate(href.slice(BASE.length));
  }

  // ------------------------------------------------------------------ монтування
  async function mount(el, page, params = {}) {
    unmount();
    root = el; root.id = 'corp-app';
    root.addEventListener('click', linkHandler);
    ctx = { page, params, timers: [] };
    root.innerHTML = '<div class="text-muted p-4"><span class="spinner-border spinner-border-sm"></span> Завантаження…</div>';
    try {
      ctx.status = await api('status');
      ctx.settings = await api('settings');
      if (page === 'blanky') await Blanky.render(params);
      else if (page === 'instruktsiia') await Instr.render(params);
      else if (page === 'osnovni') await MainDocs.render(params);
      else if (page === 'nalashtuvannia') { if (params.tab) Settings.tab = params.tab; await Settings.render(); }
      else if (page === 'pomichnyk') await Assist.render(params);
      else if (page === 'reiestr') await Members.render(params);
      else if (page === 'prava') await Rights.render();
      else if (page === 'zhurnaly') await Journals.render(params);
      else root.innerHTML = '<div class="alert alert-warning">Сторінку не знайдено.</div>';
    } catch (e) {
      root.innerHTML = `<div class="alert alert-danger">Не вдалося завантажити дані SPILKA: ${esc(e.message)}</div>`;
    }
  }
  function unmount() {
    if (ctx) { (ctx.timers || []).forEach(clearTimeout); if (ctx.saveTimer) clearTimeout(ctx.saveTimer); }
    if (DocView.d && DocView.dirty) { const pending = DocView.changes(); const id = DocView.d.id; quiet(api(`docs/${id}`, { method: 'PATCH', body: { changes: pending } })); }
    DocView.d = null; DocView.dirty = false;
    if (root) { root.removeEventListener('click', linkHandler); root.removeEventListener('input', DocView.onInput); root.removeEventListener('change', DocView.onInput); root.innerHTML = ''; }
    root = null; ctx = null;
  }

  // ================================================================== БЛАНКИ
  const Blanky = {
    tab: 'catalog', docId: null, q: '', open: new Set(['III', 'IV', 'V']),
    async render(params = {}) {
      this.docId = params.doc ? +params.doc : null;
      if (this.docId) return DocView.render(this.docId);
      if (params.tab) { this.tab = params.tab; params.tab = null; }
      const counts = ctx.status.counts || {};
      const n = (...s) => s.reduce((a, k) => a + (counts[k] || 0), 0);
      if (this.tab === 'registry') { this.tab = 'catalog'; if (isStaff()) { navigate('corp/zhurnaly'); return; } }   // вкладка → сторінка «Журнали»
      const acc = ctx.status.access || {};
      root.innerHTML = `
        <ul class="nav nav-tabs corp-tabs">
          ${[['catalog', 'Бланки'], ['work', `${isGuest() ? 'Мої документи' : 'Документи'} <span class="badge text-bg-secondary">${n('draft', 'ready')}</span>`],
             ['signing', `На підписі <span class="badge text-bg-warning">${n('signing', 'partially_signed')}</span>`],
             ['archive', `${isGuest() ? 'Підписані' : 'Архів'} <span class="badge text-bg-success">${n('signed', 'archived')}</span>`]]
             .map(([k, l]) => `<li class="nav-item"><a class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}
          <li class="ms-auto align-self-center small-note access-chip" title="${esc(acc.name || '')}">Доступ: <b>${esc(acc.label || '')}</b></li>
        </ul>${isGuest() ? '<div class="alert alert-light py-2 small mb-2">Гостьовий доступ: ви бачите бланки, Інструкцію, основні документи й <b>власні</b> документи. Заповнений документ можна надіслати на підпис члену профкому, якого він стосується, або на вказаний вручну e-mail.</div>' : ''}<div id="tab"></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', () => { this.tab = a.dataset.tab; this.render(); }));
      const t = $('#tab');
      if (this.tab === 'catalog') return this.catalog(t);
      return this.list(t, this.tab);
    },
    async catalog(t) {
      ctx.catalog = ctx.catalog || await api('blanks');
      const units = ctx.catalog.units;
      const q = this.q.trim().toLowerCase();
      const hl = (s) => (q ? esc(s).replace(new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), (m) => `<mark>${m}</mark>`) : esc(s));
      const signerTitle = (r) => ({ director: 'Голова', chief_secretary: 'Гол. секретар', finance_director: 'Гол. бухгалтер', legal_director: 'Голова юрид. комісії', unit_dir: 'Голова підрозділу', unit_secretary: 'Секретар', applicant: 'Заявник', representative: 'Представник', author: 'Автор', executor: 'Виконавець', chair: 'Головуючий', meeting_secretary: 'Секретар зборів', hr_officer: 'Кадровий облік', records_officer: 'Діловод' }[r] || (r.startsWith('unit_dir:') ? `Голова ${units[r.slice(9)]?.short || ''}` : r));
      const cats = ctx.catalog.categories.map((c) => ({ ...c, blanks: c.blanks.filter((b) => !q || `${b.no} ${b.title}`.toLowerCase().includes(q)) })).filter((c) => c.blanks.length);
      t.innerHTML = `
        <div class="corp-toolbar">
          <input class="form-control form-control-sm" style="max-width:420px" id="bq" placeholder="Пошук бланка: назва або номер додатка" value="${esc(this.q)}">
          <button class="btn btn-sm btn-outline-secondary" id="b-all">Розгорнути все</button>
          <button class="btn btn-sm btn-outline-secondary" id="b-none">Згорнути все</button>
          <span class="corp-spacer"></span>
          
        </div>
        ${cats.map((c) => `
          <div class="card cat-card ${this.open.has(c.code) || q ? 'open' : ''}" data-cat="${c.code}">
            <div class="card-header d-flex align-items-center gap-2"><span class="chev"></span><h3 class="card-title flex-grow-1"><span class="cat-roman">${ROMAN[c.code] || c.code}.</span>${esc(c.title)}</h3><span class="badge text-bg-secondary">${c.blanks.length}</span></div>
            <div class="card-body py-1">${c.blanks.map((b) => `
              <div class="blank-row">
                <div class="blank-no ${KIND_FIN.includes(b.kind) ? 'fin' : ''}" title="Додаток ${esc(b.no)} до Інструкції">${esc(b.no)}</div>
                <div><div class="blank-title">${hl(b.title)}${KIND_FIN.includes(b.kind) ? ' <span class="badge" style="background:#7b4bb3">лише в VNESOK</span>' : ''}${b.custom_template ? ' <span class="badge text-bg-info">свій шаблон</span>' : ''}</div>
                  <div class="blank-meta">${b.journal_label ? `<span class="chip">реєстрація: ${esc(b.journal_label)}</span>` : '<span class="chip">без реєстраційного індексу</span>'}<span class="chip">справа ${esc(b.case.replace('{ui}', '…'))}</span>${b.approve ? `<span class="chip">${b.approve === 'director' ? 'затверджує Голова' : 'затверджує профком'}</span>` : ''}${b.signers.length ? `<span class="chip">підписують: ${b.signers.map(signerTitle).map(esc).join(', ')}</span>` : ''}${b.expected_attachments.length ? `<span class="chip">додатки: ${b.expected_attachments.length}</span>` : ''}</div></div>
                <div class="blank-actions">
                  ${canCreate(b) ? `<button class="btn btn-sm btn-primary" data-new="${esc(b.no)}"><i class="bi bi-magic"></i> Заповнити</button>` : ''}
                  <button class="btn btn-sm btn-outline-secondary" data-prev="${esc(b.no)}" title="Переглянути бланк"><i class="bi bi-eye"></i></button>
                  ${KIND_FIN.includes(b.kind) ? '' : `<a class="btn btn-sm btn-outline-secondary" href="${url(`blanks/${b.no}/download`)}" title="Завантажити чистий бланк"><i class="bi bi-download"></i></a>`}
                </div>
              </div>`).join('')}</div>
          </div>`).join('') || '<div class="alert alert-light">Нічого не знайдено.</div>'}`;
      const qi = $('#bq'); let tm;
      qi.addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(() => { this.q = qi.value; this.catalog(t).then(() => { const x = $('#bq'); x.focus(); x.setSelectionRange(x.value.length, x.value.length); }); }, 250); });
      $$('.cat-card .card-header', t).forEach((h) => h.addEventListener('click', () => { const c = h.parentElement; c.classList.toggle('open'); c.classList.contains('open') ? this.open.add(c.dataset.cat) : this.open.delete(c.dataset.cat); }));
      $('#b-all').onclick = () => { ctx.catalog.categories.forEach((c) => this.open.add(c.code)); this.catalog(t); };
      $('#b-none').onclick = () => { this.open.clear(); this.catalog(t); };
      $$('[data-prev]', t).forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); this.preview(b.dataset.prev); }));
      $$('[data-new]', t).forEach((b) => b.addEventListener('click', (e) => { e.stopPropagation(); this.create(b.dataset.new, b); }));
      if (ctx.params.blank) { const no = ctx.params.blank; ctx.params.blank = null; if (all().some((b) => b.no === no)) this.preview(no); }
    },
    preview(no) {
      const b = ctx.catalog.categories.flatMap((c) => c.blanks).find((x) => x.no === no);
      let page = 1;
      const m = modal(`Додаток ${no}. ${b.title}`, `<div class="doc-preview text-center"><img id="pv" style="max-width:100%;border:1px solid var(--bs-border-color);background:#fff" src="${url(`blanks/${no}/preview.png`)}?page=1"></div>
        <div class="d-flex gap-2 justify-content-center mt-2"><button class="btn btn-sm btn-outline-secondary" id="pp">‹ Попередня</button><button class="btn btn-sm btn-outline-secondary" id="pn">Наступна ›</button></div>`,
      [{ label: '<i class="bi bi-download"></i> Завантажити', cls: 'btn-outline-primary', onClick: () => { window.location.href = url(`blanks/${no}/download`); return true; } },
        ...(canCreate(b) ? [{ label: '<i class="bi bi-magic"></i> Заповнити', cls: 'btn-primary', onClick: () => this.create(no) }] : []),
        { label: 'Закрити' }], { wide: true });
      const img = m.querySelector('#pv');
      img.onerror = () => { if (page > 1) { page -= 1; img.src = `${url(`blanks/${no}/preview.png`)}?page=${page}`; } };
      m.querySelector('#pn').onclick = () => { page += 1; img.src = `${url(`blanks/${no}/preview.png`)}?page=${page}`; };
      m.querySelector('#pp').onclick = () => { if (page > 1) { page -= 1; img.src = `${url(`blanks/${no}/preview.png`)}?page=${page}`; } };
    },
    async create(no, btn) {
      const b = ctx.catalog.categories.flatMap((c) => c.blanks).find((x) => x.no === no);
      const units = ctx.catalog.units;
      const go = async (unit) => {
        const d = await act(btn, () => api('docs', { method: 'POST', body: { blank: no, unit: unit || null } }), 'Документ створено — поля заповнено автоматично');
        openDoc(d.id);
      };
      if (b.needs_unit) {
        modal(`Новий документ: ${b.title}`, `<label class="form-label">Структурний підрозділ (комісія, орган)</label>
          <select class="form-select" id="nu">${unitEntries(units).map(([k, u]) => `<option value="${esc(k)}">${esc(u.nom)}${u.short ? ` (${esc(u.short)})` : ''}</option>`).join('')}</select>
          `,
        [{ label: 'Скасувати' }, { label: 'Створити', cls: 'btn-primary', onClick: (m) => go(m.querySelector('#nu').value) }]);
      } else await go(null);
    },
    async list(t, kind) {
      const status = { work: 'work', signing: 'signing', archive: 'archive' }[kind];
      const r = await api(`docs?status=${status}`);
      const units = ctx.settings.units;
      t.innerHTML = card({ work: 'Документи в роботі', signing: 'На підписі', archive: 'Підписані та заархівовані' }[kind], r.documents.length ? `
        <div class="table-responsive"><table class="table table-sm corp-table align-middle mb-0"><thead><tr><th>Документ</th><th>Підрозділ</th><th>Дата</th><th>Індекс</th><th>Статус</th><th>Оновлено</th><th></th></tr></thead><tbody>
        ${r.documents.map((d) => `<tr class="clickable" data-open="${d.id}"><td><b>${esc(d.title)}</b><div class="small-note">${esc(d.subject || '')}</div></td><td>${esc(units[d.unit]?.short || '')}</td><td>${dnum(d.doc_date)}</td><td>${esc(d.reg_number || '—')}</td><td>${badge(d.status, d.status_label)}</td><td class="small">${dt(d.updated_at)}</td>
          <td class="text-end">${d.paperless_id ? `<a class="btn btn-sm btn-outline-success" href="${BASE}documents/${d.paperless_id}/details" title="Відкрити в архіві"><i class="bi bi-archive"></i></a>` : ''}</td></tr>`).join('')}
        </tbody></table></div>` : `<div class="small-note">${kind === 'work' ? 'Немає документів у роботі — створіть документ на вкладці «Бланки».' : 'Документів немає.'}</div>`);
      $$('[data-open]', t).forEach((tr) => tr.addEventListener('click', (e) => { if (e.target.closest('a')) return; openDoc(+tr.dataset.open); }));
    },
  };

  // ================================================================== РЕДАКТОР ДОКУМЕНТА
  const DocView = {
    d: null, vals: null, saved: null, dirty: false,
    async render(id) {
      const [d] = await Promise.all([api(`docs/${id}`), ctx.catalog ? null : api('blanks').then((c) => { ctx.catalog = c; })]);
      this.d = d; this.vals = clone(d.values); this.saved = clone(d.values); this.dirty = false;
      const locked = ['signing', 'partially_signed', 'review', 'signed', 'archived', 'void'].includes(d.status);
      const fin = KIND_FIN.includes(d.kind);   // складається лише в VNESOK — тут тільки перегляд
      const editable = canEdit() && !locked && !fin;
      root.innerHTML = `
        <div class="corp-toolbar">
          <button class="btn btn-sm btn-outline-secondary" id="back"><i class="bi bi-arrow-left"></i> До списку</button>
          <h4 class="mb-0 ms-2 corp-h">${esc(d.blank.title)} <small class="muted">· додаток ${esc(d.blank.no)} · ред. v${d.version}</small></h4> <span id="dstatus">${badge(d.status, d.status_label)}</span>
          ${d.reg_number ? `<span class="badge text-bg-light">№ ${esc(d.reg_number)}</span>` : ''}
          <span class="corp-spacer"></span><span class="saved-ind" id="saved">${editable ? 'Зміни зберігаються автоматично' : ''}</span>
          ${editable ? '<button class="btn btn-sm btn-success" id="save"><i class="bi bi-save"></i> Зберегти</button><button class="btn btn-sm btn-outline-primary" id="render"><i class="bi bi-file-earmark-pdf"></i> Сформувати файли</button><button class="btn btn-sm btn-warning" id="tosign"><i class="bi bi-pen"></i> На підпис</button>' : ''}
          ${canEdit() && !fin && ['signing', 'partially_signed', 'signed', 'archived'].includes(d.status) ? '<button class="btn btn-sm btn-outline-secondary" id="newver">Нова редакція</button>' : ''}
          ${canEdit() && ['signing', 'partially_signed'].includes(d.status) ? '<button class="btn btn-sm btn-outline-danger" id="cancelsign">Скасувати підписання</button>' : ''}
          ${d.status === 'signed' && !d.paperless_id && isStaff() && !fin ? '<button class="btn btn-sm btn-outline-success" id="arch"><i class="bi bi-archive"></i> В архів</button>' : ''}
          ${d.paperless_id ? `<a class="btn btn-sm btn-outline-success" href="${BASE}documents/${d.paperless_id}/details"><i class="bi bi-archive"></i> Відкрити в архіві</a>` : ''}
          ${isStaff() && ctx.status.strike && ['signed', 'archived'].includes(d.status) ? '<button class="btn btn-sm btn-primary" id="strikecast" title="Надіслати PDF документа в кімнати «Засідання» груп Strike"><i class="bi bi-broadcast"></i> Розіслати в Strike</button>' : ''}
          ${canEdit() && !['review', 'signed', 'archived', 'void'].includes(d.status) ? `<div class="btn-group"><button class="btn btn-sm btn-outline-danger" id="void" title="Анулювати">Анулювати</button>${['draft', 'ready'].includes(d.status) && !d.reg_number ? '<button class="btn btn-sm btn-outline-danger" id="del" title="Видалити чернетку"><i class="bi bi-trash"></i></button>' : ''}</div>` : ''}
        </div>
        ${fin ? '<div class="alert alert-light py-2"><i class="bi bi-lock"></i> Звіт і Кошторис на півріччя складаються лише в VNESOK — Головою або Головним бухгалтером. Тут їх можна тільки переглянути.</div>' : ''}
        ${d.parent_id ? `<div class="alert alert-light py-2">Цей документ є додатком до <a href="#" id="toparent">документа №${d.parent_id}</a>; позначку «Додаток …» буде розміщено в колонтитулі першої сторінки.</div>` : ''}
        <div class="row">
          <div class="col-xxl-8 col-xl-7">
            ${fin ? '<div id="fin"></div>' : card('Реквізити', '<div id="req"></div>') + card('Бланк — заповнення', '<div id="paper"></div>', { tools: '' })}
          </div>
          <div class="col-xxl-4 col-xl-5">
            ${editable && !fin ? card('<i class="bi bi-stars"></i> ШІ-помічник', `<div class="ai-box"><label class="form-label small mb-1">Опишіть, що має бути в документі (подія, рішення, особи, дати, суми) — ШІ заповнить поля за правилами Інструкції</label><textarea class="form-control form-control-sm" id="ai-desc" placeholder="Напр.: засідання профкому 12.11.2026, затвердили план заходів на ІІ семестр, доповідала Ольга Данилко, 7 за, 1 утримався…"></textarea>
              <div class="d-flex gap-2 align-items-center mt-2"><button class="btn btn-sm btn-primary" id="ai-fill"><i class="bi bi-magic"></i> Заповнити</button><div class="form-check small"><input class="form-check-input" type="checkbox" id="ai-over"><label class="form-check-label" for="ai-over">замінити заповнені поля</label></div></div>
              <div id="ai-notes" class="small mt-2"></div></div>`) : ''}
            ${fin ? '' : card('Перевірка за Інструкцією', `<div id="checks"></div>
              <div class="d-flex gap-2 mt-2"><button class="btn btn-sm btn-outline-primary" id="chk"><i class="bi bi-check2-square"></i> Перевірити</button><button class="btn btn-sm btn-outline-primary" id="ai-rev"><i class="bi bi-robot"></i> Перевірка ШІ</button></div><div id="ai-review" class="mt-2"></div>`)}
            ${card('Додатки', '<div id="atts"></div>')}
            ${card('Файли та перегляд', '<div id="files"></div>')}
            ${card('Підписання', '<div id="signs"></div>')}
            ${card('Історія', `<ul class="small mb-0 ps-3">${(d.audit || []).slice(0, 15).map((a) => `<li>${dt(a.ts)} — ${esc(a.actor)}: ${esc(a.action)}</li>`).join('') || '<li>—</li>'}</ul>`)}
          </div>
        </div>`;
      $('#back').onclick = async () => { await this.save().catch(() => {}); navigate('corp/blanky'); };
      $('#toparent')?.addEventListener('click', async (e) => { e.preventDefault(); await this.save().catch(() => {}); openDoc(d.parent_id); });
      $('#save')?.addEventListener('click', (e) => act(e.currentTarget, () => this.save(true), 'Збережено'));
      $('#render')?.addEventListener('click', (e) => act(e.currentTarget, async () => { await this.save(); const r = await api(`docs/${d.id}/render`, { method: 'POST' }); if (r.errors?.length) toast(r.errors.join('; '), 'err'); await this.render(d.id); }, 'Файли сформовано'));
      $('#tosign')?.addEventListener('click', async () => { await this.save(); this.signDialog(); });
      $('#newver')?.addEventListener('click', (e) => act(e.currentTarget, async () => { const n = await api(`docs/${d.id}/new-version`, { method: 'POST' }); openDoc(n.id); }, 'Створено нову редакцію'));
      $('#cancelsign')?.addEventListener('click', (e) => { if (confirm('Скасувати запит на підпис? Надіслані посилання перестануть діяти.')) act(e.currentTarget, () => api(`docs/${d.id}/cancel-signing`, { method: 'POST' }), 'Підписання скасовано').then(() => this.render(d.id)); });
      $('#arch')?.addEventListener('click', (e) => act(e.currentTarget, () => api(`docs/${d.id}/archive`, { method: 'POST' }), 'Документ передано в архів').then(() => this.render(d.id)));
      $('#strikecast')?.addEventListener('click', (e) => quiet(act(e.currentTarget, () => this.strikeDialog())));
      $('#void')?.addEventListener('click', (e) => { const why = prompt('Причина анулювання:'); if (why !== null) act(e.currentTarget, () => api(`docs/${d.id}/void`, { method: 'POST', body: { reason: why } }), 'Анульовано').then(() => this.render(d.id)); });
      $('#del')?.addEventListener('click', (e) => { if (confirm('Видалити чернетку?')) act(e.currentTarget, () => api(`docs/${d.id}`, { method: 'DELETE' }), 'Чернетку видалено').then(() => { this.d = null; navigate('corp/blanky'); }); });
      if ($('#chk')) $('#chk').onclick = (e) => act(e.currentTarget, async () => { await this.save(); const r = await api(`docs/${d.id}/checks`, { method: 'POST' }); this.showChecks(r.checks); });
      if ($('#ai-rev')) $('#ai-rev').onclick = (e) => act(e.currentTarget, async () => { await this.save(); const r = await api(`docs/${d.id}/ai/review`, { method: 'POST', body: { force: e.shiftKey } }); this.showReview(r); });
      $('#ai-fill')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        await this.save();
        const r = await api(`docs/${d.id}/ai/fill`, { method: 'POST', body: { description: $('#ai-desc').value, overwrite: $('#ai-over').checked } });
        const n = Object.keys(r.values || {}).length;
        await this.render(d.id);
        $('#ai-notes').innerHTML = `${n ? `<div class="pos">Заповнено полів: ${n}.</div>` : ''}${r.notes ? `<div class="muted">${md(r.notes)}</div>` : ''}`;
      }));
      if (d.checks?.length) this.showChecks(d.checks);
      if (d.ai_review) this.showReview(d.ai_review);
      if (fin) await Fin.render($('#fin'), d, editable);
      else { this.renderReq(editable); this.renderPaper(editable); }
      this.renderAtts(editable); this.renderFiles(); this.renderSigns();
      root.addEventListener('input', this.onInput);
      root.addEventListener('change', this.onInput);
    },
    // ------------------------------------------------ збереження
    onInput: (e) => {
      const el = e.target; const dv = DocView;
      if (!dv.d || !root.contains(el)) return;
      if (el.dataset.k) { dv.vals[el.dataset.k] = el.type === 'number' ? (el.value === '' ? '' : el.value) : el.value; el.classList.toggle('filled', !!el.value); dv.touch(); if (el.dataset.words) dv.words(el); }
      else if (el.dataset.g) { (dv.vals[el.dataset.g] ||= [])[+el.dataset.i] = el.value; dv.touch(); }
      else if (el.dataset.t) { const rows = (dv.vals[el.dataset.t] ||= []); (rows[+el.dataset.r] ||= [])[+el.dataset.c] = el.value; dv.touch(); }
      else if (el.dataset.q) { const qs = (dv.vals.questions ||= []); const q = (qs[+el.dataset.q] ||= {}); const f = el.dataset.f;
        if (['heard', 'decided'].includes(f)) (q[f] ||= [])[+el.dataset.i] = el.value; else q[f] = f === 'title' ? el.value : el.value; dv.touch(); }
      else if (el.dataset.path) { dv.vals.__fin = dv.vals.__fin || {}; dv.vals.__fin[el.dataset.path] = el.value; dv.touch(); }
    },
    words(el) {
      const span = el.parentElement.querySelector(`.field-words[data-for="${el.dataset.k}"]`); if (!span) return;
      const v = parseFloat(String(el.value).replace(/\s/g, '').replace(',', '.'));
      span.textContent = Number.isFinite(v) ? `→ ${nf.format(v)} (словами — автоматично)` : '';
    },
    touch() {
      this.dirty = true; if (!root || !ctx) return; const s = $('#saved'); if (s) { s.textContent = 'Є незбережені зміни…'; s.classList.add('dirty'); }
      clearTimeout(ctx.saveTimer); ctx.saveTimer = setTimeout(() => quiet(this.save()), 1500);
    },
    changes() {
      const ch = {};
      for (const k of new Set([...Object.keys(this.vals), ...Object.keys(this.saved || {})])) {
        if (k === '__fin') continue;
        if (JSON.stringify(this.vals[k] ?? null) !== JSON.stringify(this.saved[k] ?? null)) ch[k] = this.vals[k] ?? null;
      }
      if (this.vals.__fin) Object.assign(ch, this.vals.__fin);
      return ch;
    },
    async save(force = false) {
      if (!this.d || (!this.dirty && !force)) return;
      const ch = this.changes(); if (!Object.keys(ch).length) { this.dirty = false; this.mark('Збережено'); return; }
      clearTimeout(ctx.saveTimer);
      const r = await api(`docs/${this.d.id}`, { method: 'PATCH', body: { changes: ch } });
      this.saved = clone(r.values); const fin = this.vals.__fin; this.vals = { ...clone(r.values) };
      if (fin) { delete this.vals.__fin; }
      this.d.values = r.values; this.dirty = false;
      if (r.status && r.status !== this.d.status && root) { const st = $('#dstatus'); if (st) st.innerHTML = badge(r.status, r.status_label); this.d.status = r.status; } this.mark(`Збережено ${new Date().toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })}`);
      if (KIND_FIN.includes(this.d.kind) && fin) Fin.refreshTotals(r.values);
      return r;
    },
    mark(t) { if (!root) return; const s = $('#saved'); if (s) { s.textContent = t; s.classList.remove('dirty'); } },
    // ------------------------------------------------ реквізити
    renderReq(editable) {
      const d = this.d; const f = d.model.fields; const units = ctx.settings.units;
      const ro = editable ? '' : 'disabled';
      const parts = [];
      if (f.unit || d.blank.needs_unit) parts.push(`<div class="col-md-6"><label class="form-label small mb-0">Структурний підрозділ</label><select class="form-select form-select-sm" id="unit" ${ro}>${unitEntries(units).map(([k, u]) => `<option value="${esc(k)}" ${d.values.unit === k ? 'selected' : ''}>${esc(u.nom)}</option>`).join('')}</select></div>`);
      if (f.doc_date) parts.push(`<div class="col-md-3"><label class="form-label small mb-0">Дата документа</label><input type="date" class="form-control form-control-sm" data-k="doc_date" value="${esc(d.values.doc_date || '')}" ${ro}></div>`);
      parts.push(`<div class="col-md-3"><label class="form-label small mb-0">Реєстраційний індекс</label><div class="form-control form-control-sm bg-transparent">${d.reg_number ? `<b>${esc(d.reg_number)}</b> від ${dnum(d.reg_date)}` : d.journal_preview ? `<span class="muted">буде ${esc(d.journal_preview)}</span>` : '<span class="muted">не реєструється</span>'}</div></div>`);
      
      $('#req').innerHTML = `<div class="row g-2">${parts.join('')}</div>`;
      $('#unit')?.addEventListener('change', (e) => act(null, async () => { await this.save(); await api(`docs/${d.id}`, { method: 'PATCH', body: { changes: { unit: e.target.value } } }); await this.render(d.id); }, 'Підрозділ змінено, підписантів оновлено'));
      $('#manreg')?.addEventListener('click', (e) => { e.preventDefault(); const n = prompt('Реєстраційний індекс (напр. 12/2026):'); if (n) act(null, () => api(`docs/${d.id}/register`, { method: 'POST', body: { manual_number: n } }), 'Індекс присвоєно').then(() => this.render(d.id)); });
    },
    // ------------------------------------------------ бланк
    renderPaper(editable) {
      const d = this.d; const m = d.model;
      const people = Object.values(ctx.settings.people || {}).map((p) => p.name).filter(Boolean);
      const html = [`<datalist id="dl-people">${[...new Set(people)].map((n) => `<option value="${esc(n)}">`).join('')}</datalist>`];
      let next = null; // пункти після списку (напр. «Контроль за виконанням…») — наскрізна нумерація
      for (const it of m.layout) {
        if (it.t === 'list') { html.push(this.item(it, editable)); next = (this.vals[it.key] || []).length + 1; continue; }
        if (it.t === 'p' && next && it.segs?.[0]?.s && /^\s*\d+\.\s/.test(it.segs[0].s)) {
          const c = { ...it, segs: [{ ...it.segs[0], s: it.segs[0].s.replace(/^(\s*)\d+\./, `$1${next}.`) }, ...it.segs.slice(1)] };
          next += 1; html.push(this.item(c, editable)); continue;
        }
        if (it.t !== 'br') next = null;
        html.push(this.item(it, editable));
      }
      $('#paper').innerHTML = `<div class="corp-paper">${html.join('')}</div>`;
      $$('#paper [data-pick]').forEach((b) => b.addEventListener('click', () => this.pick(b.dataset.pick)));
      $$('#paper [data-gadd]').forEach((b) => b.addEventListener('click', () => { (this.vals[b.dataset.gadd] ||= []).push(''); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-gdel]').forEach((b) => b.addEventListener('click', () => { const [g, i] = b.dataset.gdel.split(':'); this.vals[g].splice(+i, 1); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-gup]').forEach((b) => b.addEventListener('click', () => { const [g, i] = b.dataset.gup.split(':'); const a = this.vals[g]; if (+i > 0) { [a[+i - 1], a[+i]] = [a[+i], a[+i - 1]]; this.touch(); this.renderPaper(editable); } }));
      $$('#paper [data-tadd]').forEach((b) => b.addEventListener('click', () => { (this.vals[b.dataset.tadd] ||= []).push([]); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-tdel]').forEach((b) => b.addEventListener('click', () => { const [t, r] = b.dataset.tdel.split(':'); this.vals[t].splice(+r, 1); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-tfill]').forEach((b) => b.addEventListener('click', () => this.fillFrom(b.dataset.tfill)));
      $$('#paper table.grid').forEach((tb) => tb.addEventListener('paste', (e) => this.paste(e, tb.dataset.key, editable)));
      $$('#paper [data-qadd]').forEach((b) => b.addEventListener('click', () => { (this.vals.questions ||= []).push({ title: 'Про ', heard: [''], decided: [''] }); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-qdel]').forEach((b) => b.addEventListener('click', () => { this.vals.questions.splice(+b.dataset.qdel, 1); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-qladd]').forEach((b) => b.addEventListener('click', () => { const [q, f] = b.dataset.qladd.split(':'); ((this.vals.questions[+q] ||= {})[f] ||= []).push(''); this.touch(); this.renderPaper(editable); }));
      $$('#paper [data-qldel]').forEach((b) => b.addEventListener('click', () => { const [q, f, i] = b.dataset.qldel.split(':'); this.vals.questions[+q][f].splice(+i, 1); this.touch(); this.renderPaper(editable); }));
      $$('#paper textarea.fi').forEach((ta) => { const fit = () => { ta.style.height = 'auto'; ta.style.height = `${ta.scrollHeight + 2}px`; }; fit(); ta.addEventListener('input', fit); });
    },
    field(key, editable, opts = {}) {
      const d = this.d; const spec = d.model.fields[key] || {}; const v = this.vals[key] ?? '';
      const ro = editable ? '' : 'disabled';
      const auto = this.saved[key] !== undefined && JSON.stringify(this.saved[key]) === JSON.stringify(v) && !!v && ['date', 'name', 'unit', 'ayear', 'year'].includes(spec.kind) ? ' auto' : '';
      const cls = `fi${v ? ' filled' : ''}${auto}`;
      const title = esc(spec.label || key) + (spec.note ? ` (${esc(spec.note)})` : '');
      const ph = esc(spec.hint || spec.label || '');
      const w = (n) => `style="width:${Math.min(Math.max(n, 4), 40)}ch"`;
      switch (spec.kind) {
        case 'date': return `<input type="date" class="${cls}" data-k="${key}" value="${esc(v)}" title="${title}" ${ro}>`;
        case 'regnum': {
          if (['doc_number', 'reg_number'].includes(key)) return `<span class="regno" title="${title}">${d.reg_number ? `№ ${esc(d.reg_number)}` : d.journal_preview ? `№ ${esc(d.journal_preview)} (буде)` : esc(spec.template || '№ ___')}</span>`;
          const pick = /^(base|basis|approve_protocol|review_protocol)_number$/.test(key) ? `<button type="button" class="mini" data-pick="${key.replace('_number', '')}" title="Обрати документ">…</button>` : '';
          return `№ <input class="${cls}" data-k="${key}" value="${esc(String(v).replace(/^№\s*/, ''))}" placeholder="___/20__" title="${title}" ${w(9)} ${ro}>${pick}`;
        }
        case 'unit': return `<select class="${cls}" data-k="unit" title="${title}" disabled>${unitEntries(ctx.settings.units).map(([k, u]) => `<option value="${esc(k)}" ${v === k ? 'selected' : ''}>${esc(u.gen)}</option>`).join('')}</select>`;
        case 'name': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="Ім’я ПРІЗВИЩЕ" list="dl-people" title="${title}" ${w(22)} ${ro}>`;
        case 'people': return `<textarea class="${cls}" data-k="${key}" placeholder="${ph}" title="${title}" rows="2" ${ro}>${esc(v)}</textarea>`;
        case 'int': return `<input type="number" class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="${ph}" title="${title}" style="width:6ch" ${ro}>`;
        case 'amount': case 'count': return `<input class="${cls}" data-k="${key}" data-words="1" value="${esc(v)}" placeholder="${spec.kind === 'amount' ? 'сума, грн' : 'кількість'}" title="${title}" ${w(12)} ${ro}><span class="field-words" data-for="${key}"></span>`;
        case 'choice': return `<select class="${cls}" data-k="${key}" title="${title}" ${ro}><option value="">${esc((spec.options || []).join(' / '))}</option>${(spec.options || []).map((o) => `<option ${v === o ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
        case 'time': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="18:00 — 21:00" title="${title}" ${w(14)} ${ro}>`;
        case 'phone': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="67 123 45 67" title="${title}" ${w(14)} ${ro}>`;
        case 'iban': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="UA…" title="${title}" ${w(32)} ${ro}>`;
        case 'email': return `<input type="email" class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="email" title="${title}" ${w(24)} ${ro}>`;
        case 'ayear': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="2026/2027" title="${title}" ${w(10)} ${ro}>`;
        case 'year': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="2026" title="${title}" ${w(6)} ${ro}>`;
        case 'cell': return `<input class="${cls}" data-k="${key}" value="${esc(v)}" title="${title}" ${spec.numeric ? 'style="text-align:right"' : ''} ${ro}>`;
        default:
          if (spec.multiline || opts.block) return `<textarea class="${cls}" data-k="${key}" placeholder="${ph}" title="${title}" rows="2" ${ro}>${esc(v)}</textarea>`;
          if (spec.options) return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="${ph}" list="dl-${key}" title="${title}" ${w(ph.length || 12)} ${ro}><datalist id="dl-${key}">${spec.options.map((o) => `<option value="${esc(o)}">`).join('')}</datalist>`;
          return `<input class="${cls}" data-k="${key}" value="${esc(v)}" placeholder="${ph}" title="${title}" ${w(Math.max(String(v).length + 2, spec.short ? 10 : Math.min(ph.length + 1, 40)))} ${ro}>`;
      }
    },
    para(p, editable) {
      if (p.t === 'br') return '<div class="dp br"></div>';
      const segs = p.segs.map((s) => (s.k ? this.field(s.k, editable) : esc(s.s))).join('');
      return `<div class="dp j-${p.align || 'left'} ${p.bold ? 'b' : ''}">${segs}</div>`;
    },
    item(it, editable) {
      const d = this.d; const m = d.model;
      if (it.t === 'p' || it.t === 'br') return this.para(it, editable);
      if (it.t === 'att') {
        const atts = d.attachments.filter((a) => ['file', 'doc'].includes(a.source));
        return `<div class="att-slot"><b>Відмітка про наявність додатків</b> формується автоматично з вкладки «Додатки» (п. 10.3–10.4 Інструкції)${atts.length ? `: ${atts.length === 1 ? 'Додаток: ' + esc(atts[0].name) + ' …' : 'Додатки: ' + atts.map((a, i) => `${i + 1}. ${esc(a.name)}`).join('; ')}` : ' — зараз додатків немає, рядок не друкується.'}</div>`;
      }
      if (it.t === 'list') {
        const items = (this.vals[it.key] && this.vals[it.key].length) ? this.vals[it.key] : (editable ? [''] : []);
        if (!this.vals[it.key] || !this.vals[it.key].length) this.vals[it.key] = items.slice();
        const ph = it.placeholders || [];
        return `<div class="grp">${items.map((v, i) => `<div class="item"><div class="n">${i + 1}.</div><textarea class="fi ${v ? 'filled' : ''}" data-g="${it.key}" data-i="${i}" rows="1" placeholder="${esc(ph[Math.min(i, Math.max(ph.length - 1, 0))] || 'зміст пункту')}" ${editable ? '' : 'disabled'}>${esc(v)}</textarea>
          ${editable ? `<div class="tools"><button type="button" data-gup="${it.key}:${i}" title="Вище">↑</button> <button type="button" data-gdel="${it.key}:${i}" title="Видалити">×</button></div>` : '<div></div>'}</div>`).join('')}
          ${editable ? `<div class="tools"><button type="button" data-gadd="${it.key}">+ пункт</button> <span class="hint">нумерація і пункт про контроль — автоматично</span></div>` : ''}</div>`;
      }
      if (it.t === 'agenda') {
        const qs = this.vals.questions || [];
        return `<div class="grp"><div class="hint">Порядок денний формується з питань нижче:</div>${qs.map((q, i) => `<div class="dp">${i + 1}. ${esc(q.title || '…')}</div>`).join('') || '<div class="dp muted">—</div>'}</div>`;
      }
      if (it.t === 'questions') {
        const qs = this.vals.questions || [];
        const ord = ['першому', 'другому', 'третьому', 'четвертому', 'п’ятому', 'шостому', 'сьомому', 'восьмому', 'дев’ятому', 'десятому'];
        const ro = editable ? '' : 'disabled';
        const lst = (qi, f, arr, ph) => `${(arr && arr.length ? arr : ['']).map((v, i) => `<div class="item" style="display:grid;grid-template-columns:1.6rem 1fr auto;gap:.3rem"><div class="n">${i + 1}.</div><textarea class="fi ${v ? 'filled' : ''}" data-q="${qi}" data-f="${f}" data-i="${i}" rows="1" placeholder="${ph}" ${ro}>${esc(v)}</textarea>${editable ? `<button type="button" class="mini" data-qldel="${qi}:${f}:${i}">×</button>` : '<span></span>'}</div>`).join('')}${editable ? `<button type="button" class="mini" data-qladd="${qi}:${f}">+ ще</button>` : ''}`;
        return `${qs.map((q, i) => `<div class="q-card">
            <div class="d-flex gap-2 align-items-center"><b>По ${ord[i] || `${i + 1}-му`} питанню порядку денного:</b>${editable ? `<button type="button" class="mini ms-auto" data-qdel="${i}">Видалити питання</button>` : ''}</div>
            <input class="fi ${q.title ? 'filled' : ''}" style="width:100%" data-q="${i}" data-f="title" value="${esc(q.title || '')}" placeholder="Про … (формулювання питання)" ${ro}>
            <div class="lbl">СЛУХАЛИ:</div>${lst(i, 'heard', q.heard, 'посада Ім’я ПРІЗВИЩЕ (у родовому відмінку), який (яка) …')}
            <div class="lbl">ГОЛОСУВАЛИ:</div><div class="q-votes"><span><input type="number" min="0" class="fi" data-q="${i}" data-f="za" value="${esc(q.za ?? '')}" ${ro}> — «за»</span><span><input type="number" min="0" class="fi" data-q="${i}" data-f="proty" value="${esc(q.proty ?? '')}" ${ro}> — «проти»</span><span><input type="number" min="0" class="fi" data-q="${i}" data-f="utr" value="${esc(q.utr ?? '')}" ${ro}> — «утримались»</span></div>
            <div class="lbl">ВИРІШИЛИ:</div>${lst(i, 'decided', q.decided, 'зміст колективного рішення')}
          </div>`).join('')}${editable ? '<button type="button" class="mini" data-qadd="1">+ питання порядку денного</button>' : ''}${!qs.length ? '<div class="hint mt-1">Додайте питання — порядок денний і розділи «СЛУХАЛИ / ГОЛОСУВАЛИ / ВИРІШИЛИ» сформуються автоматично.</div>' : ''}`;
      }
      if (it.t === 'tbl') {
        if (it.kind === 'rows') {
          const cols = it.cols.slice(it.numcol ? 1 : 0);
          const rows = this.vals[it.key] || [];
          const src0 = { 2: 'registry', 3: 'registry', 4: 'registry', 5: 'registry', 18: 'protocol' }[d.blank.no];
          const src = isGuest() && src0 === 'registry' ? null : src0;   // журнали реєстрації — лише профкому
          return `<div class="hint mb-1">Таблиця заповнюється рядками; можна вставити дані з Excel (Ctrl+V у будь-яку клітинку).${src && editable ? ` <button type="button" class="mini" data-tfill="${src}">${src === 'registry' ? 'Заповнити з реєстру' : 'Заповнити з протоколу'}</button>` : ''}</div>
            <table class="bd grid" data-key="${it.key}"><thead><tr>${it.numcol ? '<th>№</th>' : ''}${cols.map((c) => `<th>${esc(c)}</th>`).join('')}${editable ? '<th></th>' : ''}</tr></thead><tbody>
            ${rows.map((r, ri) => `<tr>${it.numcol ? `<td class="rn">${ri + 1}</td>` : ''}${cols.map((c, ci) => `<td><input class="fi ${r[ci] ? 'filled' : ''}" data-t="${it.key}" data-r="${ri}" data-c="${ci}" value="${esc(r[ci] || '')}" ${editable ? '' : 'disabled'}></td>`).join('')}${editable ? `<td class="act"><button type="button" class="mini" data-tdel="${it.key}:${ri}">×</button></td>` : ''}</tr>`).join('')}
            </tbody></table>${editable ? `<button type="button" class="mini" data-tadd="${it.key}">+ рядок</button>` : ''}${!rows.length ? ` <span class="hint">Рядків немає — у файл потрапить незаповнена форма (${it.tpl_rows} рядки).</span>` : ''}`;
        }
        if (it.kind === 'cells') {
          const head = (it.head || []).map((r) => `<tr>${r.map((c) => `<th>${esc(c.s)}</th>`).join('')}</tr>`).join('');
          const body = it.rows.map((r) => `<tr>${r.map((c) => `<td ${c.span > 1 ? `colspan="${c.span}"` : ''}>${c.k ? this.field(c.k, editable) : c.paras ? c.paras.map((p) => this.para(p, editable)).join('') : esc(c.s || '')}</td>`).join('')}</tr>`).join('');
          let extra = '';
          if (it.extend && it.key) {
            const cols = it.cols.slice(it.cols[0]?.startsWith('№') ? 1 : 0);
            const rows = this.vals[it.key] || [];
            extra = `<div class="hint mt-1">Додаткові рядки:</div><table class="bd grid" data-key="${it.key}"><tbody>${rows.map((r, ri) => `<tr>${cols.map((c, ci) => `<td><input class="fi ${r[ci] ? 'filled' : ''}" data-t="${it.key}" data-r="${ri}" data-c="${ci}" value="${esc(r[ci] || '')}" placeholder="${esc(c)}" ${editable ? '' : 'disabled'}></td>`).join('')}${editable ? `<td class="act"><button type="button" class="mini" data-tdel="${it.key}:${ri}">×</button></td>` : ''}</tr>`).join('')}</tbody></table>${editable ? `<button type="button" class="mini" data-tadd="${it.key}">+ рядок</button>` : ''}${d.blank.no === '7' && editable ? ' <button type="button" class="mini" data-tfill="nomenclature">Заповнити з номенклатури</button>' : ''}`;
          }
          return `<table class="bd"><thead>${head}</thead><tbody>${body}</tbody></table>${extra}`;
        }
        // layout, addressee, sig
        return `<table class="nb"><tbody>${it.rows.map((r) => `<tr>${r.map((c) => `<td>${(c.paras || []).map((p) => this.para(p, editable)).join('')}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
      }
      return '';
    },
    paste(e, key, editable) {
      if (!editable || !key) return;
      const text = (e.clipboardData || window.clipboardData).getData('text');
      if (!text.includes('\t') && !text.includes('\n')) return;
      e.preventDefault();
      const el = e.target; const r0 = +el.dataset.r || 0; const c0 = +el.dataset.c || 0;
      const rows = text.replace(/\r/g, '').split('\n').filter((l, i, a) => l.length || i < a.length - 1).map((l) => l.split('\t'));
      const data = (this.vals[key] ||= []);
      rows.forEach((r, i) => { const row = (data[r0 + i] ||= []); r.forEach((v, j) => { row[c0 + j] = v.trim(); }); });
      this.touch(); this.renderPaper(editable); toast(`Вставлено рядків: ${rows.length}`, 'info');
    },
    async pick(prefix) {
      const kind = ['basis', 'base', 'approve_protocol', 'review_protocol'].includes(prefix) && !(this.d.blank.no === '14' || this.d.blank.no === '32' || this.d.blank.no === '57') ? 'protocol' : 'order';
      const r = await api(`related?kind=${prefix === 'base' && ['14', '32', '57'].includes(this.d.blank.no) ? 'any' : kind}`);
      const list = r.documents.filter((x) => x.id !== this.d.id);
      modal('Обрати документ', list.length ? `<div class="list-group">${list.map((x) => `<button type="button" class="list-group-item list-group-item-action" data-id="${x.id}"><b>${esc(x.title)}</b> № ${esc(x.number || '—')} від ${dnum(x.date)}<div class="small muted">${esc(x.subject || '')} · ${esc(x.status)}</div></button>`).join('')}</div>` : '<div class="small-note">Відповідних документів немає.</div>');
      $$('.corp-modal [data-id]', document).forEach((b) => b.addEventListener('click', async () => {
        b.closest('.corp-modal-back').remove();
        await this.save();
        const p = prefix === 'approve_protocol' || prefix === 'review_protocol' ? prefix : prefix;
        if (p === 'base' || p === 'basis') await act(null, () => api(`docs/${this.d.id}/fill-from`, { method: 'POST', body: { source: 'related', params: { doc_id: +b.dataset.id, prefix: p } } }), 'Заповнено з обраного документа');
        else { const x = list.find((y) => y.id === +b.dataset.id); this.vals[`${p}_date`] = x.date; this.vals[`${p}_number`] = x.number; this.touch(); await this.save(); }
        this.render(this.d.id);
      }));
    },
    async fillFrom(source) {
      await this.save();
      if (source === 'protocol') return this.pick('base').then(async () => {
        const src = this.vals.base_number ? (await api('related?kind=protocol')).documents.find((x) => x.number === this.vals.base_number) : null;
        if (src) await act(null, () => api(`docs/${this.d.id}/fill-from`, { method: 'POST', body: { source: 'protocol', params: { doc_id: src.id } } }), 'Реєстр присутніх заповнено з протоколу').then(() => this.render(this.d.id));
      });
      if (source === 'nomenclature') return act(null, () => api(`docs/${this.d.id}/fill-from`, { method: 'POST', body: { source, params: {} } }), 'Заповнено з номенклатури').then(() => this.render(this.d.id));
      const y = new Date().getFullYear();
      modal('Заповнити з реєстру', `<div class="row g-2"><div class="col"><label class="form-label small">З</label><input type="date" class="form-control form-control-sm" id="ff" value="${y}-01-01"></div><div class="col"><label class="form-label small">По</label><input type="date" class="form-control form-control-sm" id="ft" value="${y}-12-31"></div></div>`,
        [{ label: 'Скасувати' }, { label: 'Заповнити', cls: 'btn-primary', onClick: (m) => act(null, () => api(`docs/${this.d.id}/fill-from`, { method: 'POST', body: { source: 'registry', params: { from: m.querySelector('#ff').value, to: m.querySelector('#ft').value } } }), 'Журнал заповнено з реєстру').then(() => this.render(this.d.id)) }]);
    },
    // ------------------------------------------------ перевірки
    showChecks(list) {
      const items = (list || []).filter((c) => c.level !== 'ok' || c.clause);
      $('#checks').innerHTML = `<ul class="check-list small">${items.map((c) => `<li class="${c.ok ? 'ok' : c.level}">${esc(c.name)}${c.clause ? `<span class="clause">п. ${esc(c.clause)}</span>` : ''}${c.detail && !c.ok ? `<div class="muted">${esc(c.detail)}</div>` : c.detail && c.ok && c.clause === '6.13' ? `<div class="muted">${esc(c.detail)}</div>` : ''}</li>`).join('')}</ul>`;
    },
    showReview(r) {
      const lv = { error: 'error', warn: 'warn', info: 'info' };
      $('#ai-review').innerHTML = `${r.summary ? `<div class="small mb-1"><b>ШІ:</b> ${esc(r.summary)}</div>` : ''}${(r.findings || []).length ? `<ul class="check-list small">${r.findings.map((f) => `<li class="${lv[f.level] || 'info'}">${esc(f.text)}${f.clause ? ` <a class="clause" href="${BASE}corp/instruktsiia?p=${encodeURIComponent(f.clause)}" target="_blank">п. ${esc(f.clause)}</a>` : ''}${f.fix ? `<div class="muted">→ ${esc(f.fix)}</div>` : ''}</li>`).join('')}</ul>` : ''}<div class="small-note">${esc(r.instruction ? `За редакцією: ${r.instruction}` : '')}</div>`;
    },
    // ------------------------------------------------ додатки
    renderAtts(editable) {
      const d = this.d; const linked = d.blank.linked || [];
      const blanks = (ctx.catalog || { categories: [] }).categories.flatMap((c) => c.blanks);
      const titleOf = (no) => blanks.find((b) => b.no === no)?.title || `бланк ${no}`;
      const ready = d.attachments.filter((a) => ['file', 'doc'].includes(a.source));
      let n = 0;
      const gen = (d.blank.gen || '').replace('{unit_gen}', ctx.settings.units[d.unit]?.gen || 'комісії');
      const head = (k) => `<div class="att-mark">Додаток ${k}<br>${esc(gen)} Первинної профспілкової організації студентів Одеського національного економічного університету<br>від ${d.values.doc_date ? dnum(d.values.doc_date) : '__.__.____'} № ${esc(d.reg_number || d.journal_preview || '____')}</div>`;
      $('#atts').innerHTML = `${d.attachments.map((a) => {
        const isReady = ['file', 'doc'].includes(a.source); if (isReady) n += 1;
        const match = linked.find((no) => a.source === 'expected' && a.name.toLowerCase().includes(titleOf(no).toLowerCase().split(' ')[0].slice(0, 6)));
        return `<div class="att-item ${a.source === 'expected' ? 'expected' : ''}" data-aid="${a.id}">
          <div class="att-head"><span class="num">${isReady ? `Додаток ${n}` : 'Очікується'}</span>
            <input class="form-control form-control-sm" data-aname="${a.id}" value="${esc(a.name)}" ${editable ? '' : 'disabled'} title="Назва додатка (незмінна, п. 10.2)">
            ${editable ? `<button class="btn btn-sm btn-outline-secondary" data-aup="${a.id}" title="Вище">↑</button><button class="btn btn-sm btn-outline-danger" data-adel="${a.id}" title="Видалити">×</button>` : ''}</div>
          <div class="small mt-1 d-flex flex-wrap gap-2 align-items-center">
            ${a.source === 'file' ? `<a href="${url(`docs/${d.id}/attachments/${a.id}/file`)}" target="_blank"><i class="bi bi-file-earmark-pdf"></i> ${esc(a.orig_name || 'файл')}</a> · ${a.pages || '?'} арк.` : ''}
            ${a.source === 'doc' ? `<a href="#" data-gochild="${a.linked_doc_id}"><i class="bi bi-file-earmark-text"></i> документ №${a.linked_doc_id}</a> ${a.linked ? badge(a.linked.status, a.linked.status) : ''}` : ''}
            ${editable && isReady ? `<label>прим. <input type="number" min="1" style="width:4rem" class="form-control form-control-sm d-inline-block" data-acopies="${a.id}" value="${a.copies || 1}"></label><label class="form-check-label"><input type="checkbox" class="form-check-input" data-astap="${a.id}" ${a.stapled ? 'checked' : ''}> зброшуровано</label>` : ''}
            ${editable && a.source === 'expected' ? `<label class="btn btn-sm btn-outline-primary mb-0"><i class="bi bi-upload"></i> Завантажити файл<input type="file" hidden data-afile="${a.id}"></label>${match ? `<button class="btn btn-sm btn-outline-primary" data-anew="${match}:${a.id}"><i class="bi bi-magic"></i> Створити з бланка ${esc(match)}</button>` : ''}` : ''}
          </div>${isReady ? head(n) : ''}</div>`;
      }).join('') || '<div class="small-note mb-2">Додатків немає.</div>'}
      ${editable ? `<div class="d-flex flex-wrap gap-2 mt-1"><label class="btn btn-sm btn-primary mb-0"><i class="bi bi-plus-lg"></i> Дозавантажити додаток<input type="file" hidden id="anew" multiple></label>
        ${linked.map((no) => `<button class="btn btn-sm btn-outline-primary" data-anew="${esc(no)}:"><i class="bi bi-magic"></i> ${esc(titleOf(no))}</button>`).join('')}
        <button class="btn btn-sm btn-outline-secondary" id="alink"><i class="bi bi-link-45deg"></i> Пов’язати документ</button></div>
        ` : ''}`;
      const up = async (files, attId) => {
        for (const f of files) {
          const fd = new FormData(); fd.append('file', f); fd.append('name', attId ? (d.attachments.find((a) => a.id === attId)?.name || '') : f.name.replace(/\.[^.]+$/, ''));
          if (attId) fd.append('att_id', attId);
          await api(`docs/${d.id}/attachments`, { method: 'POST', form: fd });
        }
      };
      $('#anew')?.addEventListener('change', (e) => act(null, () => up(Array.from(e.target.files)), 'Додаток завантажено').then(() => this.render(d.id)));
      $$('[data-afile]').forEach((i) => i.addEventListener('change', () => act(null, () => up(Array.from(i.files), +i.dataset.afile), 'Додаток завантажено').then(() => this.render(d.id))));
      $$('[data-aname]').forEach((i) => i.addEventListener('change', () => quiet(api(`docs/${d.id}/attachments/${i.dataset.aname}`, { method: 'PATCH', body: { name: i.value } }))));
      $$('[data-acopies]').forEach((i) => i.addEventListener('change', () => quiet(api(`docs/${d.id}/attachments/${i.dataset.acopies}`, { method: 'PATCH', body: { copies: +i.value || 1 } }))));
      $$('[data-astap]').forEach((i) => i.addEventListener('change', () => quiet(api(`docs/${d.id}/attachments/${i.dataset.astap}`, { method: 'PATCH', body: { stapled: i.checked ? 1 : 0 } }))));
      $$('[data-adel]').forEach((b) => b.addEventListener('click', () => { if (confirm('Видалити додаток?')) act(b, () => api(`docs/${d.id}/attachments/${b.dataset.adel}`, { method: 'DELETE' })).then(() => this.render(d.id)); }));
      $$('[data-aup]').forEach((b) => b.addEventListener('click', () => { const ids = d.attachments.map((a) => a.id); const i = ids.indexOf(+b.dataset.aup); if (i > 0) { [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]]; act(b, () => api(`docs/${d.id}/attachments/order`, { method: 'POST', body: { order: ids } })).then(() => this.render(d.id)); } }));
      $$('[data-anew]').forEach((b) => b.addEventListener('click', () => { const [no, aid] = b.dataset.anew.split(':'); act(b, async () => { await this.save(); return api('docs', { method: 'POST', body: { blank: no, unit: d.unit, attach_to: d.id, attach_id: aid ? +aid : null } }); }, 'Документ-додаток створено').then((nd) => openDoc(nd.id)); }));
      $$('[data-gochild]').forEach((a) => a.addEventListener('click', async (e) => { e.preventDefault(); await this.save().catch(() => {}); openDoc(+a.dataset.gochild); }));
      $('#alink')?.addEventListener('click', async () => {
        const r = await api('docs?status=all');
        const list = r.documents.filter((x) => x.id !== d.id && !x.parent_id && x.status !== 'void');
        modal('Пов’язати документ SPILKA як додаток', `<div class="list-group">${list.map((x) => `<button class="list-group-item list-group-item-action" data-lid="${x.id}"><b>${esc(x.title)}</b> ${x.reg_number ? `№ ${esc(x.reg_number)}` : ''}<div class="small muted">${esc(x.subject || '')}</div></button>`).join('') || '<div class="small-note">Документів немає.</div>'}</div>`);
        $$('.corp-modal [data-lid]', document).forEach((b) => b.addEventListener('click', () => { b.closest('.corp-modal-back').remove(); act(null, () => api(`docs/${d.id}/attachments/link`, { method: 'POST', body: { doc_id: +b.dataset.lid } }), 'Пов’язано').then(() => this.render(d.id)); }));
      });
    },
    // ------------------------------------------------ файли
    renderFiles() {
      const d = this.d;
      const label = { generated: '', package: '', signature: 'підпис', signed: 'підписаний', manual: 'ручний', meeting: 'запис засідання' };
      const pdf = d.files.find((f) => f.role === 'generated' && f.fmt === 'pdf');
      const pkg = d.files.find((f) => f.filename.endsWith('з додатками.pdf'));
      $('#files').innerHTML = `${d.files.length ? `<div class="d-flex flex-wrap gap-1">${d.files.map((f) => `<a class="btn btn-sm btn-outline-secondary" href="${url(`docs/${d.id}/files/${f.id}`)}" target="_blank" title="${esc(f.filename)}"><i class="bi bi-${f.fmt === 'pdf' ? 'file-earmark-pdf' : f.fmt === 'docx' ? 'file-earmark-word' : f.fmt.startsWith('xls') ? 'file-earmark-excel' : ['ogg', 'opus', 'mp4', 'm4a'].includes(f.fmt) ? 'file-earmark-music' : f.fmt === 'txt' ? 'file-earmark-text' : 'patch-check'}"></i> ${esc(f.fmt.toUpperCase())}${f.filename.startsWith('Додаток') ? ` · ${esc(f.filename.split(' — ')[0])}` : ''}${pkg && f.id === pkg.id ? ' · з додатками' : ''}${label[f.role] ? ` · ${label[f.role]}` : ''}</a>`).join('')}</div>` : '<div class="small-note">Файли ще не сформовано — натисніть «Сформувати файли».</div>'}
        ${pdf ? `<div class="doc-preview mt-2"><img id="pvimg" alt="Сторінка 1" src="${url(`docs/${d.id}/preview.png`)}?page=1${pkg ? '&package=true' : ''}&t=${Date.now()}"></div><div class="d-flex gap-2 justify-content-center mt-1"><button class="btn btn-sm btn-outline-secondary" id="pvp">‹</button><span class="small" id="pvn">1</span><button class="btn btn-sm btn-outline-secondary" id="pvx">›</button></div>` : ''}`;
      if (pdf) {
        let page = 1; const img = $('#pvimg'); const set = () => { img.src = `${url(`docs/${d.id}/preview.png`)}?page=${page}${pkg ? '&package=true' : ''}`; $('#pvn').textContent = page; };
        img.onerror = () => { if (page > 1) { page -= 1; set(); } };
        $('#pvx').onclick = () => { page += 1; set(); }; $('#pvp').onclick = () => { if (page > 1) { page -= 1; set(); } };
      }
    },
    // ------------------------------------------------ підписання
    renderSigns() {
      const d = this.d; const sigs = d.signatures.filter((s) => s.status !== 'canceled');
      const mailOk = ctx.status.mail;
      $('#signs').innerHTML = `${sigs.length ? sigs.map((s) => `<div class="sig-row"><div><div><b>${esc(s.position || s.role)}</b>: ${esc(s.name || '—')}${s.role === 'external' ? ' <span class="badge text-bg-light">e-mail вказано вручну</span>' : ''}</div><div class="small muted">${esc(s.email || 'без e-mail')} · ${s.method === 'paper' ? 'власноруч' : 'КЕП'}${String(s.deeplink || '').startsWith('strike:') ? ' · <span class="badge sg-strike"><i class="bi bi-chat-square-dots"></i> Strike</span>' : ''}${s.signed_at ? ` · ${dt(s.signed_at)}` : s.sent_at ? ` · надіслано ${dt(s.sent_at)}` : ''}${s.comment ? `<div class="neg">${esc(s.comment)}</div>` : ''}</div></div>
          <div class="text-end"><span class="badge sg-${s.status}">${esc(SIG_LABEL[s.status] || s.status)}</span>
          ${['sent', 'pending'].includes(s.status) && ['signing', 'partially_signed'].includes(d.status) ? `<div class="mt-1 d-flex gap-1 justify-content-end">${s.email ? `<button class="btn btn-sm btn-outline-secondary" data-resend="${s.id}" title="Надіслати ще раз"><i class="bi bi-envelope"></i></button>` : ''}${isStaff() || (s.email || '').toLowerCase() === myEmail() ? `<label class="btn btn-sm btn-outline-success mb-0" title="Завантажити підписаний PDF (PAdES-B-LTA — е-підпис для тривалого (архівного) зберігання)"><i class="bi bi-upload"></i><input type="file" hidden accept=".pdf,application/pdf" data-sigup="${s.id}"></label>` : ''}${isStaff() ? `<button class="btn btn-sm btn-outline-secondary" data-paper="${s.id}" title="Підписано власноруч">✍</button>` : ''}</div>` : ''}</div></div>`).join('')
        : `<div class="small-note">Документ ще не надсилався на підпис.</div>`}
        ${!mailOk && !ctx.status.strike ? '<div class="alert alert-warning py-1 small mt-2 mb-0">Strike не підключено — документи на підпис не доставляються; після «На підпис» SPILKA покаже особисті посилання для передачі вручну.</div>' : ''}`;
      $$('[data-resend]').forEach((b) => b.addEventListener('click', () => act(b, () => api(`docs/${d.id}/signatures/${b.dataset.resend}/resend`, { method: 'POST' }), 'Лист надіслано повторно')));
      $$('[data-sigup]').forEach((i) => i.addEventListener('change', () => { const fd = new FormData(); fd.append('file', i.files[0]); act(null, () => api(`docs/${d.id}/signatures/${i.dataset.sigup}/upload`, { method: 'POST', form: fd }), 'Підпис додано').then(() => this.render(d.id)); }));
      $$('[data-paper]').forEach((b) => b.addEventListener('click', () => { const note = prompt('Примітка (необов’язково):', 'Підписано власноруч'); if (note !== null) act(b, () => api(`docs/${d.id}/signatures/${b.dataset.paper}/paper`, { method: 'POST', body: { note } }), 'Позначено').then(() => this.render(d.id)); }));
    },
    async strikeDialog() {
      const d = this.d;
      const info = await api(`docs/${d.id}/strike`);
      if (info.error) throw new Error(info.error);
      if (!info.targets.length) throw new Error('У Strike ще немає жодної групи — синхронізуйте посадових осіб у «Налаштуваннях ППОС».');
      const kinds = { profkom: 1, profburo: 2, commission: 3, temp_commission: 4, working_group: 5 };
      const targets = info.targets.slice().sort((a, b) => (kinds[a.kind] || 9) - (kinds[b.kind] || 9) || a.name.localeCompare(b.name, 'uk'));
      const hist = info.history || [];
      const m = modal('Розіслати в групи Strike', `
        <p class="small mb-2"><b>${esc(d.blank.title)}</b>${d.reg_number ? ` № ${esc(d.reg_number)}` : ''} — PDF документа (разом із додатками) з’явиться в кімнатах «Засідання» обраних груп Strike з переліком підписантів.</p>
        <div class="d-flex gap-2 mb-1 small"><a href="#" data-all="1">усі</a><a href="#" data-all="0">жодної</a></div>
        <div class="corp-strike-targets">${targets.map((t) => `<label class="form-check"><input class="form-check-input" type="checkbox" data-t="${esc(t.unit_id)}" checked> <span class="form-check-label">${esc(t.name)} <span class="muted small">· ${esc(KIND_LABEL[t.kind] || t.kind)}</span></span></label>`).join('')}</div>
        <label class="form-label small mt-2 mb-0">Коментар (необов’язково)</label>
        <textarea class="form-control form-control-sm" id="sc-note" rows="2" placeholder="Напр.: До відома й виконання"></textarea>
        <div class="form-check small mt-2"><input class="form-check-input" type="checkbox" id="sc-ping" checked><label class="form-check-label" for="sc-ping">Сповістити всіх учасників груп (@room)</label></div>
        ${hist.length ? `<div class="small muted mt-2">Уже розсилали: ${hist.slice(0, 3).map((h) => `${esc(dt(h.at))} — ${esc(h.by)} (${h.sent}/${h.total})`).join('; ')}</div>` : ''}`, [
        { label: 'Скасувати' },
        { label: '<i class="bi bi-broadcast"></i> Розіслати', cls: 'btn-primary', onClick: async (mm, btn) => {
          const units = Array.from(mm.querySelectorAll('[data-t]')).filter((i) => i.checked).map((i) => i.dataset.t);
          if (!units.length) { toast('Оберіть хоча б одну групу', 'err'); return true; }
          btn.disabled = true;
          const r = await api(`docs/${d.id}/strike/broadcast`, { method: 'POST', body: { units: units.length === targets.length ? null : units, note: mm.querySelector('#sc-note').value, mention_all: mm.querySelector('#sc-ping').checked } });
          const failed = (r.results || []).filter((x) => !x.ok);
          toast(`Розіслано в Strike: ${r.sent} з ${r.total}${failed.length ? ` (не вдалося: ${failed.map((x) => x.short || x.name).join(', ')})` : ''}`, failed.length ? 'err' : 'ok');
        } }]);
      m.querySelectorAll('[data-all]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); m.querySelectorAll('[data-t]').forEach((i) => { i.checked = a.dataset.all === '1'; }); }));
    },
    async signDialog() {
      const d = this.d;
      const r = await api(`docs/${d.id}/signers`);
      if (r.guest) return this.guestSignDialog(r);
      const list = (r.current.filter((s) => s.status !== 'canceled').length ? r.current : r.proposed).map((s) => ({ ...s }));
      const row = (s, i) => `<tr><td><input class="form-control form-control-sm" data-sp="${i}" value="${esc(s.position || s.role)}"></td><td><input class="form-control form-control-sm" data-sn="${i}" value="${esc(s.name || '')}" list="dl-people2"></td><td><input class="form-control form-control-sm" data-se="${i}" type="email" value="${esc(s.email || '')}"></td><td><select class="form-select form-select-sm" data-sm="${i}"><option value="email" ${s.method !== 'paper' ? 'selected' : ''}>e-mail + КЕП</option><option value="paper" ${s.method === 'paper' ? 'selected' : ''}>власноруч</option></select></td><td><button class="btn btn-sm btn-outline-danger" data-sx="${i}">×</button></td></tr>`;
      const m = modal('Надіслати на підпис', `<p class="small">Документ буде зареєстровано (індекс за розділом 9 Інструкції), сформовано PDF разом із додатками і надіслано кожному підписанту листом із персональним посиланням для завантаження КЕП або повернення із зауваженнями. Після останнього підпису документ автоматично потрапить в архів Paperless із тегами.</p>
        <datalist id="dl-people2">${Object.values(ctx.settings.people).filter((p) => p.name).map((p) => `<option value="${esc(p.name)}">`).join('')}</datalist>
        <table class="table table-sm"><thead><tr><th>Посада / роль</th><th>Ім’я ПРІЗВИЩЕ</th><th>E-mail</th><th>Спосіб</th><th></th></tr></thead><tbody id="sgl">${list.map(row).join('')}</tbody></table>
        <button class="btn btn-sm btn-outline-secondary" id="sga">+ підписант</button>`, [
        { label: 'Скасувати' },
        { label: '<i class="bi bi-send"></i> Надіслати', cls: 'btn-warning', onClick: async (mm) => {
          const sig = list.map((s, i) => ({ role: s.role || 'signer', position: mm.querySelector(`[data-sp="${i}"]`)?.value, name: mm.querySelector(`[data-sn="${i}"]`)?.value, email: mm.querySelector(`[data-se="${i}"]`)?.value, method: mm.querySelector(`[data-sm="${i}"]`)?.value })).filter((s) => s.position !== undefined && !s._x);
          await api(`docs/${d.id}/signers`, { method: 'PUT', body: { signers: sig } });
          const res = await api(`docs/${d.id}/sign`, { method: 'POST' });
          signResult(res);
          await this.render(d.id);
        } }], { wide: true });
      const byName = (n) => Object.values(ctx.settings.people || {}).find((p) => p.name && p.name.toLowerCase() === String(n).trim().toLowerCase());
      const bind = () => {
        m.querySelectorAll('[data-sx]').forEach((b) => b.onclick = () => { list[+b.dataset.sx]._x = true; b.closest('tr').remove(); });
        m.querySelectorAll('[data-sn]').forEach((i) => i.onchange = () => { // ім'я з посадових осіб → e-mail і посада
          const p = byName(i.value); if (!p) return; const k = i.dataset.sn;
          const e = m.querySelector(`[data-se="${k}"]`); if (e && !e.value && p.email) e.value = p.email;
          const ps = m.querySelector(`[data-sp="${k}"]`); if (ps && !ps.value && p.position) ps.value = p.position;
        });
      };
      bind();
      m.querySelector('#sga').onclick = () => { list.push({ role: 'signer', position: '', name: '', email: '', method: 'email' }); m.querySelector('#sgl').insertAdjacentHTML('beforeend', row(list[list.length - 1], list.length - 1)); bind(); };
    },
    // Гість: підписанти — він сам і член профкому, якого стосується документ (з бланка), або e-mail, вказаний вручну
    guestSignDialog(r) {
      const d = this.d;
      const cur = r.current.filter((s) => s.status !== 'canceled');
      const known = r.proposed.map((s) => ({ ...s, on: !cur.length || cur.some((c) => (c.email || '').toLowerCase() === s.email) }));
      const manual = cur.filter((c) => !r.proposed.some((p) => p.email === (c.email || '').toLowerCase())).map((c) => ({ ...c }));
      const max = r.max || 5;
      const mrow = (s, i) => `<tr data-mi="${i}"><td><input class="form-control form-control-sm" data-gp value="${esc(s.position || '')}" placeholder="Посада / роль (необов’язково)"></td><td><input class="form-control form-control-sm" data-gn value="${esc(s.name || '')}" placeholder="Ім’я ПРІЗВИЩЕ"></td><td><input class="form-control form-control-sm" data-ge type="email" value="${esc(s.email || '')}" placeholder="адреса@пошта"></td><td><button class="btn btn-sm btn-outline-danger" data-gx>×</button></td></tr>`;
      const m = modal('Надіслати на підпис', `<p class="small">Документ буде зареєстровано, сформовано PDF разом із додатками і надіслано листом із персональним посиланням для підпису (КЕП) або повернення із зауваженнями.</p>
        <div class="fw-semibold small mb-1">Запропоновано за документом</div>
        <div class="list-group mb-3">${known.map((s, i) => `<label class="list-group-item d-flex gap-2 align-items-start"><input class="form-check-input mt-1" type="checkbox" data-gk="${i}" ${s.on ? 'checked' : ''}>
          <span><b>${esc(s.position || s.role)}</b>${s.name ? `: ${esc(s.name)}` : ''}<br><span class="small muted">${esc(s.email)}${['applicant', 'representative', 'author', 'executor'].includes(s.role) ? ' · це ви' : ' · член профкому, якого стосується документ'}</span></span></label>`).join('') || '<div class="list-group-item small muted">Нікого не визначено — вкажіть e-mail нижче.</div>'}</div>
        <div class="fw-semibold small mb-1">Інші одержувачі (e-mail вручну)</div>
        <table class="table table-sm mb-1"><tbody id="gml">${manual.map(mrow).join('')}</tbody></table>
        <button class="btn btn-sm btn-outline-secondary" id="gma">+ e-mail</button><span class="small-note ms-2">Разом не більше ${max} підписантів.</span>`, [
        { label: 'Скасувати' },
        { label: '<i class="bi bi-send"></i> Надіслати', cls: 'btn-warning', onClick: async (mm) => {
          const sig = known.filter((s, i) => mm.querySelector(`[data-gk="${i}"]`)?.checked).map((s) => ({ email: s.email }))
            .concat([...mm.querySelectorAll('#gml tr')].map((tr) => ({ position: tr.querySelector('[data-gp]').value, name: tr.querySelector('[data-gn]').value, email: tr.querySelector('[data-ge]').value.trim() })).filter((s) => s.email));
          if (!sig.length) throw new Error('Оберіть або вкажіть хоча б одного підписанта');
          await api(`docs/${d.id}/signers`, { method: 'PUT', body: { signers: sig } });
          const res = await api(`docs/${d.id}/sign`, { method: 'POST' });
          signResult(res);
          await this.render(d.id);
        } }], { wide: true });
      const bind = () => m.querySelectorAll('[data-gx]').forEach((b) => b.onclick = () => b.closest('tr').remove());
      bind();
      m.querySelector('#gma').onclick = () => {
        if (m.querySelectorAll('#gml tr').length + known.length >= max) return toast(`Не більше ${max} підписантів`, 'info');
        m.querySelector('#gml').insertAdjacentHTML('beforeend', mrow({}, Date.now())); bind();
      };
    },
  };

  // ================================================================== ЗВІТ / КОШТОРИС (VNESOK)
  const Fin = {
    articles: null,
    async render(el, d, editable) {
      this.el = el; this.d = d; this.editable = editable;
      this.articles = this.articles || (await api('finance/articles')).articles;
      const v = d.values; const isZ = v.kind === 'zvit';
      const inp = (path, val, money = true, type = 'text') => editable ? `<input class="form-control form-control-sm ${money ? 'text-end' : ''}" data-path="${path}" type="${type}" value="${esc(val === null || val === undefined ? '' : (money ? String(val).replace('.', ',') : val))}">` : `<span class="${money ? 'money' : ''}">${money ? uah(val) : esc(val ?? '')}</span>`;
      const rows = (side) => this.articles.filter((a) => a.side === side).map((a) => `<tr><td>${esc(a.code)}</td><td>${esc(a.title)}</td><td>${inp(`rows|${a.key}|plan`, v.rows[a.key]?.plan)}</td><td>${inp(`rows|${a.key}|fact`, v.rows[a.key]?.fact)}</td></tr>`).join('');
      let pp = { configured: false, documents: [] };
      try { pp = await api(`finance/vnesok?kind=${v.kind}`); } catch (e) { /* немає VNESOK */ }
      el.innerHTML = `${card(`${isZ ? 'Звіт' : 'Кошторис'} ${isZ ? 'за' : 'на'} ${esc(v.label)} — шаблон VNESOK`, `
          
          ${pp.configured && editable ? `<div class="input-group input-group-sm mb-3"><span class="input-group-text">Підтягнути з VNESOK</span><select class="form-select" id="ppd">${pp.documents.map((x) => `<option value="${x.id}">${esc(x.period)} · v${x.version} · ${esc(x.status_label || x.status)}</option>`).join('') || '<option value="">немає документів</option>'}</select><button class="btn btn-outline-primary" id="ppi">Підтягнути</button></div>` : ''}
          <div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Код</th><th>Стаття</th><th>За кошторисом</th><th>${isZ ? 'Фактично' : 'Фактичне виконання'}</th></tr></thead><tbody>
            <tr><td></td><td>Залишок бюджетних коштів на ${inp('dates|opening', v.dates.opening, false)}</td><td>${inp('opening|plan', v.opening.plan)}</td><td>${inp('opening|fact', v.opening.fact)}</td></tr>
            <tr class="table-light"><td>I</td><td><b>ДОХОДИ ВСЬОГО</b></td><td class="money" id="t-ip">${uah(v.totals?.income_plan)}</td><td class="money" id="t-if">${uah(v.totals?.income_fact)}</td></tr>${rows('income')}
            <tr class="table-light"><td>II</td><td><b>ВИТРАТИ ВСЬОГО</b></td><td class="money" id="t-ep">${uah(v.totals?.expense_plan)}</td><td class="money" id="t-ef">${uah(v.totals?.expense_fact)}</td></tr>${rows('expense')}
            <tr class="table-light"><td></td><td><b>Залишок бюджетних коштів на</b> ${inp('dates|closing', v.dates.closing, false)}</td><td class="money" id="t-cp">${uah(v.closing.plan)}</td><td class="money" id="t-cf">${uah(v.closing.fact)}</td></tr>
          </tbody></table></div>`)}
        ${card('Реквізити та підписанти', `<div class="row g-2">
          ${isZ ? `<div class="col-md-6"><label class="form-label small mb-0">Заголовок періоду</label>${inp('dates|title', v.dates.title, false)}</div><div class="col-md-6"><label class="form-label small mb-0">Працюючих членів Профспілки</label>${inp('header|members_working', v.header.members_working, false)}</div>`
            : `<div class="col-md-3"><label class="form-label small mb-0">Півріччя</label>${inp('dates|title_half', v.dates.title_half, false)}</div><div class="col-md-3"><label class="form-label small mb-0">Рік</label>${inp('dates|title_year', v.dates.title_year, false)}</div><div class="col-md-6"><label class="form-label small mb-0">Дата Конференції (затвердження)</label>${inp('dates|conference', v.dates.conference || '', false, 'date')}</div>`}
          <div class="col-md-8"><label class="form-label small mb-0">Адреса</label>${inp('header|address', v.header.address, false)}</div><div class="col-md-4"><label class="form-label small mb-0">Телефон</label>${inp('header|phone', v.header.phone, false)}</div>
          ${isZ ? '' : `<div class="col-md-6"><label class="form-label small mb-0">Розрахунковий рахунок</label>${inp('header|iban', v.header.iban, false)}</div><div class="col-md-6"><label class="form-label small mb-0">Банк</label>${inp('header|bank', v.header.bank, false)}</div>`}
          <div class="col-md-6"><label class="form-label small mb-0">Голова</label>${inp('signers|director|name', v.signers.director.name, false)}</div><div class="col-md-6"><label class="form-label small mb-0">Головний бухгалтер</label>${inp('signers|finance_director|name', v.signers.finance_director.name, false)}</div>
        </div>`)}`;
      el.querySelector('#ppi')?.addEventListener('click', (e) => act(e.currentTarget, async () => { await DocView.save(); await api(`docs/${d.id}/finance/import`, { method: 'POST', body: { vnesok_id: +el.querySelector('#ppd').value } }); await DocView.render(d.id); }, 'Суми підтягнуто з VNESOK'));
    },
    refreshTotals(v) {
      const set = (id, val) => { const x = document.getElementById(id); if (x) x.textContent = uah(val); };
      set('t-ip', v.totals?.income_plan); set('t-if', v.totals?.income_fact); set('t-ep', v.totals?.expense_plan); set('t-ef', v.totals?.expense_fact);
      set('t-cp', v.closing?.plan); set('t-cf', v.closing?.fact);
    },
  };

  // ================================================================== ІНСТРУКЦІЯ
  const Instr = {
    q: '',
    async render(params = {}) {
      const r = await api('instruction');
      this.r = r;
      const a = r.active;
      root.innerHTML = `<div class="row">
        <div class="col-xl-7">
          ${card('Інструкція з діловодства ППОС ОНЕУ — чинний текст', `
            <div class="small-note mb-2">Редакція: <b>${esc(a.label)}</b>.</div>
            <div class="corp-toolbar mb-2"><input class="form-control form-control-sm" id="iq" placeholder="Пошук у тексті (слово або номер пункту, напр. 10.6)" value="${esc(this.q)}" style="max-width:420px"><span class="small-note" id="icount"></span></div>
            <div class="instr-toc mb-3">${r.sections.map((s) => `<a href="#" data-sec="${esc(s.num)}">${esc(s.num)}. ${esc(s.title)}</a>`).join('')}</div>
            <div class="instr-text" id="itext">${r.sections.map((s) => `<h3 id="sec-${esc(s.num)}">${esc(s.num)}. ${esc(s.title)}</h3>${(s.intro || []).map((p) => `<p class="cl">${esc(p)}</p>`).join('')}${s.items.map((it) => `<p class="cl l${it.level}" id="cl-${esc(it.num)}" data-num="${esc(it.num)}"><span class="num">${esc(it.num)}.</span>${esc(it.text)}${(it.extra || []).map((x) => `<span class="ex">${esc(x)}</span>`).join('')}</p>`).join('')}`).join('')}
              <h3>Перелік додатків</h3>${r.appendix.map((g) => `<div class="appx-group">${esc(g.group)}. ${esc(g.title)}</div>${g.items.map((it) => `<div class="cl l2 appx-item">${esc(it.no)}. ${it.blank ? `<a data-blank="${esc(it.blank)}">${esc(it.title)}</a>` : esc(it.title)}${it.note ? ` <span class="small-note">(${esc(it.note)})</span>` : ''}</div>`).join('')}`).join('')}
            </div>`)}
        </div>
        <div class="col-xl-5"><div class="instr-sticky">
          ${card('Повна версія (PDF)', `
            <iframe class="instr-pdf" src="${url('instruction/pdf')}#view=FitH" title="Інструкція з діловодства (PDF)"></iframe>
            <div class="d-flex flex-wrap gap-2 mt-2"><a class="btn btn-sm btn-outline-primary" href="${url('instruction/pdf')}" target="_blank"><i class="bi bi-box-arrow-up-right"></i> Відкрити окремо</a>
            ${a.paperless_id ? `<a class="btn btn-sm btn-outline-success" href="${BASE}documents/${a.paperless_id}/details"><i class="bi bi-archive"></i> В архіві</a>` : ''}</div>
            <div class="small-note mt-2">Файл: ${esc(a.file_name)} · ${a.pages || '?'} стор. · завантажено ${dt(a.uploaded_at)} (${esc(a.uploaded_by)})</div>
            ${isDirector() ? `<hr><div><b>Замінити на актуальну версію</b>
              <input type="file" class="form-control form-control-sm" id="inf" accept=".pdf,.docx,.doc,.odt"><input class="form-control form-control-sm mt-1" id="inl" placeholder="Підпис версії (напр. «протокол від 15.09.2027 № 9/2027») — необов’язково">
              <button class="btn btn-sm btn-primary mt-2" id="inu"><i class="bi bi-upload"></i> Завантажити й зробити чинною</button></div>` : ''}
            ${r.versions.length > 1 ? `<hr><div class="small"><b>Версії</b><ul class="ps-3 mb-0">${r.versions.map((v) => `<li>${v.active ? '<b>' : ''}${esc(v.label)}${v.active ? '</b> — чинна' : ''} <span class="muted">${dt(v.uploaded_at)}</span> <a href="${url(`instruction/pdf?version=${v.id}`)}" target="_blank">PDF</a>${!v.active && isDirector() ? ` · <a href="#" data-act="${v.id}">зробити чинною</a>` : ''}</li>`).join('')}</ul></div>` : ''}`)}
          ${card('<i class="bi bi-robot"></i> Запитати про Інструкцію', `<textarea class="form-control form-control-sm" id="ask" rows="2" placeholder="Напр.: Хто підписує рішення комісії? Як оформити додаток до протоколу?"></textarea><button class="btn btn-sm btn-outline-primary mt-2" id="askb">Запитати</button><div id="ans" class="small mt-2"></div>`)}
        </div></div></div>`;
      const filter = () => {
        const q = $('#iq').value.trim().toLowerCase(); this.q = q; let n = 0;
        $$('#itext .cl[data-num]').forEach((p) => { const hit = q && (p.dataset.num === q.replace(/\.$/, '') || p.textContent.toLowerCase().includes(q)); p.classList.toggle('hit', !!hit); if (hit) n += 1; });
        $('#icount').textContent = q ? `збігів: ${n}` : '';
        const first = $('#itext .cl.hit'); if (first && q.length > 1) first.scrollIntoView({ block: 'center' });
      };
      let tm; $('#iq').addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(filter, 300); });
      $$('[data-sec]').forEach((x) => x.addEventListener('click', (e) => { e.preventDefault(); document.getElementById(`sec-${x.dataset.sec}`)?.scrollIntoView({ behavior: 'smooth' }); }));
      $$('[data-blank]').forEach((x) => x.addEventListener('click', () => navigate(`corp/blanky?blank=${encodeURIComponent(x.dataset.blank)}`)));
      $('#inu')?.addEventListener('click', (e) => act(e.currentTarget, async () => { const f = $('#inf').files[0]; if (!f) throw new Error('Оберіть файл'); const fd = new FormData(); fd.append('file', f); fd.append('label', $('#inl').value); await api('instruction', { method: 'POST', form: fd }); await this.render(); }, 'Нову версію Інструкції завантажено і зроблено чинною'));
      $$('[data-act]').forEach((x) => x.addEventListener('click', (e) => { e.preventDefault(); act(null, () => api(`instruction/${x.dataset.act}/activate`, { method: 'POST' }), 'Версію зроблено чинною').then(() => this.render()); }));
      $('#askb').onclick = (e) => act(e.currentTarget, async () => {
        const res = await api('instruction/ask', { method: 'POST', body: { question: $('#ask').value } });
        $('#ans').innerHTML = `${res.answer ? md(res.answer) : ''}${res.note ? `<div class="muted">${esc(res.note)}</div>` : ''}${res.clauses?.length ? `<div class="mt-1">Пункти: ${res.clauses.map((c) => `<a href="#" data-goto="${esc(c.num)}">${esc(c.num)}</a>`).join(', ')}</div>` : ''}`;
        $$('#ans [data-goto]').forEach((g) => g.addEventListener('click', (ev) => { ev.preventDefault(); const p = document.getElementById(`cl-${g.dataset.goto}`); if (p) { p.classList.add('hit'); p.scrollIntoView({ behavior: 'smooth', block: 'center' }); } }));
      });
      if (params.p) { $('#iq').value = params.p; filter(); }
      else if (this.q) filter();
    },
  };

  // ================================================================== ОСНОВНІ ДОКУМЕНТИ
  const MainDocs = {
    open: new Set(),
    async render(params = {}) {
      const r = this.r = await api('maindocs');
      const dir = r.can_edit;
      if (params.kind) this.open.add(params.kind);
      const rec = r.reconciled;
      const fileLink = (e, label = 'файл') => `<a href="${url(`maindocs/${e.id}/file?inline=true`)}" target="_blank">${esc(label)}</a>`;
      const arch = (e) => (e.paperless_id && isStaff() ? ` · <a href="${BASE}documents/${e.paperless_id}/details">в архіві</a>` : '');
      const row = (k) => {
        const c = k.current; const others = k.editions.filter((e) => !c || e.id !== c.id);
        const opened = this.open.has(k.key);
        return `<div class="md-kind ${c ? '' : 'none'}" data-kind="${esc(k.key)}">
          <div class="md-head">
            <div class="md-title"><b>${esc(k.short)}</b><div class="small-note">${esc(k.type)}</div></div>
            <div class="md-cur">${c ? `${badge('current', 'Чинна редакція')} <span class="small">${esc(c.approved_by || '')}${c.approved_on ? ` · з ${dnum(c.effective_from || c.approved_on)}` : ''}</span>
                <div class="small-note">${esc(c.title || '')}${c.edition ? ` · редакція ${esc(c.edition)}` : ''} · ${fileLink(c)}${arch(c)}</div>`
              : '<span class="muted small">Чинної редакції в реєстрі немає</span>'}</div>
            <div class="md-tools">
              ${others.length ? `<button class="btn btn-sm btn-outline-secondary" data-tog="${esc(k.key)}">${opened ? 'Згорнути' : `Редакції (${others.length})`}</button>` : ''}
              ${dir ? `<button class="btn btn-sm btn-primary" data-new="${esc(k.key)}"><i class="bi bi-upload"></i> Нова редакція</button>
                <button class="btn btn-sm btn-outline-primary" data-pick="${esc(k.key)}"><i class="bi bi-archive"></i> З архіву</button>` : ''}
              ${dir && c ? `<button class="btn btn-sm btn-outline-danger" data-revoke="${c.id}" title="Визнати такою, що втратила чинність, без заміни">Втратила чинність</button>` : ''}
            </div>
          </div>
          ${opened && others.length ? `<table class="table table-sm corp-table md-eds"><thead><tr><th>Статус</th><th>Редакція / документ</th><th>Затверджено</th><th>Втратила чинність</th><th></th></tr></thead><tbody>
            ${others.map((e) => `<tr><td>${badge(e.status, e.status_label)}</td><td class="small">${esc(e.title || '')}${e.edition ? ` · ${esc(e.edition)}` : ''}<div>${fileLink(e)}${arch(e)}</div></td>
              <td class="small">${esc(e.approved_by || '—')}${e.approved_on ? `<div class="muted">${dnum(e.approved_on)}</div>` : ''}</td>
              <td class="small">${e.obsolete_on ? `${dnum(e.obsolete_on)}<div class="muted">${esc(e.obsolete_reason || '')}</div>` : '—'}</td>
              <td class="text-end text-nowrap">${dir ? `<button class="btn btn-sm btn-success" data-approve="${e.id}" title="Затвердити цю редакцію чинною">Зробити чинною</button>
                <button class="btn btn-sm btn-outline-secondary" data-edit="${e.id}" title="Реквізити">✎</button>
                <button class="btn btn-sm btn-outline-danger" data-del="${e.id}" title="Прибрати з реєстру (документ лишається в архіві)">×</button>` : ''}</td></tr>`).join('')}
          </tbody></table>` : ''}
        </div>`;
      };
      const groups = [['Статут', r.kinds.filter((k) => k.type === 'Статут')], ['Положення', r.kinds.filter((k) => k.type === 'Положення')],
        ['Інструкція з діловодства', r.kinds.filter((k) => k.type === 'Інструкція з діловодства')]];
      root.innerHTML = `
        <div class="alert alert-light border small mb-3"><b>Як це працює.</b> Статус показують теги архіву:
          ${badge('current', r.tags.current)} і ${badge('obsolete', r.tags.obsolete)}. Їх ставлять лише <b>основним документам</b>
          (типи: ${r.types.map(esc).join(', ')}); із заяв, протоколів, листів тощо рушій знімає ці теги автоматично.
          Для кожного документа чинна лише одна редакція: затвердження нової переводить попередню у «${esc(r.tags.obsolete)}».
          Затверджує й скасовує <b>Голова</b> — тут або тегом у самому архіві (рушій перевіряє за журналом змін, хто його поставив).
          Чинна редакція Інструкції одразу стає текстом сторінки «Інструкція». Вікі ППОС ОНЕУ показує саме чинні редакції.</div>
        ${groups.map(([g, ks]) => card(esc(g), ks.map(row).join('') || '<div class="muted small">—</div>', { cls: 'md-card' })).join('')}
        <div class="corp-toolbar">
          ${dir ? `<button class="btn btn-sm btn-outline-primary" id="md-rec"><i class="bi bi-arrow-repeat"></i> Звірити з архівом</button>
            <button class="btn btn-sm btn-outline-secondary" id="md-kind"><i class="bi bi-plus"></i> Новий вид документа</button>` : ''}
          
        </div>`;
      $$('[data-tog]').forEach((b) => b.addEventListener('click', () => { const k = b.dataset.tog; this.open.has(k) ? this.open.delete(k) : this.open.add(k); this.render(); }));
      $$('[data-new]').forEach((b) => b.addEventListener('click', () => this.uploadModal(b.dataset.new)));
      $$('[data-pick]').forEach((b) => b.addEventListener('click', () => this.pickModal(b.dataset.pick)));
      $$('[data-approve]').forEach((b) => b.addEventListener('click', () => this.approveModal(+b.dataset.approve)));
      $$('[data-edit]').forEach((b) => b.addEventListener('click', () => this.editModal(+b.dataset.edit)));
      $$('[data-revoke]').forEach((b) => b.addEventListener('click', () => this.revokeModal(+b.dataset.revoke)));
      $$('[data-del]').forEach((b) => b.addEventListener('click', (e) => {
        if (!confirm('Прибрати редакцію з реєстру? Документ лишиться в архіві Paperless-ngx без тегів статусу.')) return;
        act(e.currentTarget, () => api(`maindocs/${b.dataset.del}`, { method: 'DELETE' }), 'Прибрано з реєстру').then(() => this.render());
      }));
      $('#md-rec')?.addEventListener('click', (e) => act(e.currentTarget, async () => { const x = await api('maindocs/reconcile', { method: 'POST' }); await this.render(); return x; },
        'Звірку виконано'));
      $('#md-kind')?.addEventListener('click', () => this.kindModal());
    },
    kind(key) { return this.r.kinds.find((k) => k.key === key) || { short: key }; },
    edition(id) { return this.r.kinds.flatMap((k) => k.editions).find((e) => e.id === id); },
    approvalFields(e = {}, withEffective = true) {
      return `<div class="row g-2">
        <div class="col-sm-4"><label class="form-label small">Дата затвердження</label><input type="date" class="form-control form-control-sm" data-f="approved_on" value="${esc(e.approved_on || '')}"></div>
        <div class="col-sm-8"><label class="form-label small">Ким і яким рішенням затверджено</label><input class="form-control form-control-sm" data-f="approved_by" value="${esc(e.approved_by || '')}" placeholder="постанова профспілкового комітету від 20.10.2025 № 22"></div>
        ${withEffective ? `<div class="col-sm-4"><label class="form-label small">Набирає чинності</label><input type="date" class="form-control form-control-sm" data-f="effective_from" value=""></div>` : ''}
      </div>`;
    },
    vals(back) { const o = {}; back.querySelectorAll('[data-f]').forEach((i) => { o[i.dataset.f] = i.type === 'checkbox' ? i.checked : i.value.trim(); }); return o; },
    uploadModal(key) {
      const k = this.kind(key);
      modal(`Нова редакція: ${k.short}`, `<div class="mb-2"><label class="form-label small">Файл (PDF або DOCX — для вікі краще DOCX, з нього оновлюється текст)</label><input type="file" class="form-control form-control-sm" data-file accept=".pdf,.docx,.doc,.odt"></div>
        <div class="mb-2"><label class="form-label small">Позначка редакції (необов’язково)</label><input class="form-control form-control-sm" data-f="edition" placeholder="напр. 2027 або «зі змінами від 15.01.2027»"></div>
        ${this.approvalFields()}
        <div class="form-check mt-2"><input class="form-check-input" type="checkbox" data-f="make_current" id="md-mc" checked><label class="form-check-label small" for="md-mc">Одразу затвердити чинною (попередня редакція втратить чинність)</label></div>`,
      [{ label: 'Завантажити', cls: 'btn-primary', onClick: async (back, btn) => {
        const f = back.querySelector('[data-file]').files[0]; if (!f) throw new Error('Оберіть файл');
        const v = this.vals(back); const fd = new FormData();
        fd.append('file', f); fd.append('kind', key);
        for (const [a, b] of Object.entries(v)) fd.append(a, a === 'make_current' ? (b ? '1' : '0') : b);
        await act(btn, () => api('maindocs/upload', { method: 'POST', form: fd }), v.make_current ? 'Редакцію завантажено й затверджено чинною' : 'Редакцію завантажено (проєкт)');
        await this.render();
      } }]);
    },
    async pickModal(key) {
      const k = this.kind(key);
      const back = modal(`Додати з архіву: ${k.short}`, `<div class="corp-toolbar"><input class="form-control form-control-sm" data-q placeholder="Пошук за назвою" style="max-width:320px"></div><div data-list class="small"><span class="spinner-border spinner-border-sm"></span></div>
        <hr>${this.approvalFields({}, false)}<div class="form-check mt-2"><input class="form-check-input" type="checkbox" data-f="make_current" id="md-mc2"><label class="form-check-label small" for="md-mc2">Одразу затвердити чинною</label></div>`, []);
      let picked = null;
      const load = async () => {
        const list = back.querySelector('[data-list]');
        try {
          const res = await api(`maindocs/candidates?kind=${encodeURIComponent(key)}&q=${encodeURIComponent(back.querySelector('[data-q]').value)}`);
          list.innerHTML = res.documents.length ? `<table class="table table-sm corp-table"><tbody>${res.documents.map((d) => `<tr><td><input type="radio" name="mdp" class="form-check-input" value="${d.id}"></td><td>${esc(d.title)}<div class="muted">${esc(d.type || 'без типу')} · ${esc(d.created)} · ${esc(d.file || '')}${d.kind && d.kind !== key ? ` · схоже на «${esc(this.kind(d.kind).short)}»` : ''}</div></td><td><a href="${BASE}documents/${d.id}/details" target="_blank">відкрити</a></td></tr>`).join('')}</tbody></table>`
            : '<div class="muted">Немає документів цього типу.</div>';
          list.querySelectorAll('input[name=mdp]').forEach((i) => i.addEventListener('change', () => { picked = +i.value; }));
        } catch (e) { list.innerHTML = `<div class="text-danger">${esc(e.message)}</div>`; }
      };
      let tm; back.querySelector('[data-q]').addEventListener('input', () => { clearTimeout(tm); tm = setTimeout(load, 300); });
      const ft = back.querySelector('.ft'); ft.innerHTML = '';
      const ok = document.createElement('button'); ok.className = 'btn btn-sm btn-primary'; ok.textContent = 'Додати до реєстру';
      ok.onclick = () => act(ok, async () => {
        if (!picked) throw new Error('Оберіть документ');
        await api('maindocs/register', { method: 'POST', body: { paperless_id: picked, kind: key, ...this.vals(back) } });
        back.remove(); await this.render();
      }, 'Документ додано до реєстру');
      ft.appendChild(ok);
      load();
    },
    approveModal(id) {
      const e = this.edition(id); const k = this.kind(e.kind);
      modal(`Зробити чинною: ${k.short}`, `<div class="small mb-2">${esc(e.title || '')}${k.current ? `<div class="muted">Чинна зараз редакція (${esc(k.current.approved_by || '')}) автоматично отримає статус «Втратила чинність».</div>` : ''}</div>${this.approvalFields(e)}`,
        [{ label: 'Затвердити чинною', cls: 'btn-success', onClick: async (back, btn) => {
          await act(btn, () => api(`maindocs/${id}/approve`, { method: 'POST', body: this.vals(back) }), 'Редакцію затверджено чинною');
          await this.render();
        } }]);
    },
    editModal(id) {
      const e = this.edition(id);
      modal('Реквізити редакції', `<div class="mb-2"><label class="form-label small">Позначка редакції</label><input class="form-control form-control-sm" data-f="edition" value="${esc(e.edition || '')}"></div>${this.approvalFields(e, false)}`,
        [{ label: 'Зберегти', cls: 'btn-primary', onClick: async (back, btn) => {
          await act(btn, () => api(`maindocs/${id}`, { method: 'PATCH', body: this.vals(back) }), 'Збережено'); await this.render();
        } }]);
    },
    revokeModal(id) {
      const e = this.edition(id); const k = this.kind(e.kind);
      modal(`Втратила чинність: ${k.short}`, `<div class="small mb-2">Редакцію буде визнано такою, що втратила чинність, <b>без заміни</b> (напр. комісію ліквідовано). Для заміни новою редакцією скористайтеся «Нова редакція».</div>
        <div class="row g-2"><div class="col-sm-4"><label class="form-label small">З дати</label><input type="date" class="form-control form-control-sm" data-f="obsolete_on"></div>
        <div class="col-sm-8"><label class="form-label small">Підстава</label><input class="form-control form-control-sm" data-f="reason" placeholder="постанова профкому від … № …"></div></div>`,
      [{ label: 'Підтвердити', cls: 'btn-danger', onClick: async (back, btn) => {
        await act(btn, () => api(`maindocs/${id}/revoke`, { method: 'POST', body: this.vals(back) }), 'Чинність скасовано'); await this.render();
      } }]);
    },
    kindModal() {
      modal('Новий вид основного документа', `<div class="row g-2"><div class="col-sm-8"><label class="form-label small">Коротка назва</label><input class="form-control form-control-sm" data-f="short" placeholder="Положення про юридичну комісію"></div>
        <div class="col-sm-4"><label class="form-label small">Тип</label><select class="form-select form-select-sm" data-f="type">${this.r.types.map((t) => `<option ${t === 'Положення' ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>
        <div class="col-12"><label class="form-label small">Повна назва</label><input class="form-control form-control-sm" data-f="title"></div>
        <div class="col-12"><label class="form-label small">Сторінка у вікі (необов’язково)</label><input class="form-control form-control-sm" data-f="note" placeholder="назва нотатки у вікі ППОС ОНЕУ"></div></div>`,
      [{ label: 'Додати', cls: 'btn-primary', onClick: async (back, btn) => { await act(btn, () => api('maindocs/kinds', { method: 'POST', body: this.vals(back) }), 'Вид додано'); await this.render(); } }]);
    },
  };

  // ================================================================== НАЛАШТУВАННЯ ППОС
  const Settings = {
    tab: 'people',
    mbRow(m, i, ro, dir) {
      return `<tr data-owner="${esc(m.owner || '')}"><td><input class="form-control form-control-sm" data-mf="email" value="${esc(m.email)}" placeholder="адреса@pposoneu.org" ${ro}></td><td><input class="form-control form-control-sm" data-mf="label" value="${esc(m.label || '')}" placeholder="кому / посада" ${ro}></td><td><input class="form-control form-control-sm" data-mf="purpose" value="${esc(m.purpose || '')}" placeholder="для чого" ${ro}></td><td><input class="form-control form-control-sm" data-mf="tags" value="${esc((m.tags || []).join(', '))}" placeholder="Тег, Тег" ${ro}></td>${dir ? '<td class="text-end"><button class="btn btn-sm btn-outline-danger" data-mbdel="1" title="Прибрати скриньку зі списку">×</button></td>' : ''}</tr>`;
    },
    mailRow(email, label, free, ro) {
      return `<tr ${free ? '' : `data-email="${esc(email)}"`}><td><input type="checkbox" class="form-check-input" data-mf="on" ${free ? 'checked' : ''} ${ro}></td>
        <td>${free ? `<input class="form-control form-control-sm" data-mf="email" placeholder="адреса скриньки" ${ro}>` : `${esc(email)}<div class="small muted">${esc(label || '')}</div>`}</td>
        <td><input class="form-control form-control-sm" data-mf="login" value="${esc(email)}" placeholder="логін (зазвичай — адреса)" ${ro}></td><td><input type="password" class="form-control form-control-sm" data-mf="pw" autocomplete="new-password" ${ro}></td>
        <td class="text-end">${free ? `<button class="btn btn-sm btn-outline-danger" data-mdel="1" title="Прибрати рядок">×</button>` : '<span class="mst"></span>'}</td></tr>`;
    },
    // ------------------------------------------------ посадові особи: «Керівництво й профком», профбюро, комісії, робочі групи
    ptab: 'lead',
    strike: null,
    async officials(t, s) {
      const units = unitEntries(s.units).filter(([k, u]) => k !== '02' && unitKindOf(k, u));
      if (this.ptab !== 'lead' && !(units.some(([k]) => k === this.ptab))) this.ptab = 'lead';
      const pill = (k, label, title = '') => `<li class="nav-item"><a class="nav-link ${this.ptab === k ? 'active' : ''}" data-ptab="${esc(k)}" ${title ? `title="${esc(title)}"` : ''}>${label}</a></li>`;
      const group = (title, list) => (list.length ? `<li class="nav-item corp-pill-group">${title}</li>${list.map(([k, u]) => pill(k, esc(u.short || k), cap(u.nom))).join('')}` : '');
      const pb = units.filter(([k, u]) => unitKindOf(k, u) === 'profburo');
      const cm = units.filter(([k, u]) => unitKindOf(k, u) !== 'profburo');
      t.innerHTML = `<div id="strike-card"></div>
        <ul class="nav nav-pills corp-subtabs">${pill('lead', 'Керівництво й профком')}${group('Профбюро', pb)}${group('Комісії й робочі групи', cm)}
          <li class="nav-item ms-auto"><button class="btn btn-sm btn-success" id="newcom"><i class="bi bi-plus-lg"></i> Нова комісія</button></li></ul>
        <div id="ptab"></div>`;
      $$('[data-ptab]').forEach((a) => a.addEventListener('click', () => { this.ptab = a.dataset.ptab; this.render(); }));
      $('#newcom').addEventListener('click', () => this.newCommission(s));
      if (this.ptab === 'lead') this.officialsLead($('#ptab'), s); else await this.officialsUnit($('#ptab'), s, this.ptab);
      this.strikeCard();
    },
    officialsLead(box, s) {
      const rows = (s.people_list || []).filter((r) => !r.unit);
      box.innerHTML = card('Керівництво (для автозаповнення підписів, надсилання на підпис і акаунтів Strike)', `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th style="width:30%">Посада</th><th>Ім’я ПРІЗВИЩЕ</th><th>E-mail для підпису</th><th class="strike-col">Strike</th><th style="width:2.5rem"></th></tr></thead><tbody>
          ${rows.map((r) => `<tr data-role="${esc(r.role)}">
            <td class="small">${r.custom ? `<input class="form-control form-control-sm" data-pp="${esc(r.role)}" value="${esc(r.title)}">` : esc(r.title)}</td>
            <td><input class="form-control form-control-sm" data-pn="${esc(r.role)}" value="${esc(r.name || '')}" ${r.role === 'director' ? 'placeholder="з ЄДР"' : ''}></td>
            <td><input class="form-control form-control-sm" data-pe="${esc(r.role)}" value="${esc(r.email || '')}"></td>
            <td class="strike-col">${r.role === 'rector' ? '<span class="muted small" title="Ректор не є посадовою особою Профспілки">—</span>' : `<span data-sacc="${esc(r.email || '')}" data-srole="${esc(r.role)}"></span>`}</td>
            <td class="text-end">${r.removable ? `<button class="btn btn-sm btn-outline-danger" data-pdel="${esc(r.role)}" title="Видалити посаду">×</button>` : '<span class="muted small" title="Обов’язкова посада">🔒</span>'}</td></tr>`).join('')}
          </tbody><tfoot><tr class="corp-newrow"><td><input class="form-control form-control-sm" id="np-pos" placeholder="Нова посада, напр. «Заступник Голови»"></td><td><input class="form-control form-control-sm" id="np-name" placeholder="Ім’я ПРІЗВИЩЕ"></td><td><input class="form-control form-control-sm" id="np-email" placeholder="e-mail"></td><td class="strike-col"></td><td class="text-end"><button class="btn btn-sm btn-success" id="np-add" title="Додати посаду">+</button></td></tr></tfoot></table></div>
          
          <div class="d-flex gap-2 mt-2"><button class="btn btn-sm btn-primary" id="psave">Зберегти</button>${(s.people_removed || []).length ? `<button class="btn btn-sm btn-outline-secondary" id="prestore">Повернути видалені стандартні посади (${s.people_removed.length})</button>` : ''}</div>`)
        + card('Профспілковий комітет: склад у Strike', `<div id="pk-members"></div>`);
      const collect = () => {
        const patch = {};
        rows.forEach((r) => {
          const n = $(`[data-pn="${CSS.escape(r.role)}"]`)?.value ?? ''; const e2 = $(`[data-pe="${CSS.escape(r.role)}"]`)?.value ?? ''; const pp = $(`[data-pp="${CSS.escape(r.role)}"]`)?.value;
          if ((r.name || '') !== n || (r.email || '') !== e2 || (pp !== undefined && pp !== r.title)) patch[r.role] = { name: n, email: e2, ...(pp !== undefined ? { position: pp } : {}) };
        });
        return patch;
      };
      const saveAll = async () => {
        const patch = collect();
        if (!Object.keys(patch).length) return 0;
        const lines = strikeChanges(Object.entries(patch).map(([role, v]) => { const r = rows.find((x) => x.role === role) || {}; return { title: v.position || r.title, oldName: r.name, newName: v.name, oldEmail: r.email, newEmail: v.email }; }));
        if (!confirmStrike(lines)) throw new Error('Збереження скасовано');
        await api('settings/people', { method: 'PUT', body: patch });
        return Object.keys(patch).length;
      };
      this.saveVisible = async () => { await saveAll(); await this.saveMembers?.(); };
      $('#psave').addEventListener('click', (e) => act(e.currentTarget, async () => { await saveAll(); this.syncSoon = true; await this.render(); }, 'Збережено'));
      $('#np-add').addEventListener('click', (e) => act(e.currentTarget, async () => {
        await saveAll();
        await api('settings/people', { method: 'POST', body: { position: $('#np-pos').value, name: $('#np-name').value, email: $('#np-email').value } });
        await this.render();
      }, 'Посаду додано'));
      $$('[data-pdel]').forEach((b) => b.addEventListener('click', () => {
        const r = rows.find((x) => x.role === b.dataset.pdel);
        if (!confirm(`Видалити посаду «${r.title}»?${r.builtin ? '\nЇї можна буде повернути кнопкою «Повернути видалені стандартні посади».' : ''}`)) return;
        quiet(act(b, async () => { await saveAll(); await api(`settings/people/${encodeURIComponent(r.role)}`, { method: 'DELETE' }); await this.render(); }, 'Посаду видалено'));
      }));
      $('#prestore')?.addEventListener('click', (e) => act(e.currentTarget, async () => { await saveAll(); await api('settings/people/restore', { method: 'POST' }); await this.render(); }, 'Стандартні посади повернуто'));
      this.membersEditor($('#pk-members'), '02', 'Член профкому');
    },
    async officialsUnit(box, s, code) {
      const u = s.units[code] || {}; const kind = unitKindOf(code, u);
      const ps = s.people || {};
      const chairRole = code === '04' ? 'legal_director' : `unit_dir:${code}`;
      const secRole = `unit_secretary:${code}`;
      const removed = new Set(s.people_removed || []);
      const pr = (role, title, placeholderEmail = '') => {
        const p = ps[role] || {};
        return `<tr><td class="small">${esc(title)}${removed.has(role) ? ' <span class="badge text-bg-light" title="Посаду видалено на вкладці «Керівництво»">видалено</span>' : ''}</td>
          <td><input class="form-control form-control-sm" data-un="${esc(role)}" value="${esc(p.name || '')}" placeholder="Ім’я ПРІЗВИЩЕ"></td>
          <td><input class="form-control form-control-sm" data-ue="${esc(role)}" value="${esc(p.email || '')}" placeholder="${esc(placeholderEmail || 'e-mail')}"></td>
          <td class="strike-col"><span data-sacc="${esc(p.email || (p.name ? placeholderEmail : ''))}" data-srole="${esc(role)}"></span></td></tr>`;
      };
      const prot = new Set(s.protected_units || []);
      const temp = ['temp_commission', 'working_group'].includes(kind);
      box.innerHTML = card(`${esc(cap(u.nom || code))} <small class="muted">· ${esc(KIND_LABEL[kind] || '')} · індекс ${esc(code)}</small>`, `
          <div class="row g-2 mb-2 small">
            <div class="col-md-4"><label class="form-label mb-0">Скорочена назва</label><input class="form-control form-control-sm" data-uu="short" value="${esc(u.short || '')}"></div>
            <div class="col-md-4"><label class="form-label mb-0">Службова скринька</label><input class="form-control form-control-sm" data-uu="email" value="${esc(u.email || '')}" placeholder="необов’язково"></div>
            ${temp ? `<div class="col-md-4"><label class="form-label mb-0">Повноваження до</label><input type="date" class="form-control form-control-sm" data-uu="valid_until" value="${esc(u.valid_until || '')}"></div>` : ''}
          </div>
          <div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th style="width:30%">Посада</th><th>Ім’я ПРІЗВИЩЕ</th><th>E-mail</th><th class="strike-col">Strike</th></tr></thead><tbody>
            ${pr(chairRole, code === '04' ? 'Голова юридичної комісії' : `Голова ${u.gen || ''}`, u.email || '')}
            ${pr(secRole, `Секретар ${u.gen || ''}`)}
          </tbody></table></div>
          <div class="d-flex gap-2 align-items-center"><button class="btn btn-sm btn-primary" id="usave1">Зберегти</button>
            <span class="corp-spacer"></span><span id="urooms" class="small"></span>
            ${prot.has(code) ? '' : `<button class="btn btn-sm btn-outline-danger" id="udel1"><i class="bi bi-trash"></i> Видалити ${esc(KIND_WORD[kind] || 'підрозділ')}</button>`}</div>`)
        + card(`Члени ${esc(u.gen || '')}`, '<div id="u-members"></div>')
        + (['commission', 'temp_commission'].includes(kind) ? card('Картка в Телеграм-боті (profBOT)', '<div id="u-bot" class="small muted">Завантаження…</div>') : '');
      const save = async () => {
        const patch = {};
        [chairRole, secRole].forEach((role) => {
          const n = $(`[data-un="${CSS.escape(role)}"]`).value; const e2 = $(`[data-ue="${CSS.escape(role)}"]`).value; const p = ps[role] || {};
          if ((p.name || '') !== n || (p.email || '') !== e2) patch[role] = { name: n, email: e2 };
        });
        if (Object.keys(patch).length) {
          const lines = strikeChanges(Object.entries(patch).map(([role, v]) => ({ title: role === secRole ? `Секретар ${u.gen || ''}` : (code === '04' ? 'Голова юридичної комісії' : `Голова ${u.gen || ''}`), oldName: (ps[role] || {}).name, newName: v.name, oldEmail: (ps[role] || {}).email, newEmail: v.email })));
          if (!confirmStrike(lines)) throw new Error('Збереження скасовано');
          await api('settings/people', { method: 'PUT', body: patch });
        }
        const up = {}; $$('[data-uu]').forEach((i) => { if ((u[i.dataset.uu] || '') !== i.value) up[i.dataset.uu] = i.value; });
        if (Object.keys(up).length) await api('settings/units', { method: 'PUT', body: { [code]: up } });
        await this.saveMembers?.();
      };
      this.saveVisible = save;
      $('#usave1').addEventListener('click', (e) => act(e.currentTarget, async () => { await save(); this.syncSoon = true; await this.render(); }, 'Збережено'));
      $('#udel1')?.addEventListener('click', (e) => {
        if (!confirm(`Видалити «${cap(u.nom)}» (${code})?\nПосади голови й секретаря зникнуть із довідника, а групу в Strike буде видалено (історію чату збережено в архіві Strike).`)) return;
        quiet(act(e.currentTarget, async () => {
          const r = await api(`settings/units/${encodeURIComponent(code)}`, { method: 'DELETE' });
          if (r.strike_error) toast(`Strike: ${r.strike_error}`, 'err');
          this.ptab = 'lead'; ctx.catalog = null; await this.render();
        }, 'Видалено'));
      });
      this.membersEditor($('#u-members'), code, `Член ${u.gen || ''}`);
      if (['commission', 'temp_commission'].includes(kind)) this.botUnitCard($('#u-bot'), code, u);
    },
    // ------------------------------------------------ profBOT: картки комісій і клуби, стан каналу
    botImg(img, delAttr) {
      return img ? `<div class="d-flex align-items-start gap-2"><img src="${url(`profbot/media/${img.id}`)}" alt="" style="max-width:220px;max-height:150px;border-radius:6px;border:1px solid var(--bs-border-color)">
        <button class="btn btn-sm btn-outline-danger" ${delAttr} title="Прибрати картинку">×</button></div>` : '<span class="muted small">картинки немає</span>';
    },
    async botUnitCard(box, code, u) {
      let info;
      try { info = await api('profbot'); } catch (e) { box.innerHTML = `<span class="neg">${esc(e.message)}</span>`; return; }
      const c = info.units[code] || {};
      box.classList.remove('muted');
      box.innerHTML = `
        <textarea class="form-control form-control-sm mb-2" id="ub-text" rows="6" maxlength="3500" placeholder="Чим займається ${esc(u.gen || 'комісія')}, як долучитися…">${esc(c.text || '')}</textarea>
        <div class="d-flex flex-wrap gap-3 align-items-start">
          <div id="ub-img">${this.botImg(c.image, 'data-ubdel="1"')}</div>
          <label class="btn btn-sm btn-outline-primary mb-0"><i class="bi bi-image"></i> ${c.image ? 'Замінити картинку' : 'Додати картинку'}<input type="file" hidden accept="image/png,image/jpeg" id="ub-file"></label>
          <span class="corp-spacer"></span><button class="btn btn-sm btn-primary" id="ub-save">Зберегти картку</button></div>
        ${c.updated_at ? `<div class="small-note mt-1">Оновлено ${dt(c.updated_at)} · ${esc(c.updated_by || '')}</div>` : ''}`;
      const re = () => this.botUnitCard(box, code, u);
      $('#ub-save').addEventListener('click', (e) => act(e.currentTarget, () => api(`profbot/units/${encodeURIComponent(code)}`, { method: 'PUT', body: { text: $('#ub-text').value } }), 'Картку для бота збережено').then(re));
      $('#ub-file').addEventListener('change', (e) => { const fd = new FormData(); fd.append('file', e.target.files[0]); act(null, () => api(`profbot/units/${encodeURIComponent(code)}/image`, { method: 'POST', form: fd }), 'Картинку завантажено').then(re); });
      box.querySelector('[data-ubdel]')?.addEventListener('click', (e) => act(e.currentTarget, () => api(`profbot/units/${encodeURIComponent(code)}/image`, { method: 'DELETE' }), 'Картинку прибрано').then(re));
    },
    async botTab(t) {
      const info = await api('profbot');
      const L = info.link || {}; const D = (L.documents || {}).counts || {};
      const comms = unitEntries(ctx.settings.units).filter(([k, x]) => ['commission', 'temp_commission'].includes(unitKindOf(k, x)));
      t.innerHTML = `<div class="row"><div class="col-lg-5">${card('Канал SPILKA ↔ profBOT', `<ul class="check-list small">
          <li class="${L.configured ? 'ok' : 'warn'}">Канал: ${L.configured ? 'підключено' : 'не підключено'}</li>
          <li class="${L.last ? 'ok' : 'info'}">Останній обмін: ${L.last ? dt(L.last.at) : '—'}</li>
          <li class="${D.error ? 'warn' : 'ok'}">Заяви з бота → архів: оброблено ${D.done || 0}${D.queued || D.waiting ? `, у черзі ${(D.queued || 0) + (D.waiting || 0)}` : ''}${D.error ? `, з помилкою ${D.error}` : ''}</li></ul>
          ${D.error ? '<button class="btn btn-sm btn-outline-primary" id="bd-retry">Повторити заяви з помилкою</button>' : ''}
          `)}
        ${card('Комісії в боті', `
          <ul class="small mb-0">${comms.map(([k, x]) => `<li>${esc(x.short || k)} — ${info.units[k]?.text ? '<b class="pos">у боті</b>' : '<span class="muted">не показується</span>'}${info.units[k]?.image ? ' · з картинкою' : ''}</li>`).join('')}</ul>`)}</div>
        <div class="col-lg-7">${card('Клуби (розділ «Клуби» у боті)', `
          <div id="bclubs"></div>
          <div class="border rounded p-2 mt-2"><div class="row g-2 small"><div class="col-md-8"><input class="form-control form-control-sm" id="bc-name" maxlength="60" placeholder="Назва клубу, напр. «🎲 Клуб настільних ігор»"></div>
            <div class="col-md-2"><input type="number" class="form-control form-control-sm" id="bc-order" placeholder="№"></div>
            <div class="col-md-2 text-end"><button class="btn btn-sm btn-success" id="bc-add">+ Клуб</button></div>
            <div class="col-12"><textarea class="form-control form-control-sm" id="bc-text" rows="3" maxlength="3500" placeholder="Текст для бота"></textarea></div></div></div>`)}</div></div>
        <div id="bchats"></div>
        ${card('Посилання в боті («🔗 Корисні посилання» і кнопки інструкції «Як підписати КЕП»)', `
          <div class="small-note mb-2">Кнопки згруповано за розділами. Розділ «Підпис документів (КЕП)» бот показує під інструкцією з підпису заяви.${info.links_default ? ' Зараз — типові посилання.' : ''}</div>
          <div class="table-responsive"><table class="table table-sm corp-table align-middle mb-2"><thead><tr><th style="width:22%">Розділ</th><th style="width:28%">Назва кнопки</th><th>Посилання (https://)</th><th style="width:70px">№</th><th style="width:60px" title="Показувати">👁</th><th></th></tr></thead>
          <tbody id="bl-rows"></tbody></table></div>
          <div class="d-flex gap-2"><button class="btn btn-sm btn-outline-primary" id="bl-add">+ Посилання</button><span class="corp-spacer"></span>
            ${info.links_default ? '' : '<button class="btn btn-sm btn-outline-secondary" id="bl-reset">Повернути типові</button>'}<button class="btn btn-sm btn-primary" id="bl-save">Зберегти посилання</button></div>`)}`;
      BotChats.render($('#bchats'));
      const lrow = (l) => `<tr data-link><td><input class="form-control form-control-sm" data-lf="group" maxlength="40" value="${esc(l.group || '')}" list="bl-groups"></td>
          <td><input class="form-control form-control-sm" data-lf="title" maxlength="60" value="${esc(l.title || '')}"></td>
          <td><input class="form-control form-control-sm" data-lf="url" maxlength="500" value="${esc(l.url || '')}" placeholder="https://"></td>
          <td><input type="number" class="form-control form-control-sm" data-lf="order" value="${esc(l.order || 0)}"></td>
          <td class="text-center"><input type="checkbox" class="form-check-input" data-lf="active" ${l.active !== false ? 'checked' : ''}></td>
          <td class="text-end">${l.url ? `<a class="btn btn-sm btn-outline-secondary" href="${esc(l.url)}" target="_blank" rel="noopener" title="Відкрити"><i class="bi bi-box-arrow-up-right"></i></a>` : ''}<button class="btn btn-sm btn-outline-danger" data-ldel title="Вилучити">✕</button></td></tr>`;
      const rows = $('#bl-rows');
      rows.innerHTML = (info.links || []).map(lrow).join('') + `<datalist id="bl-groups">${[...new Set((info.links || []).map((l) => l.group))].map((g) => `<option>${esc(g)}</option>`).join('')}</datalist>`;
      rows.addEventListener('click', (e) => { const d = e.target.closest('[data-ldel]'); if (d) d.closest('tr').remove(); });
      $('#bl-add').addEventListener('click', () => { rows.insertAdjacentHTML('beforeend', lrow({ group: '', title: '', url: '', order: 100, active: true })); });
      $('#bl-save').addEventListener('click', (e) => act(e.currentTarget, () => api('profbot/links', { method: 'PUT', body: { items: [...rows.querySelectorAll('[data-link]')].map((tr) => ({ group: tr.querySelector('[data-lf=group]').value, title: tr.querySelector('[data-lf=title]').value, url: tr.querySelector('[data-lf=url]').value, order: +tr.querySelector('[data-lf=order]').value || 0, active: tr.querySelector('[data-lf=active]').checked })) } }), 'Посилання збережено — у боті протягом хвилини').then(() => this.botTab(t)));
      $('#bl-reset')?.addEventListener('click', (e) => { if (!confirm('Повернути типові посилання? Ваші зміни буде втрачено.')) return; quiet(act(e.currentTarget, () => api('profbot/links', { method: 'DELETE' }), 'Повернуто типові посилання').then(() => this.botTab(t))); });
      const box = $('#bclubs');
      box.innerHTML = info.clubs.length ? info.clubs.map((c) => `<div class="border rounded p-2 mb-2" data-club="${esc(c.key)}">
          <div class="row g-2 small align-items-center"><div class="col-md-7"><input class="form-control form-control-sm" data-cf="name" maxlength="60" value="${esc(c.name)}"></div>
            <div class="col-md-2"><input type="number" class="form-control form-control-sm" data-cf="order" value="${esc(c.order || 0)}" title="Порядок"></div>
            <div class="col-md-3"><label class="form-check-label"><input type="checkbox" class="form-check-input" data-cf="active" ${c.active !== false ? 'checked' : ''}> показувати</label></div>
            <div class="col-12"><textarea class="form-control form-control-sm" data-cf="text" rows="3" maxlength="3500">${esc(c.text || '')}</textarea></div>
            <div class="col-12 d-flex flex-wrap gap-2 align-items-start">${this.botImg(c.image, `data-cimgdel="${esc(c.key)}"`)}
              <label class="btn btn-sm btn-outline-primary mb-0"><i class="bi bi-image"></i> ${c.image ? 'Замінити' : 'Додати'} картинку<input type="file" hidden accept="image/png,image/jpeg" data-cimg="${esc(c.key)}"></label>
              <span class="corp-spacer"></span><button class="btn btn-sm btn-outline-danger" data-cdel="${esc(c.key)}">Видалити</button><button class="btn btn-sm btn-primary" data-csave="${esc(c.key)}">Зберегти</button></div></div></div>`).join('')
        : '<div class="muted small">Клубів ще немає.</div>';
      const re = () => this.botTab(t);
      const val = (el, f) => { const i = el.querySelector(`[data-cf="${f}"]`); return f === 'active' ? i.checked : f === 'order' ? +i.value || 0 : i.value; };
      $$('[data-csave]').forEach((b) => b.addEventListener('click', () => { const el = b.closest('[data-club]'); act(b, () => api(`profbot/clubs/${b.dataset.csave}`, { method: 'PUT', body: { name: val(el, 'name'), text: val(el, 'text'), order: val(el, 'order'), active: val(el, 'active') } }), 'Клуб збережено').then(re); }));
      $$('[data-cdel]').forEach((b) => b.addEventListener('click', () => { if (!confirm('Видалити клуб із бота?')) return; quiet(act(b, () => api(`profbot/clubs/${b.dataset.cdel}`, { method: 'DELETE' }), 'Клуб видалено').then(re)); }));
      $$('[data-cimg]').forEach((i) => i.addEventListener('change', () => { const fd = new FormData(); fd.append('file', i.files[0]); act(null, () => api(`profbot/clubs/${i.dataset.cimg}/image`, { method: 'POST', form: fd }), 'Картинку завантажено').then(re); }));
      $$('[data-cimgdel]').forEach((b) => b.addEventListener('click', () => act(b, () => api(`profbot/clubs/${b.dataset.cimgdel}/image`, { method: 'DELETE' }), 'Картинку прибрано').then(re)));
      $('#bc-add').addEventListener('click', (e) => act(e.currentTarget, () => api('profbot/clubs', { method: 'POST', body: { name: $('#bc-name').value, text: $('#bc-text').value, order: +$('#bc-order').value || 0 } }), 'Клуб додано').then(re));
      $('#bd-retry')?.addEventListener('click', (e) => act(e.currentTarget, () => api('profbot/documents/retry', { method: 'POST' }), 'Повтор запущено').then(re));
    },
    async membersEditor(el, code, title) {
      if (!el) return;
      let list = [];
      try { list = (await api(`settings/units/${encodeURIComponent(code)}/members`)).members || []; } catch (e) { el.innerHTML = `<div class="text-danger small">${esc(e.message)}</div>`; return; }
      const row = (m, i) => `<tr data-mi="${i}"><td><input class="form-control form-control-sm" data-mn value="${esc(m.name || '')}" placeholder="Ім’я ПРІЗВИЩЕ"></td><td><input class="form-control form-control-sm" data-me value="${esc(m.email || '')}" placeholder="e-mail"></td><td><input class="form-control form-control-sm" data-mnote value="${esc(m.note || '')}" placeholder="примітка (напр. група, факультет)"></td><td class="strike-col"><span data-sacc="${esc(m.email || '')}" data-srole="member:${esc(code)}:${i}"></span></td><td class="text-end"><button class="btn btn-sm btn-outline-danger" data-mdel title="Прибрати">×</button></td></tr>`;
      el.innerHTML = `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Ім’я ПРІЗВИЩЕ</th><th>E-mail</th><th>Примітка</th><th class="strike-col">Strike</th><th style="width:2.5rem"></th></tr></thead><tbody id="ml-${esc(code)}">${list.map(row).join('')}</tbody></table></div>
        <div class="d-flex gap-2"><button class="btn btn-sm btn-outline-secondary" data-madd>+ Додати</button><button class="btn btn-sm btn-primary" data-msave>Зберегти склад</button></div>
        `;
      const tb = el.querySelector('tbody');
      const bind = () => tb.querySelectorAll('[data-mdel]').forEach((b) => { b.onclick = () => b.closest('tr').remove(); });
      bind();
      el.querySelector('[data-madd]').onclick = () => { tb.insertAdjacentHTML('beforeend', row({}, Date.now())); bind(); tb.querySelector('tr:last-child input')?.focus(); };
      const collect = () => Array.from(tb.querySelectorAll('tr')).map((tr) => ({ name: tr.querySelector('[data-mn]').value, email: tr.querySelector('[data-me]').value, note: tr.querySelector('[data-mnote]').value }));
      const saveM = async () => {
        const items = collect();
        if (JSON.stringify(items) === JSON.stringify(list.map((m) => ({ name: m.name || '', email: m.email || '', note: m.note || '' })))) return;
        const gone = list.filter((m) => m.email && !items.some((x) => x.email.trim().toLowerCase() === m.email));
        const lines = strikeChanges(list.map((m) => { const x = items.find((i) => i.email.trim().toLowerCase() === m.email); return x ? { title, oldName: m.name, newName: x.name, oldEmail: m.email, newEmail: x.email } : null; }).filter(Boolean))
          .concat(gone.map((m) => `• ${m.name} (${m.email}) більше не ${title.toLocaleLowerCase('uk')} — якщо ця пошта ніде більше не вказана, акаунт Strike буде деактивовано`));
        if (!confirmStrike(lines)) throw new Error('Збереження скасовано');
        list = (await api(`settings/units/${encodeURIComponent(code)}/members`, { method: 'PUT', body: { members: items } })).members;
      };
      this.saveMembers = saveM;
      el.querySelector('[data-msave]').onclick = (e) => act(e.currentTarget, async () => { await saveM(); this.syncSoon = true; await this.render(); }, 'Склад збережено');
      this.fillStrike();
    },
    newCommission(s) {
      const used = new Set(Object.keys(s.units));
      const nextPerm = () => { for (let n = 14; n < 100; n += 1) { const c = String(n).padStart(2, '0'); if (!used.has(c)) return c; } return ''; };
      const nextTemp = (p) => { for (let n = 1; n < 100; n += 1) { const c = `13-${p}${n}`; if (!used.has(c)) return c; } return ''; };
      const suggest = (k) => (k === 'commission' ? nextPerm() : nextTemp(k === 'working_group' ? 'rg' : 'tk'));
      const m = modal('Нова комісія або робоча група', `
        <div class="row g-2 small">
          <div class="col-12"><label class="form-label mb-0">Вид</label><select class="form-select form-select-sm" id="nc-kind"><option value="commission">Постійна комісія</option><option value="temp_commission">Тимчасова комісія</option><option value="working_group">Робоча група</option></select></div>
          <div class="col-md-6"><label class="form-label mb-0">Назва (називний відмінок)</label><input class="form-control form-control-sm" id="nc-nom" placeholder="комісія з питань гуртожитків"></div>
          <div class="col-md-6"><label class="form-label mb-0">Родовий відмінок</label><input class="form-control form-control-sm" id="nc-gen" placeholder="комісії з питань гуртожитків"></div>
          <div class="col-md-6"><label class="form-label mb-0">Знахідний відмінок</label><input class="form-control form-control-sm" id="nc-acc" placeholder="комісію з питань гуртожитків"></div>
          <div class="col-md-6"><label class="form-label mb-0">Скорочено</label><input class="form-control form-control-sm" id="nc-short" placeholder="Комісія з гуртожитків"></div>
          <div class="col-md-4"><label class="form-label mb-0" title="Індекс підрозділу за п. 9.7 Інструкції">Індекс</label><input class="form-control form-control-sm" id="nc-code" value="${esc(suggest('commission'))}"></div>
          <div class="col-md-4" id="nc-until-w" hidden><label class="form-label mb-0">Повноваження до</label><input type="date" class="form-control form-control-sm" id="nc-until"></div>
          <div class="col-md-4"><label class="form-label mb-0">Службова скринька</label><input class="form-control form-control-sm" id="nc-email" placeholder="необов’язково"></div>
        </div>
        `, [
        { label: 'Скасувати' },
        { label: '<i class="bi bi-plus-lg"></i> Створити', cls: 'btn-success', onClick: async (mm) => {
          const v = (id) => mm.querySelector(id).value.trim();
          const kind = v('#nc-kind');
          const body = { code: v('#nc-code'), kind, nom: v('#nc-nom'), gen: v('#nc-gen'), acc: v('#nc-acc'), short: v('#nc-short'), email: v('#nc-email'), valid_until: kind === 'commission' ? '' : v('#nc-until') };
          const r = await api('settings/units', { method: 'POST', body });
          toast('Створено — тепер вкажіть голову, секретаря й членів');
          this.ptab = r.code; ctx.catalog = null; this.syncSoon = true; await this.render();
        } }]);
      m.querySelector('#nc-kind').addEventListener('change', (e) => { const k = e.target.value; m.querySelector('#nc-code').value = suggest(k); m.querySelector('#nc-until-w').hidden = k === 'commission'; });
      m.querySelector('#nc-nom').addEventListener('input', (e) => { const g = m.querySelector('#nc-acc'); if (!g.dataset.touched) g.value = e.target.value.replace(/^комісія/, 'комісію').replace(/^робоча група/, 'робочу групу'); });
      m.querySelector('#nc-acc').addEventListener('input', (e) => { e.target.dataset.touched = '1'; });
    },
    async strikeCard(fresh = false) {
      const el = $('#strike-card'); if (!el) return;
      let st;
      try { st = this.strike = await api(`strike/status${fresh ? '?fresh=true' : ''}`); } catch (e) { el.innerHTML = ''; return; }
      if (this.syncSoon && st.configured) {   // зміни щойно збережено — Strike синхронізується у фоні за кілька секунд
        this.syncSoon = false;
        const page = ctx; setTimeout(() => { if (ctx === page && $('#strike-card')) this.strikeCard(true); }, 7000);
      }
      if (!st.configured) {
        el.innerHTML = card('<i class="bi bi-chat-square-dots"></i> Strike', '<div class="small-note">Strike не підключено.</div>');
        this.fillStrike(); return;
      }
      const dirn = st.directory || {}; const warn = dirn.warnings || [];
      const active = Object.values(st.accounts || {}).filter((a) => a.active).length;
      const groups = Object.values(st.units || {}).filter((u) => u.active).length;
      const last = st.last_sync?.finished_at ? dt(new Date(st.last_sync.finished_at * 1000).toISOString()) : '—';
      el.innerHTML = card('<i class="bi bi-chat-square-dots"></i> Strike', `
        <div class="d-flex flex-wrap gap-3 align-items-center small">
          ${st.ok ? '<span class="badge text-bg-success">підключено</span>' : `<span class="badge text-bg-danger">недоступний</span><span>${esc(st.error || '')}</span>`}
          ${st.public_url ? `<a href="${esc(st.public_url)}" target="_blank" rel="noopener">${esc(st.public_url.replace(/^https?:\/\//, ''))}</a>` : ''}
          ${st.ok ? `<span>Акаунтів: <b>${active}</b> з ${(dirn.officials || []).length} · груп: <b>${groups}</b></span><span class="muted">Синхронізовано: ${esc(last)}</span>` : ''}
          <span class="corp-spacer"></span>
          <a class="small" href="${BASE}corp/prava" title="Хто, крім Голови, отримує архіви паролів — право «Архіви паролів Strike»">Архіви паролів: права</a>
          <button class="btn btn-sm btn-outline-primary" id="st-sync"><i class="bi bi-arrow-repeat"></i> Синхронізувати</button>
        </div>
        ${st.sync_error?.error ? `<div class="alert alert-warning py-1 small mt-2 mb-0">Остання спроба синхронізації (${esc(dt(st.sync_error.at))}): ${esc(st.sync_error.error)}</div>` : ''}
        ${warn.length ? `<ul class="small mt-2 mb-0 corp-warn">${warn.map((w) => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
        ${(st.last_push?.changes || []).length ? `<details class="small mt-2"><summary>Зміни осіб на посадах (${st.last_push.changes.length})</summary><ul class="mb-0 mt-1">${st.last_push.changes.slice(0, 10).map((c) => `<li><span class="muted">${esc(dt(c.at))}</span> · ${c.kind === 'handover'
          ? `${esc(c.email)}: ${esc(c.old)} → <b>${esc(c.new)}</b> — акаунт передано, пароль оновлено, сеанси попередника завершено`
          : `${esc(c.position || '')}: ${esc(c.old)} (${esc(c.old_email)}) → <b>${esc(c.new)}</b> (${esc(c.email)}) — новий акаунт, старий деактивовано`}</li>`).join('')}</ul></details>` : ''}
        ${st.notices && (st.notices.pending || st.notices.failed) ? `<div class="small mt-1 ${st.notices.failed ? 'neg' : 'muted'}">Сповіщення SPILKA у Strike: у черзі ${st.notices.pending}${st.notices.failed ? `, не доставлено ${st.notices.failed}${st.notices.last_error?.last_error ? ` (${esc(st.notices.last_error.last_error)})` : ''}` : ''}</div>` : ''}<div></div>`);
      $('#st-sync')?.addEventListener('click', (e) => act(e.currentTarget, async () => { await this.saveVisible?.(); const r = await api('strike/sync', { method: 'POST', body: {} }); if (r.credentials?.count) toast(`Нових облікових даних: ${r.credentials.count} — ${credWhere(r.credentials)}`); this.strike = await api('strike/status?fresh=true'); await this.strikeCard(); }, 'Strike синхронізовано'));
      this.fillStrike();
    },
    fillStrike() {
      const st = this.strike || {};
      const ur = $('#urooms');
      if (ur) {
        const u = st.units?.[this.ptab];
        ur.innerHTML = u?.active ? `<i class="bi bi-chat-square-dots"></i> Strike: ${Object.entries(u.links || {}).map(([k, v]) => `<a href="${esc(v)}" target="_blank" rel="noopener">${{ space: 'простір', meeting: 'засідання' }[k] || esc(k)}</a>`).join(' · ')}`
          : (st.configured && st.ok ? '<span class="muted">Групи в Strike ще немає — вкажіть людей з e-mail і збережіть</span>' : '');
      }
      const skipped = new Map((st.directory?.skipped || []).map((x) => [x.role, x]));
      $$('[data-sacc]').forEach((el) => {
        if (!st.configured) { el.innerHTML = '<span class="muted small">—</span>'; return; }
        const email = (el.dataset.sacc || '').toLowerCase(); const sk = skipped.get(el.dataset.srole);
        const a = st.accounts?.[email];
        if (sk?.reason === 'спільна пошта') { el.innerHTML = `<span class="badge text-bg-warning" title="Ця пошта вже належить: ${esc(st.accounts?.[email]?.name || 'іншій посадовій особі')}. Один e-mail — один акаунт: вкажіть особисту пошту.">спільна пошта</span>`; return; }
        if (sk?.reason === 'немає імені') { el.innerHTML = '<span class="muted small" title="Акаунт Strike створюється для посадової особи з ім’ям і e-mail">без імені — акаунта немає</span>'; return; }
        if (sk?.reason === 'немає e-mail') { el.innerHTML = '<span class="muted small" title="Вкажіть e-mail — для нього буде створено акаунт Strike">без e-mail — акаунта немає</span>'; return; }
        if (!email) { el.innerHTML = '<span class="muted small">—</span>'; return; }
        const badgeHtml = a?.active ? `<span class="badge text-bg-success" title="${esc(a.user_id)}">${esc(a.user_id.split(':')[0])}</span>` : (a ? '<span class="badge text-bg-secondary">деактивовано</span>' : '<span class="badge text-bg-light">немає акаунта</span>');
        el.innerHTML = `<span class="d-inline-flex gap-1 align-items-center">${badgeHtml}<button class="btn btn-sm btn-outline-primary py-0 px-1" data-sgen="${esc(email)}" title="${a?.active ? 'Новий пароль' : 'Створити акаунт Strike'}">${a?.active ? '<i class="bi bi-key"></i>' : '<i class="bi bi-person-plus"></i> Згенерувати акаунт Strike'}</button></span>`;
      });
      $$('[data-sgen]').forEach((b) => b.addEventListener('click', () => {
        const email = b.dataset.sgen; const a = st.accounts?.[email];
        if (a?.active && !confirm(`Згенерувати новий пароль Strike для ${email}? Усі сеанси цієї особи завершаться, новий пароль прийде Голові архівом в особисті повідомлення Strike.`)) return;
        quiet(act(b, async () => {
          await this.saveVisible?.();
          const r = await api('strike/accounts', { method: 'POST', body: { email } });
          const res = (r.results || [])[0] || {}; const c = r.credentials || {};
          const what = { created: 'акаунт створено', reset: 'пароль оновлено', reactivated: 'акаунт відновлено' }[res.status] || res.status;
          toast(`Strike, ${email}: ${what}. ${credWhere(c)}`);
          this.strike = await api('strike/status?fresh=true'); this.fillStrike();
        }));
      }));
    },
    async render() {
      if (!isDirector()) {
        root.innerHTML = `<div class="alert alert-info">Налаштування застосунку доступні лише Голові ППОС ОНЕУ. Ваш рівень доступу — <b>${esc(ctx.status.access?.label || '')}</b> (${esc(ctx.status.access?.name || '')}).</div>`;
        return;
      }
      const s = ctx.settings = await api('settings');
      const dir = isDirector();
      root.innerHTML = `
        <ul class="nav nav-tabs corp-tabs">${[['people', 'Посадові особи'], ['units', 'Підрозділи та скриньки'], ['rights', 'Права'], ['mail', 'Пошта'], ['nom', 'Номенклатура справ'], ['tpl', 'Шаблони бланків'], ['access', 'Рівні доступу'], ['bot', 'Телеграм-бот'], ['sys', 'Система']]
          .map(([k, l]) => `<li class="nav-item"><a class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul><div id="tab"></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', () => { this.tab = a.dataset.tab; this.render(); }));
      const t = $('#tab'); const ro = dir ? '' : 'disabled';
      if (this.tab === 'people') {
        await this.officials(t, s);
      } else if (this.tab === 'rights') {
        t.innerHTML = '<div class="mt-3"></div><div id="rt-host"></div>';
        await Rights.render($('#rt-host'));
      } else if (this.tab === 'units') {
        const prot = new Set(s.protected_units || []);
        const F = ['nom', 'gen', 'acc', 'short', 'email'];
        t.innerHTML = card('Структурні підрозділи (п. 9.7 Інструкції)', `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th style="width:6.5rem">Індекс</th><th>Назва (наз. відм.)</th><th>Родовий відмінок</th><th>Знахідний</th><th>Скорочено</th><th>E-mail</th><th title="Нумерація документів за навчальним роком">Навч. рік</th>${dir ? '<th style="width:2.5rem"></th>' : ''}</tr></thead><tbody>
          ${unitEntries(s.units).map(([k, u]) => `<tr><td>${esc(k)}</td>${F.map((f) => `<td><input class="form-control form-control-sm" data-u="${esc(k)}" data-uf="${f}" value="${esc(u[f] || '')}" ${ro}></td>`).join('')}<td class="text-center"><input type="checkbox" class="form-check-input" data-u="${esc(k)}" data-uf="academic_year" ${String(u.academic_year) === '1' ? 'checked' : ''} ${ro}></td>
            ${dir ? `<td class="text-end">${prot.has(k) ? '<span class="muted small" title="Базовий орган Профспілки">🔒</span>' : `<button class="btn btn-sm btn-outline-danger" data-udel="${esc(k)}" title="Видалити підрозділ">×</button>`}</td>` : ''}</tr>`).join('')}
          </tbody>${dir ? `<tfoot><tr class="corp-newrow"><td><input class="form-control form-control-sm" id="nu-code" placeholder="14 / 11-fpm"></td>${F.map((f) => `<td><input class="form-control form-control-sm" id="nu-${f}" placeholder="${{ nom: 'нова комісія', gen: 'нової комісії', acc: 'нову комісію', short: 'скорочено', email: 'e-mail' }[f]}"></td>`).join('')}<td class="text-center"><input type="checkbox" class="form-check-input" id="nu-ay"></td><td class="text-end"><button class="btn btn-sm btn-success" id="nu-add" title="Додати підрозділ">+</button></td></tr></tfoot>` : ''}</table></div>
          
          ${dir ? '<button class="btn btn-sm btn-primary mt-2" id="usave">Зберегти</button>' : ''}`) +
          card('Службові скриньки', `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Адреса</th><th>Кому</th><th>Призначення</th><th>Теги в архіві (через кому)</th>${dir ? '<th style="width:2.5rem"></th>' : ''}</tr></thead><tbody id="mbl">
            ${s.mailboxes.map((m, i) => this.mbRow(m, i, ro, dir)).join('')}</tbody></table></div>
            
            ${dir ? '<div class="d-flex gap-2 mt-2"><button class="btn btn-sm btn-outline-secondary" id="mbadd">+ Додати скриньку</button><button class="btn btn-sm btn-primary" id="mbsave">Зберегти скриньки</button></div>' : ''}`);
        const collectUnits = () => { const patch = {}; $$('[data-u]').forEach((i) => { (patch[i.dataset.u] ||= {})[i.dataset.uf] = i.type === 'checkbox' ? (i.checked ? '1' : '0') : i.value; }); return patch; };
        $('#usave')?.addEventListener('click', (e) => act(e.currentTarget, async () => { await api('settings/units', { method: 'PUT', body: collectUnits() }); await this.render(); }, 'Збережено'));
        $('#nu-add')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
          await api('settings/units', { method: 'PUT', body: collectUnits() });
          const body = { code: $('#nu-code').value, academic_year: $('#nu-ay').checked ? '1' : '0' }; F.forEach((f) => { body[f] = $(`#nu-${f}`).value; });
          await api('settings/units', { method: 'POST', body }); ctx.catalog = null; await this.render();
        }, 'Підрозділ додано'));
        $$('[data-udel]').forEach((b) => b.addEventListener('click', () => {
          const u = s.units[b.dataset.udel];
          if (!confirm(`Видалити підрозділ «${u.nom}» (${b.dataset.udel})?`)) return;
          quiet(act(b, async () => { await api('settings/units', { method: 'PUT', body: collectUnits() }); await api(`settings/units/${encodeURIComponent(b.dataset.udel)}`, { method: 'DELETE' }); ctx.catalog = null; await this.render(); }, 'Підрозділ видалено'));
        }));
        const bindMb = () => $$('[data-mbdel]').forEach((b) => { b.onclick = () => b.closest('tr').remove(); });
        bindMb();
        $('#mbadd')?.addEventListener('click', () => { $('#mbl').insertAdjacentHTML('beforeend', this.mbRow({ email: '', label: '', purpose: '', tags: [] }, Date.now(), ro, dir)); bindMb(); $('#mbl tr:last-child input')?.focus(); });
        $('#mbsave')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
          const mailboxes = $$('#mbl tr').map((tr) => ({ email: tr.querySelector('[data-mf="email"]').value, label: tr.querySelector('[data-mf="label"]').value, purpose: tr.querySelector('[data-mf="purpose"]').value, tags: tr.querySelector('[data-mf="tags"]').value, owner: tr.dataset.owner || '' }));
          await api('settings/mailboxes', { method: 'PUT', body: { mailboxes } }); await this.render();
        }, 'Скриньки збережено'));
      } else if (this.tab === 'mail') {
        t.innerHTML = card('Підключені скриньки', '<div id="macc" class="small"><span class="spinner-border spinner-border-sm"></span> Завантаження…</div>') +
          card('Підключити скриньки', `
          <div class="row g-2 mb-2"><div class="col-md-5"><label class="form-label small mb-0">IMAP-сервер</label><input class="form-control form-control-sm" id="mh" placeholder="imap.gmail.com / mail.pposoneu.org" ${ro}></div><div class="col-md-2"><label class="form-label small mb-0">Порт</label><input class="form-control form-control-sm" id="mp" value="993" ${ro}></div><div class="col-md-3"><label class="form-label small mb-0">Захист</label><select class="form-select form-select-sm" id="ms" ${ro}><option value="2">SSL</option><option value="3">STARTTLS</option><option value="1">без шифрування</option></select></div></div>
          <table class="table table-sm corp-table align-middle"><thead><tr><th></th><th>Скринька</th><th>Логін</th><th>Пароль (застосунку)</th><th style="width:2.5rem"></th></tr></thead><tbody id="mrows">
          ${s.mailboxes.map((m) => this.mailRow(m.email, m.label, false, ro)).join('')}</tbody></table>
          ${dir ? '<div class="d-flex gap-2"><button class="btn btn-sm btn-outline-secondary" id="mother">+ Інша скринька</button><button class="btn btn-sm btn-primary" id="msave">Підключити позначені</button></div>' : ''}
          `);
        const loadAcc = async () => {
          const box = $('#macc'); if (!box) return;
          if (!dir) { box.textContent = 'Доступно Голові.'; return; }
          const r = await api('settings/mail-accounts');
          const connected = new Set(r.accounts.map((a) => a.email));
          $$('#mrows tr[data-email]').forEach((tr) => { const st = tr.querySelector('.mst'); if (st) st.innerHTML = connected.has(tr.dataset.email) ? '<span class="pos small">підключено</span>' : ''; });
          box.innerHTML = r.error ? `<div class="neg">${esc(r.error)}</div>` : r.accounts.length ? `<table class="table table-sm corp-table align-middle mb-0"><thead><tr><th>Скринька</th><th>IMAP-сервер</th><th>Логін</th><th>Правил</th><th></th></tr></thead><tbody>
            ${r.accounts.map((a) => `<tr><td><b>${esc(a.email)}</b>${a.spilka ? '' : ' <span class="badge text-bg-light" title="Створено в Paperless вручну">вручну</span>'}</td><td>${esc(a.imap_server || '')}:${esc(a.imap_port || '')}</td><td>${esc(a.username || '')}</td><td>${a.rules}</td>
              <td class="text-end"><button class="btn btn-sm btn-outline-danger" data-macdel="${a.id}" data-email="${esc(a.email)}" title="Відключити скриньку">Відключити</button></td></tr>`).join('')}</tbody></table>
            ` : 'Жодної скриньки ще не підключено.';
          $$('[data-macdel]').forEach((b) => b.addEventListener('click', () => {
            if (!confirm(`Відключити ${b.dataset.email}? Нові листи перестануть надходити в архів; отримані документи залишаться.`)) return;
            quiet(act(b, () => api(`settings/mail-accounts/${b.dataset.macdel}`, { method: 'DELETE' }), 'Скриньку відключено').then(loadAcc));
          }));
        };
        loadAcc().catch((e) => { const box = $('#macc'); if (box) box.innerHTML = `<span class="neg">${esc(e.message)}</span>`; });
        const bindRows = () => $$('[data-mdel]').forEach((b) => { b.onclick = () => b.closest('tr').remove(); });
        $('#mother')?.addEventListener('click', () => { $('#mrows').insertAdjacentHTML('beforeend', this.mailRow('', '', true, ro)); bindRows(); $('#mrows tr:last-child [data-mf="email"]')?.focus(); });
        $('#msave')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
          const accounts = $$('#mrows tr').filter((tr) => tr.querySelector('[data-mf="on"]').checked).map((tr) => {
            const email = (tr.querySelector('[data-mf="email"]')?.value ?? tr.dataset.email).trim();
            return { email, imap_server: $('#mh').value.trim(), imap_port: $('#mp').value, imap_security: $('#ms').value, username: tr.querySelector('[data-mf="login"]').value.trim() || email, password: tr.querySelector('[data-mf="pw"]').value };
          });
          if (!accounts.length) throw new Error('Позначте скриньки'); if (!$('#mh').value.trim()) throw new Error('Вкажіть IMAP-сервер');
          if (accounts.some((a) => !a.email)) throw new Error('Вкажіть адресу скриньки');
          await api('settings/mail-accounts', { method: 'POST', body: { accounts } }); await this.render();
        }, 'Скриньки підключено до архіву'));
      } else if (this.tab === 'nom') {
        t.innerHTML = card('Номенклатура справ (індекс справи, заголовок, строк зберігання)', `
          <table class="table table-sm corp-table align-middle"><thead><tr><th style="width:7rem">Індекс</th><th>Заголовок справи</th><th style="width:14rem">Строк зберігання</th><th></th></tr></thead><tbody id="nb">${s.nomenclature.map((x, i) => `<tr><td><input class="form-control form-control-sm" data-n0="${i}" value="${esc(x[0])}" ${ro}></td><td><input class="form-control form-control-sm" data-n1="${i}" value="${esc(x[1])}" ${ro}></td><td><input class="form-control form-control-sm" data-n2="${i}" value="${esc(x[2])}" ${ro}></td><td>${dir ? `<button class="btn btn-sm btn-outline-danger" data-nx="${i}">×</button>` : ''}</td></tr>`).join('')}</tbody></table>
          ${dir ? '<button class="btn btn-sm btn-outline-secondary" id="nadd">+ справа</button> <button class="btn btn-sm btn-primary" id="nsave">Зберегти</button>' : ''}`);
        const rows = s.nomenclature.map((x) => [...x]);
        $('#nadd')?.addEventListener('click', () => { rows.push(['', '', '']); s.nomenclature = rows; this.render(); });
        $$('[data-nx]').forEach((b) => b.addEventListener('click', () => { rows.splice(+b.dataset.nx, 1); s.nomenclature = rows; b.closest('tr').remove(); }));
        $('#nsave')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
          const items = rows.map((_, i) => [$(`[data-n0="${i}"]`)?.value, $(`[data-n1="${i}"]`)?.value, $(`[data-n2="${i}"]`)?.value]).filter((x) => x[0]);
          await api('settings/nomenclature', { method: 'PUT', body: { items } }); await this.render();
        }, 'Номенклатуру збережено'));
      } else if (this.tab === 'access') {
        const a = await api('access');
        const ls = a.last_sync;
        t.innerHTML = `<div class="row"><div class="col-xl-7">${card('Три рівні доступу', `<table class="table table-sm corp-table align-middle mb-2"><thead><tr><th>Рівень</th><th>Хто</th><th>Що можна</th></tr></thead><tbody>
            <tr><td><b>Голова</b><div class="small-note">повний доступ</div></td><td class="small">${esc(a.director_email)} — єдиний адміністратор Paperless-ngx</td><td class="small">усе, зокрема налаштування застосунку, затвердження редакцій основних документів, Довідник ШІ-діловода, журнал дій</td></tr>
            <tr><td><b>Профком</b><div class="small-note">повний без налаштувань</div></td><td class="small">власники права «Рівень «Профком» у SPILKA» — за замовчуванням e-mail із «Посадових осіб» і «Підрозділів та скриньок» (право можна передати чи надати іншій особі — вкладка «Права»), або група «${esc(a.groups.member)}»</td><td class="small">усі документи SPILKA і архіву: створення, ШІ, підписання (зокрема «власноруч»), реєстрація, журнали, архівування; теги, кореспонденти, типи в Paperless. Без налаштувань, користувачів, пошти й процесів Paperless</td></tr>
            <tr><td><b>Гість</b><div class="small-note">гостьовий</div></td><td class="small">будь-який інший обліковий запис (група «${esc(a.groups.guest)}» призначається автоматично)</td><td class="small">перегляд і завантаження бланків, Інструкції, основних документів і власних документів; створення документів (зокрема з ШІ); надсилання на підпис члену профкому, якого стосується документ, або на e-mail вручну. Підписаний документ гостя відкривається йому в архіві</td></tr></tbody></table>
            `)}</div>
          <div class="col-xl-5">${card('Рівень «Профком» зараз мають', `<div class="small mb-2">${a.member_emails.map((e) => `<span class="chip">${esc(e)}</span>`).join(' ') || '—'}</div>
            
            ${ls?.backfill_error ? `<div class="alert alert-warning py-1 small">Дозволи на документи архіву: ${esc(ls.backfill_error)}</div>` : ''}
            ${ls?.changed?.length ? `<div class="small mb-2">Змінено: ${ls.changed.map((c) => `${esc(c.user)} → ${c.level === 'member' ? 'Профком' : 'Гість'}`).join(', ')}</div>` : ''}
            <button class="btn btn-sm btn-outline-primary" id="acc-sync"><i class="bi bi-arrow-repeat"></i> Синхронізувати з Paperless</button>
            `)}</div></div>`;
        $('#acc-sync').addEventListener('click', (e) => act(e.currentTarget, () => api('access/sync', { method: 'POST' }), 'Групи доступу оновлено').then(() => this.render()));
      } else if (this.tab === 'bot') {
        await this.botTab(t);
      } else if (this.tab === 'tpl') {
        ctx.catalog = ctx.catalog || await api('blanks');
        const all = ctx.catalog.categories.flatMap((c) => c.blanks);
        t.innerHTML = card('Шаблони бланків', `
          <table class="table table-sm corp-table align-middle"><thead><tr><th>№</th><th>Бланк</th><th>Шаблон</th><th></th></tr></thead><tbody>${all.filter((b) => b.kind !== 'reference' && !KIND_FIN.includes(b.kind)).map((b) => `<tr><td>${esc(b.no)}</td><td>${esc(b.title)}</td><td>${b.custom_template ? '<span class="badge text-bg-info">свій</span>' : '<span class="muted small">стандартний</span>'}</td><td class="text-end text-nowrap">
            <a class="btn btn-sm btn-outline-secondary" href="${url(`blanks/${b.no}/download`)}"><i class="bi bi-download"></i></a>
            ${dir ? `<label class="btn btn-sm btn-outline-primary mb-0" title="Замінити шаблон"><i class="bi bi-upload"></i><input type="file" hidden accept="${KIND_FIN.includes(b.kind) ? (b.kind === 'zvit' ? '.xls,.xlsx' : '.docx') : '.docx'}" data-tpl="${esc(b.no)}"></label>${b.custom_template ? ` <button class="btn btn-sm btn-outline-danger" data-tplx="${esc(b.no)}" title="Повернути стандартний">↺</button>` : ''}` : ''}</td></tr>`).join('')}</tbody></table>`);
        $$('[data-tpl]').forEach((i) => i.addEventListener('change', () => { const fd = new FormData(); fd.append('file', i.files[0]); act(null, () => api(`blanks/${i.dataset.tpl}/template`, { method: 'POST', form: fd }), 'Шаблон замінено').then(() => { ctx.catalog = null; this.render(); }); }));
        $$('[data-tplx]').forEach((b) => b.addEventListener('click', () => act(b, () => api(`blanks/${b.dataset.tplx}/template`, { method: 'DELETE' }), 'Повернуто стандартний шаблон').then(() => { ctx.catalog = null; this.render(); })));
      } else {
        const ai = s.ai; const pl = s.paperless;
        t.innerHTML = `<div class="row"><div class="col-lg-6">${card('Стан', `<ul class="check-list small">
            <li class="${pl.ok ? 'ok' : 'error'}">Архів: ${pl.ok ? 'підключено' : 'не підключено'}</li>
            <li class="${ai.provider !== 'none' ? 'ok' : 'warn'}">ШІ: ${ai.provider === 'none' ? 'не підключено' : 'підключено'}</li>
            <li class="${s.vnesok ? 'ok' : 'info'}">VNESOK: ${s.vnesok ? 'підключено' : 'не підключено'}</li>
            <li class="${s.edr_error ? 'warn' : 'ok'}">ЄДР: Голова — ${esc(s.org.director_display)}${s.edr_error ? ` · остання перевірка: ${esc(s.edr_error.error)}` : ''}</li></ul>
            ${dir ? '<div class="d-flex gap-2 flex-wrap"><button class="btn btn-sm btn-outline-primary" id="tax">Оновити теги, типи й поля в Paperless</button><button class="btn btn-sm btn-outline-primary" id="edr">Перевірити ЄДР</button></div>' : ''}`)}</div>
          <div class="col-lg-6">${card('Журнал подій', '<div id="aud" class="small" style="max-height:420px;overflow:auto">…</div>')}</div></div>`;
        $('#tax')?.addEventListener('click', (e) => act(e.currentTarget, () => api('paperless/taxonomy', { method: 'POST' }), 'Таксономію оновлено'));
        $('#edr')?.addEventListener('click', (e) => act(e.currentTarget, () => api('org/refresh', { method: 'POST' }), 'ЄДР перевірено').then(() => this.render()));
        if (dir) api('audit').then((r) => { $('#aud').innerHTML = `<table class="table table-sm corp-table mb-0"><tbody>${r.audit.map((a) => `<tr><td class="text-nowrap">${dt(a.ts)}</td><td>${esc(a.actor)}</td><td>${esc(a.action)}</td><td class="muted">${esc(a.object || '')}</td></tr>`).join('')}</tbody></table>`; }).catch(() => {});
        else $('#aud').textContent = 'Доступно Голові.';
      }
    },
  };

  // ================================================================== ПОМІЧНИК (ШІ-довідник)
  const Assist = {
    chatId: null, messages: [], info: null, busy: false,
    async render(params = {}) {
      const [info] = await Promise.all([api('assistant'), ctx.catalog ? null : api('blanks').then((c) => { ctx.catalog = c; })]);
      this.info = info;
      if (params.chat) await this.open(+params.chat, false);
      else if (!params.keep) { this.chatId = null; this.messages = []; }
      const ai = info.ai || {};
      const aiLine = ai.provider === 'none' ? '<span class="neg">ШІ не підключено</span> — ШІ-діловод показує знайдені джерела й набори бланків'
        : `ШІ: ${esc(ai.provider === 'anthropic' ? 'Claude' : 'локальна модель')} · ${esc(ai.model || '')}`;
      root.innerHTML = `<div class="row assist">
        <div class="col-xl-3 col-lg-4 order-2 order-lg-1">
          ${card('Діалоги', `<button class="btn btn-sm btn-primary w-100 mb-2" id="as-new"><i class="bi bi-plus-lg"></i> Новий діалог</button><div id="as-chats" class="as-chats"></div>`)}
          ${this.wikiCard(info.wiki || {})}
          ${info.kb.visible === false ? '' : card('Довідник ШІ-діловода', `<div class="small-note mb-2">${info.kb.is_default ? '<b>Ще не заповнено.</b>' : `Оновлено ${dt(info.kb.updated_at)}.`}</div>
            <button class="btn btn-sm btn-outline-primary" id="as-kb">${info.kb.editable ? '<i class="bi bi-pencil"></i> Редагувати' : '<i class="bi bi-eye"></i> Переглянути'}</button>`)}
          ${card('Набори бланків під подію', `<div class="as-kits">${(info.kits || []).map((k) => `<button class="btn btn-sm btn-outline-secondary" data-kit="${esc(k.title)}" title="Бланки: ${esc(k.blanks.join(', '))}">${esc(k.title)}</button>`).join('')}</div>`)}
        </div>
        <div class="col-xl-9 col-lg-8 order-1 order-lg-2">
          <div class="card as-card"><div class="card-header d-flex align-items-center gap-2"><h3 class="card-title flex-grow-1"><i class="bi bi-robot"></i> ШІ-діловод</h3></div>
            <div class="card-body as-log" id="as-log"></div>
            <div class="card-footer as-input"><textarea class="form-control" id="as-q" rows="2" maxlength="2000" placeholder="Запитайте про діловодство, бланки для події, рішення чи відомості про Профспілку…"></textarea>
              <div class="d-flex align-items-center gap-2 mt-2">
                <button class="btn btn-primary" id="as-send"><i class="bi bi-send"></i> Надіслати</button></div></div>
          </div>
        </div></div>`;
      this.renderChats(); this.renderLog();
      const q = $('#as-q');
      q.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this.send(); } });
      $('#as-send').onclick = () => this.send();
      $('#as-new').onclick = () => { this.chatId = null; this.messages = []; this.renderChats(); this.renderLog(); q.focus(); };
      if ($('#as-kb')) $('#as-kb').onclick = () => this.kb();
      $$('[data-kit]').forEach((b) => b.addEventListener('click', () => { q.value = `Які бланки потрібні для події «${b.dataset.kit}» і в якому порядку їх оформити?`; this.send(); }));
      if (params.kb && info.kb.visible !== false) this.kb();
      if (params.q && !this.messages.length) { q.value = params.q; this.send(); } else q.focus();
    },
    // вікі ППОС ОНЕУ (PPOSwiki): адреса з .env (PPOSWIKI_URL) або той самий комп'ютер, порт 8090
    wikiBase() {
      const w = (this.info && this.info.wiki) || {};
      return `${(w.url || `${location.protocol}//${location.hostname}:8090`).replace(/\/+$/, '')}/`;
    },
    link(url) {
      const u = String(url || '');
      if (u.startsWith('wiki:')) return `href="${esc(this.wikiBase() + u.slice(5))}" target="_blank" rel="noopener"`;
      if (/^https?:\/\//.test(u)) return `href="${esc(u)}" target="_blank" rel="noopener"`;
      return `href="${BASE}${esc(u)}"`;
    },
    srcIcon(t) {
      return { wiki: 'journal-bookmark', terms: 'calendar-range', news: 'telegram' }[t] || '';
    },
    wikiCard(w) {
      if (!w.enabled) {
        return card('Вікі ППОС ОНЕУ', '<div class="small-note">Не підключено.</div>');
      }
      const terms = w.terms_total ? `Строки повноважень: внесено ${w.terms_filled} з ${w.terms_total}.` : 'Строків повноважень у вікі ще немає.';
      const hint = w.terms_filled < w.terms_total ? ' Решту впишіть за протоколами у PPOSwiki → <code>data/строки-повноважень.yaml</code>.' : '';
      return card('Вікі ППОС ОНЕУ', `
        <a class="btn btn-sm btn-outline-primary" href="${esc(this.wikiBase())}" target="_blank" rel="noopener"><i class="bi bi-journal-bookmark"></i> Відкрити вікі</a>`);
    },
    renderChats() {
      const box = $('#as-chats'); if (!box) return;
      const list = this.info.chats || [];
      box.innerHTML = list.length ? list.map((c) => `<div class="as-chat ${c.id === this.chatId ? 'active' : ''}" data-chat="${c.id}"><div class="t">${esc(c.title || 'Діалог')}</div><div class="d">${dt(c.updated_at)}</div><button class="btn btn-sm btn-link as-del" data-del="${c.id}" title="Видалити діалог">×</button></div>`).join('')
        : '<div class="small-note">Діалогів ще немає.</div>';
      $$('[data-chat]', box).forEach((el) => el.addEventListener('click', (e) => { if (!e.target.closest('[data-del]')) this.open(+el.dataset.chat); }));
      $$('[data-del]', box).forEach((b) => b.addEventListener('click', () => {
        if (!confirm('Видалити діалог?')) return;
        quiet(act(b, async () => { const r = await api(`assistant/chats/${b.dataset.del}`, { method: 'DELETE' }); this.info.chats = r.chats; if (this.chatId === +b.dataset.del) { this.chatId = null; this.messages = []; this.renderLog(); } this.renderChats(); }));
      }));
    },
    async open(id, rerender = true) {
      const ch = await api(`assistant/chats/${id}`);
      this.chatId = ch.id; this.messages = ch.messages || [];
      if (rerender) { this.renderChats(); this.renderLog(); }
    },
    cite(html, sources) {
      const by = Object.fromEntries((sources || []).map((s) => [String(s.n), s]));
      return html.replace(/\[(\d{1,2}(?:\s*[,;]\s*\d{1,2})*)\]/g, (m, inner) => inner.split(/[,;]\s*/).map((n) => {
        const s = by[n.trim()];
        return s ? `<a class="as-cite" ${this.link(s.url)} title="${esc(s.label)}">${esc(n.trim())}</a>` : '';
      }).join(''));
    },
    msgHtml(m) {
      if (m.role === 'user') return `<div class="as-msg user"><div class="bubble">${esc(m.content).replace(/\n/g, '<br>')}</div></div>`;
      const blanks = (m.blanks || []).map((b) => `<div class="as-blank"><span class="blank-no ${['zvit', 'kosht'].includes(b.kind) ? 'fin' : ''}">${esc(b.no)}</span><span class="t">${esc(b.title)}${b.why ? `<span class="why">${esc(b.why)}</span>` : ''}</span>
        ${canCreate(b) ? `<button class="btn btn-sm btn-primary" data-fill="${esc(b.no)}" title="Створити документ і заповнити"><i class="bi bi-magic"></i></button>` : ''}<a class="btn btn-sm btn-outline-secondary" href="${BASE}corp/blanky?blank=${encodeURIComponent(b.no)}" title="Переглянути бланк"><i class="bi bi-eye"></i></a></div>`).join('');
      const srcs = (m.sources || []).map((s) => `<a class="as-src ${this.srcIcon(s.type) ? 'ext' : ''}" ${this.link(s.url)}><span class="n">${s.n}</span>${this.srcIcon(s.type) ? `<i class="bi bi-${this.srcIcon(s.type)}"></i>` : ''}${esc(s.label)}</a>`).join('');
      return `<div class="as-msg bot"><div class="bubble">${this.cite(md(m.content), m.sources)}
        ${blanks ? `<div class="as-sec">Бланки</div><div class="as-blanks">${blanks}</div>` : ''}
        ${srcs ? `<div class="as-sec">Джерела</div><div class="as-srcs">${srcs}</div>` : ''}
        ${(m.notes || []).length ? `<div class="small-note mt-1">${m.notes.map(esc).join('; ')}</div>` : ''}</div></div>`;
    },
    renderLog() {
      const log = $('#as-log'); if (!log) return;
      if (!this.messages.length) {
        log.innerHTML = `<div class="as-empty"><i class="bi bi-robot"></i><p>Я — ШІ-діловод SPILKA. Підкажу за Інструкцією з діловодства, підберу бланки для події, знайду рішення, документ чи відомості про Профспілку — зокрема у вікі ППОС ОНЕУ.</p>
          <div class="as-examples">${(this.info.examples || []).map((x) => `<button class="btn btn-sm btn-outline-primary" data-ex="${esc(x)}">${esc(x)}</button>`).join('')}</div></div>`;
        $$('[data-ex]', log).forEach((b) => b.addEventListener('click', () => { $('#as-q').value = b.dataset.ex; this.send(); }));
      } else {
        log.innerHTML = this.messages.map((m) => this.msgHtml(m)).join('') + (this.busy ? '<div class="as-msg bot"><div class="bubble typing"><span class="spinner-grow spinner-grow-sm"></span> ШІ-діловод шукає в джерелах і готує відповідь…</div></div>' : '');
        $$('[data-fill]', log).forEach((b) => b.addEventListener('click', () => quiet(Blanky.create(b.dataset.fill, b))));
      }
      log.scrollTop = log.scrollHeight;
    },
    async send() {
      const q = $('#as-q'); const text = (q?.value || '').trim();
      if (!text || this.busy) return;
      this.busy = true; q.value = ''; $('#as-send').disabled = true;
      this.messages.push({ role: 'user', content: text }); this.renderLog();
      try {
        const r = await api('assistant/chat', { method: 'POST', body: { message: text, chat_id: this.chatId } });
        this.chatId = r.chat.id; this.messages.push(r.message);
        this.info.chats = [r.chat, ...(this.info.chats || []).filter((c) => c.id !== r.chat.id)];
      } catch (e) {
        this.messages.pop(); if (q) q.value = text; toast(e.message, 'err');
      } finally {
        this.busy = false;
        if (root && ctx?.page === 'pomichnyk') { const b = $('#as-send'); if (b) b.disabled = false; this.renderLog(); this.renderChats(); $('#as-q')?.focus(); }
      }
    },
    async kb() {
      const k = await api('assistant/kb');
      const edit = this.info.kb.editable;
      modal('Довідник ШІ-діловода', edit
        ? `<textarea class="form-control" id="kb-t" rows="18" style="font-family:var(--bs-font-monospace);font-size:.85rem">${esc(k.text)}</textarea>`
        : `<div class="as-kb">${md(k.text)}</div>`,
      edit ? [{ label: 'Скасувати' }, { label: 'Зберегти', cls: 'btn-primary', onClick: async (m) => { await api('assistant/kb', { method: 'PUT', body: { text: m.querySelector('#kb-t').value } }); toast('Довідник збережено'); await this.render({ keep: 1 }); } }] : [], { wide: true });
    },
  };

  // ================================================================== РЕЄСТР ЧЛЕНІВ (зашифрований) + ІМПОРТ АРХІВУ
  const ST_CLS = { member: 'signed', applied: 'signing', rejected: 'void', left: 'draft' };
  // ------------------------------------------------------------------ динамічні права (corp/rights.py)
  // ================================================================== ЖУРНАЛИ РЕЄСТРАЦІЇ (форми бланків № 2, 3, 4)
  // Як «Журнал обліку інвентаря» у VNESOK: групи (окремі журнали), пошук, підсумки, перевірки, рядок → подробиці,
  // історія змін і дії; «Заповнення» — додати чи виправити запис; «Документ» — журнал за період бланком і Excel.
  const Journals = {
    tab: 'in', kind: 'in', year: '', status: 'active', filter: '', q: '', closed: null, open: new Set(), editId: null, cache: {},
    KINDS: { in: 'Вхідні', out: 'Вихідні', int: 'Внутрішні' },
    ACT: { create: 'зареєстровано', edit: 'змінено', cancel: 'скасовано', restore: 'відновлено', link: 'прив’язано документ' },
    async render(params = {}) {
      if (!isStaff()) { root.innerHTML = '<div class="alert alert-warning">Журнали реєстрації доступні Голові та членам профкому.</div>'; return; }
      if (params.tab) { this.tab = params.tab; if (this.KINDS[params.tab]) this.kind = params.tab; params.tab = null; }
      if (params.entry) { this.editId = +params.entry; this.tab = 'form'; params.entry = null; }
      const tabs = [['in', 'Вхідні'], ['out', 'Вихідні'], ['int', 'Внутрішні'], ['form', 'Заповнення'], ['doc', 'Документ']];
      root.innerHTML = `<ul class="nav nav-tabs corp-tabs">${tabs.map(([k, l]) => `<li class="nav-item"><a href="#" class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul>
        <div id="jr-tab"><div class="text-muted p-3"><span class="spinner-border spinner-border-sm"></span></div></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); this.go(a.dataset.tab); }));
      const t = $('#jr-tab');
      try {
        if (this.KINDS[this.tab]) { this.kind = this.tab; await this.journal(t); }
        else if (this.tab === 'form') await this.form(t);
        else await this.doc(t);
      } catch (e) { t.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
    },
    go(tab, editId = null) { this.tab = tab; this.editId = editId; if (this.KINDS[tab]) this.kind = tab; this.render(); window.scrollTo(0, 0); },
    async load(kind = this.kind) {
      const d = await api(`journals/${kind}?${new URLSearchParams({ year: this.year || '', status: this.status })}`);
      this.cache[kind] = d; this.year = d.year;
      return d;
    },
    who: (a) => (a === 'classifier' ? 'ШІ-діловод' : a === 'system' ? 'SPILKA' : a || '—'),

    // ---------------- журнал
    match(x) {
      if (this.filter === 'nodoc' && (x.paperless_id || x.doc_id)) return false;
      if (this.filter === 'control' && !(x.deadline && !x.done)) return false;
      if (this.filter === 'overdue' && !x.overdue) return false;
      if (!this.q) return true;
      const s = `${x.cells.join(' ')} ${x.journal_label} ${x.kind || ''} ${x.number_on_document || ''}`.toLowerCase();
      return this.q.toLowerCase().split(/\s+/).every((w) => s.includes(w));
    },
    saveClosed() { try { localStorage.setItem('corp.jr.closed', JSON.stringify([...this.closed])); } catch { /* сховище недоступне */ } },
    async journal(t) {
      const d = this.data = await this.load();
      if (!this.closed) { let saved = null; try { saved = JSON.parse(localStorage.getItem('corp.jr.closed') || 'null'); } catch { /* */ } this.closed = new Set(Array.isArray(saved) ? saved : []); }
      const tot = d.totals;
      const kpi = (lbl, val, sub, cls = '') => `<div class="corp-kpi"><div class="lbl">${lbl}</div><div class="val ${cls}">${val}</div><div class="sub">${sub}</div></div>`;
      t.innerHTML = `
        <div class="corp-toolbar mt-3">
          <input class="form-control form-control-sm w-auto" id="jq" placeholder="Пошук: індекс, кореспондент, зміст…" value="${esc(this.q)}" style="min-width:260px">
          <select class="form-select form-select-sm w-auto" id="jy" title="Рік реєстрації">${d.years.map((y) => `<option ${y === d.year ? 'selected' : ''}>${y}</option>`).join('')}</select>
          <select class="form-select form-select-sm w-auto" id="js"><option value="active" ${this.status === 'active' ? 'selected' : ''}>Чинні записи</option><option value="all" ${this.status === 'all' ? 'selected' : ''}>Усі, зі скасованими</option><option value="canceled" ${this.status === 'canceled' ? 'selected' : ''}>Скасовані</option></select>
          <select class="form-select form-select-sm w-auto" id="jf"><option value="">Усі записи</option><option value="nodoc" ${this.filter === 'nodoc' ? 'selected' : ''}>Без документа</option><option value="control" ${this.filter === 'control' ? 'selected' : ''}>На контролі</option><option value="overdue" ${this.filter === 'overdue' ? 'selected' : ''}>Прострочені</option></select>
          <button class="btn btn-sm btn-outline-secondary" id="jexp" title="Розгорнути всі журнали"><i class="bi bi-arrows-expand"></i></button><button class="btn btn-sm btn-outline-secondary" id="jcol" title="Згорнути всі журнали"><i class="bi bi-arrows-collapse"></i></button>
          <span class="corp-spacer"></span>
          <a class="btn btn-sm btn-outline-secondary" href="${url(`journals/${this.kind}/export.xlsx?year=${encodeURIComponent(d.year)}`)}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-excel"></i> XLSX</a>
          <button class="btn btn-sm btn-primary" id="jadd"><i class="bi bi-plus-lg"></i> Додати запис</button>
        </div>
        <div class="corp-kpis">
          ${kpi('Зареєстровано', tot.total, this.kind === 'in' ? `з них звернень: ${tot.appeals}` : `журналів: ${d.groups.length}`)}
          ${kpi('З документом', tot.with_doc, `без документа: ${tot.without_doc}`, tot.without_doc ? '' : 'pos')}
          ${kpi('На контролі', tot.control, tot.overdue ? `<span class="neg">прострочено: ${tot.overdue}</span>` : 'прострочених немає')}
          ${this.kind === 'out' ? kpi('Відправлено', tot.sent, `не позначено: ${tot.total - tot.sent}`) : kpi('Скасовано', tot.canceled, 'помилкові записи (лишаються в історії)')}
        </div>
        <div class="small-note mb-2">${esc(d.title)} · ${esc(d.year)} — форма бланка № ${esc(d.blank)} Інструкції. Записи вносить <b>ШІ-діловод</b> під час класифікації документів, що надходять в архів, і SPILKA під час реєстрації документів із бланків; стовпці, яких ШІ не знає (резолюція, відмітка про виконання, спосіб відправлення…), доповнює профком. Клацніть рядок — посилання на документ, історія змін, редагування.</div>
        <div class="card"><div class="card-body p-0"><div class="table-responsive"><table class="table table-sm corp-table jr-table mb-0" id="jr">
          <thead><tr><th class="text-center">№ з/п</th>${d.columns.map((c) => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody></tbody>
        </table></div></div></div>
        ${d.checks.some((c) => !c.ok) ? card('Перевірки журналу', `<ul class="check-list small mb-0">${d.checks.map((c) => `<li class="${c.ok ? 'ok' : c.level === 'err' ? 'error' : c.level}">${esc(c.name)}${!c.ok && c.items.length ? `<div class="muted">${c.items.map(esc).join(', ')}</div>` : ''}</li>`).join('')}</ul>`) : ''}
        ${this.kind === 'in' && d.incoming?.length ? card('<i class="bi bi-robot"></i> ШІ-діловод: документи, що надійшли в архів', `<div class="table-responsive"><table class="table table-sm corp-table mb-0"><thead><tr><th>Документ</th><th>Результат</th><th>Оновлено</th><th></th></tr></thead><tbody>${d.incoming.map((i) => {
          const r = i.result || {};
          const res = r.error ? `<span class="neg">${esc(r.error)}</span>` : r.skipped ? `<span class="muted">${esc(r.skipped)}</span>` : i.status !== 'done' ? '<span class="muted">обробляється…</span>'
            : `${r.linked ? 'прив’язано до' : 'зареєстровано'} <b>${esc(r.reg_number || '')}</b> · ${esc(r.journal_label || r.doc_type || '')}${r.summary ? ` · ${esc(r.summary)}` : ''}`;
          return `<tr><td><a href="${BASE}documents/${i.paperless_id}/details" target="_blank" rel="noopener">#${i.paperless_id}</a></td><td class="small">${res}</td><td class="small text-nowrap">${dt(i.updated_at)}</td><td class="text-end">${r.error || i.status === 'error' ? `<button class="btn btn-sm btn-outline-primary" data-recl="${i.paperless_id}" title="Класифікувати ще раз">↻</button>` : ''}</td></tr>`;
        }).join('')}</tbody></table></div>`) : ''}`;
      this.drawJournal();
      let tmr;
      $('#jq').addEventListener('input', (e) => { clearTimeout(tmr); tmr = setTimeout(() => { this.q = e.target.value; this.drawJournal(); }, 200); });
      $('#jy').addEventListener('change', (e) => { this.year = e.target.value; this.render(); });
      $('#js').addEventListener('change', (e) => { this.status = e.target.value; this.render(); });
      $('#jf').addEventListener('change', (e) => { this.filter = e.target.value; this.drawJournal(); });
      $('#jexp').addEventListener('click', () => { this.closed.clear(); this.saveClosed(); this.drawJournal(); });
      $('#jcol').addEventListener('click', () => { this.open.clear(); this.data.groups.forEach((g) => this.closed.add(g.key)); this.saveClosed(); this.drawJournal(); });
      $('#jadd').addEventListener('click', () => this.go('form'));
      $$('[data-recl]').forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, () => api(`journals/classify/${b.dataset.recl}`, { method: 'POST' }), 'ШІ-діловод класифікує документ — оновіть сторінку за хвилину')));
      $('#jr tbody').addEventListener('click', (e) => {
        if (e.target.closest('a')) return;
        const b = e.target.closest('[data-act]');
        if (b) { e.stopPropagation(); this.action(b.dataset.act, +b.dataset.id, b); return; }
        const tr = e.target.closest('tr'); if (!tr) return;
        if (tr.dataset.group) { const g = tr.dataset.group; this.closed.has(g) ? this.closed.delete(g) : this.closed.add(g); this.saveClosed(); this.drawJournal(); }
        else if (tr.dataset.item) { const i = +tr.dataset.item; this.open.has(i) ? this.open.delete(i) : this.open.add(i); this.drawJournal(); }
      });
    },
    links(x) {
      return `${x.paperless_id ? ` <a href="${BASE}documents/${x.paperless_id}/details" target="_blank" rel="noopener" title="Документ в архіві (Paperless-ngx № ${x.paperless_id})"><i class="bi bi-archive"></i></a>` : ''}${x.doc_id ? ` <a href="${BASE}corp/blanky?doc=${x.doc_id}" title="Документ SPILKA"><i class="bi bi-file-earmark-text"></i></a>` : ''}`;
    },
    drawJournal() {
      const tb = $('#jr tbody'); if (!tb) return;
      const n = this.data.columns.length + 1;
      const rows = [];
      for (const g of this.data.groups) {
        const items = g.rows.filter((x) => this.match(x));
        if (!items.length && (this.q || this.filter)) continue;
        const closed = this.closed.has(g.key) && !this.q;
        if (this.data.groups.length > 1 || closed) rows.push(`<tr class="jr-group clickable ${closed ? '' : 'open'}" data-group="${esc(g.key)}"><td colspan="${n}"><b>${esc(g.label)}</b> <span class="muted">· ${g.count} зап.${items.length !== g.rows.length ? ` · показано ${items.length}` : ''}</span></td></tr>`);
        if (closed) continue;
        for (const x of items) {
          const cells = x.cells.map((c, i) => (i === 1 ? `<td class="text-nowrap"><b>${esc(c)}</b>${this.links(x)}</td>`
            : `<td class="${i === 4 && this.kind !== 'int' ? 'jr-sum' : i === 3 && this.kind === 'int' ? 'jr-sum' : ''} ${x.overdue && /Строк/.test(this.data.columns[i]) ? 'neg' : ''}">${esc(c)}</td>`));
          rows.push(`<tr class="jr-item clickable ${x.canceled ? 'jr-off' : ''} ${this.open.has(x.id) ? 'open' : ''}" data-item="${x.id}"><td class="text-center">${x.no ?? '—'}</td>${cells.join('')}</tr>`);
          if (this.open.has(x.id)) rows.push(this.detailRow(x, n));
        }
      }
      tb.innerHTML = rows.join('') || `<tr><td colspan="${n}" class="text-center muted p-3">${this.q || this.filter ? 'Нічого не знайдено' : 'Записів за цей рік ще немає'}</td></tr>`;
      $$('[data-hist]', tb).forEach((el) => this.loadHistory(el));
    },
    detailRow(x, n) {
      const doc = [x.paperless_id ? `<a href="${BASE}documents/${x.paperless_id}/details" target="_blank" rel="noopener"><i class="bi bi-archive"></i> в архіві (Paperless-ngx № ${x.paperless_id})</a>` : '',
        x.doc_id ? `<a href="${BASE}corp/blanky?doc=${x.doc_id}"><i class="bi bi-file-earmark-text"></i> документ SPILKA</a>` : ''].filter(Boolean).join('<br>');
      return `<tr class="jr-detail"><td></td><td colspan="${n - 1}"><div class="row g-2 small">
        <div class="col-md-4"><div class="muted">Журнал</div>${esc(x.journal_label)}${x.kind ? ` · ${esc(x.kind)}` : ''}<div class="muted mt-1">Індекс справи</div>${esc(x.case_index || '—')}</div>
        <div class="col-md-4"><div class="muted">Документ</div>${doc || `<span class="neg">не прив’язано</span>${x.canceled ? '' : ` — <a href="#" data-act="edit" data-id="${x.id}">вказати документ в архіві</a>`}`}</div>
        <div class="col-md-4"><div class="muted">Джерело запису</div>${esc(x.source)}${x.provider && x.provider !== 'none' ? ` <span class="muted">(${esc(x.provider)})</span>` : ''}<div class="muted">${dt(x.created_at)}</div>${x.number_on_document ? `<div class="text-warning">номер на документі: ${esc(x.number_on_document)} (у журналі вже був зайнятий)</div>` : ''}</div>
        <div class="col-12"><div class="muted">Історія змін</div><ul class="mb-1 ps-3" data-hist="${x.id}"><li class="muted">завантаження…</li></ul></div>
        <div class="col-12 d-flex flex-wrap gap-2">
          ${x.canceled ? '' : `<button class="btn btn-sm btn-outline-primary" data-act="edit" data-id="${x.id}"><i class="bi bi-pencil"></i> Редагувати</button>`}
          ${x.canceled ? (this.data.can_restore ? `<button class="btn btn-sm btn-outline-success" data-act="restore" data-id="${x.id}">Відновити запис</button>` : '') : `<button class="btn btn-sm btn-outline-danger ms-auto" data-act="cancel" data-id="${x.id}">Скасувати помилковий запис</button>`}
        </div></div></td></tr>`;
    },
    async loadHistory(el) {
      const L = this.data.labels || {};
      const fv = (v) => (v === null || v === undefined || v === '' ? '—' : /^\d{4}-\d{2}-\d{2}$/.test(String(v)) ? dnum(String(v)) : String(v).replace(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}).*$/, (m, d, t) => `${dnum(d)} ${t}`));
      try {
        const it = await api(`journals/entries/${el.dataset.hist}`);
        el.innerHTML = it.history.map((h) => {
          let ch = {}; try { ch = JSON.parse(h.changes || '{}'); } catch { /* */ }
          const det = h.action === 'edit' || h.action === 'link' ? Object.entries(ch).map(([k, v]) => `${esc(L[k] || k)}: ${esc(fv(v.from))} → ${esc(fv(v.to))}`).join('; ')
            : h.action === 'cancel' && ch.reason ? `причина: ${esc(ch.reason)}` : h.action === 'create' && ch.reg_number ? `№ ${esc(ch.reg_number)}` : '';
          return `<li>${dt(h.ts)} · ${esc(this.who(h.actor))} · ${this.ACT[h.action] || esc(h.action)}${det ? ` — ${det}` : ''}</li>`;
        }).join('') || '<li class="muted">—</li>';
      } catch (e) { el.innerHTML = `<li class="neg">${esc(e.message)}</li>`; }
    },
    async action(kind, id, btn) {
      if (kind === 'edit') return this.go('form', id);
      if (kind === 'restore') return act(btn, () => api(`journals/entries/${id}/restore`, { method: 'POST' }), 'Запис відновлено').then(() => this.render());
      if (kind === 'cancel') {
        const reason = prompt('Скасувати помилковий запис? Номер лишиться в історії й не буде присвоєний іншому документу.\nПричина:', '');
        if (reason === null) return null;
        return act(btn, () => api(`journals/entries/${id}/cancel`, { method: 'POST', body: { reason } }), 'Запис скасовано').then(() => this.render());
      }
      return null;
    },

    // ---------------- заповнення: новий запис або виправлення
    async form(t) {
      const it = this.editId ? await api(`journals/entries/${this.editId}`) : null;
      const kind = it ? (it.direction === 'appeal' ? 'in' : it.direction) : this.kind;
      const d = this.cache[kind] || await this.load(kind);
      const v = (k, def = '') => (it ? (it[k] ?? def) : def);
      const today = new Date().toISOString().slice(0, 10);
      const f = (k, label, { type = 'text', col = 6, ph = '', list = '' } = {}) => `<div class="col-md-${col}"><label class="form-label small mb-0">${label}</label>${type === 'textarea'
        ? `<textarea class="form-control form-control-sm" name="${k}" rows="2" placeholder="${esc(ph)}">${esc(v(k))}</textarea>`
        : `<input type="${type}" class="form-control form-control-sm" name="${k}" value="${esc(type === 'datetime-local' ? (v(k) || '').slice(0, 16) : v(k))}" placeholder="${esc(ph)}" ${list ? `list="${list}"` : ''}>`}</div>`;
      const byKind = {
        in: f('received_at', '2 · Дата та час надходження', { type: 'datetime-local' }) + f('correspondent', '4 · Кореспондент (відправник)')
          + f('corr_date', '5 · Дата документа кореспондента', { type: 'date', col: 3 }) + f('corr_index', '5 · Індекс документа кореспондента', { col: 3, ph: '№ на документі' })
          + `<div class="col-md-3"><label class="form-label small mb-0">7 · Форма</label><select class="form-select form-select-sm" name="form">${['', 'електронна', 'паперова'].map((o) => `<option ${v('form') === o ? 'selected' : ''}>${o}</option>`).join('')}</select></div>`
          + f('kind', 'Вид документа', { col: 3, list: 'jr-kinds-in' }) + f('resolution', '8 · Резолюція', { col: 6 }) + f('executor', '8 · Відповідальний виконавець', { col: 6 })
          + f('deadline', '9 · Строк виконання', { type: 'date', col: 3 }) + f('done', '10 · Відмітка про виконання', { col: 6, ph: 'напр. надано відповідь вих. № 04-12/15' }) + f('done_date', 'Дата виконання', { type: 'date', col: 3 }),
        out: f('correspondent', '4 · Адресат') + f('executor', '6 · Виконавець (підрозділ, посадова особа)') + f('kind', 'Вид документа', { col: 4, list: 'jr-kinds-out' })
          + f('send_form', '7 · Форма та спосіб відправлення', { col: 5, list: 'jr-send' }) + f('sent_date', '8 · Дата відправлення', { type: 'date', col: 3 }) + f('note', '10 · Примітка', { col: 12 }),
        int: f('kind', '4 · Вид документа', { col: 4, list: 'jr-kinds-int' }) + f('executor', '6 · Підрозділ (посадова особа), що склав документ', { col: 8 })
          + f('signed_by', '7 · Ким підписано (затверджено)') + f('addressees', '8 · Кому доведено') + f('deadline', '9 · Строк виконання', { type: 'date', col: 3 }),
      };
      t.innerHTML = `<div class="row mt-3"><div class="col-xl-8">${card(it ? `Запис № ${esc(it.reg_number)} · ${esc(it.journal_label)}` : 'Новий запис журналу', `
        <form id="jform" class="row g-2" autocomplete="off">
          ${it ? '' : `<div class="col-md-4"><label class="form-label small mb-0">Журнал реєстрації</label><select class="form-select form-select-sm" id="jkind">${Object.entries(this.KINDS).map(([k, l]) => `<option value="${k}" ${k === kind ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
          <div class="col-md-8"><label class="form-label small mb-0">Журнал (вид документів, орган)</label><select class="form-select form-select-sm" id="jkey">${d.choices.map((c) => `<option value="${esc(c.key)}" data-case="${esc(c.case)}">${esc(c.label)}</option>`).join('')}</select></div>`}
          ${f('reg_date', `${kind === 'in' ? '' : '2 · '}Дата реєстрації`, { type: 'date', col: 3 }).replace(`value=""`, `value="${today}"`)}
          <div class="col-md-5"><label class="form-label small mb-0">3 · Реєстраційний індекс</label><input class="form-control form-control-sm" id="jnum" value="${esc(it ? it.reg_number : '')}" placeholder="${it ? '' : 'порожньо — наступний номер автоматично'}" ${it && !d.can_renumber ? 'readonly title="Змінює лише Голова"' : ''}></div>
          ${f('case_index', 'Індекс справи', { col: 4, ph: 'за номенклатурою' })}
          ${f('summary', `${kind === 'int' ? '5 · Заголовок до тексту' : `${kind === 'in' ? '6' : '5'} · Короткий зміст документа`} *`, { type: 'textarea', col: 12 })}
          ${byKind[kind]}
          <div class="col-md-4"><label class="form-label small mb-0">Документ в архіві (номер у Paperless-ngx)</label><input class="form-control form-control-sm" name="paperless_id" inputmode="numeric" value="${esc(v('paperless_id'))}" placeholder="напр. 128"></div>
          <div class="col-md-8 small muted align-self-end">${it?.paperless_id ? `<a href="${BASE}documents/${it.paperless_id}/details" target="_blank" rel="noopener"><i class="bi bi-archive"></i> відкрити документ в архіві</a>` : 'Номер видно в адресі документа: …/documents/<b>128</b>/details. ШІ-діловод прив’язує документи сам.'}</div>
          <datalist id="jr-send"><option>електронна, e-mail</option><option>електронна, Strike</option><option>паперова, поштою</option><option>паперова, особисто</option></datalist>
          <datalist id="jr-kinds-in"><option>Вхідний лист</option><option>Звернення</option><option>Скарга</option><option>Заява</option><option>Пропозиція партнерства</option><option>Пропозиція заходу</option><option>Фінансовий документ</option><option>Договір</option><option>Інше вхідне</option></datalist>
          <datalist id="jr-kinds-out"><option>Вихідний лист</option><option>Відповідь на звернення</option><option>Запит</option><option>Інше вихідне</option></datalist>
          <datalist id="jr-kinds-int"><option>Постанова</option><option>Протокол</option><option>Рішення</option><option>Розпорядження</option><option>Службова записка</option><option>Доповідна записка</option><option>Подання</option><option>Пояснювальна записка</option><option>Акт</option></datalist>
          <div class="col-12 d-flex gap-2 mt-2"><button type="submit" class="btn btn-sm btn-primary">${it ? 'Зберегти зміни' : 'Зареєструвати'}</button><button type="button" class="btn btn-sm btn-outline-secondary" id="jback">Назад до журналу</button></div>
        </form>`)}</div>
        <div class="col-xl-4">${card('Підказка', `<ul class="small mb-0"><li>Номери стовпців — як у формі бланка № ${esc(d.blank)} Інструкції.</li><li>Реєстраційний індекс присвоюється автоматично за пунктом 9 Інструкції; документ, зареєстрований раніше, можна внести під його номером.</li><li>Скасований запис лишається в історії, його номер не присвоюється іншому документу (п. 9.11).</li><li>Кожна зміна записується в історію: хто, коли, що змінив.</li></ul>`)}</div></div>`;
      const sel = $('#jkey'); const caseIn = $('[name="case_index"]');
      const setCase = () => { if (sel && caseIn && !caseIn.dataset.touched) caseIn.value = sel.selectedOptions[0]?.dataset.case || ''; };
      caseIn?.addEventListener('input', () => { caseIn.dataset.touched = '1'; });
      sel?.addEventListener('change', setCase); setCase();
      $('#jkind')?.addEventListener('change', (e) => { this.kind = e.target.value; this.render(); });
      $('#jback').addEventListener('click', () => this.go(kind));
      $('#jform').addEventListener('submit', (e) => {
        e.preventDefault();
        const fields = Object.fromEntries($$('#jform [name]').map((i) => [i.name, i.value]));
        const num = $('#jnum').value.trim();
        const btn = e.submitter || $('#jform button[type="submit"]');
        act(btn, async () => {
          const x = it ? await api(`journals/entries/${it.id}`, { method: 'PATCH', body: { fields, reg_number: num !== it.reg_number ? num : '' } })
            : await api(`journals/${kind}/entries`, { method: 'POST', body: { journal: sel.value, fields, manual_number: num } });
          this.open.add(x.id); this.closed.delete(x.journal); this.saveClosed();
          return x;
        }, it ? 'Запис оновлено' : 'Документ зареєстровано').then(() => this.go(kind)).catch(() => {});
      });
    },

    // ---------------- документ: журнал за період бланком № 2/3/4 і Excel
    async doc(t) {
      const y = this.year || String(new Date().getFullYear());
      t.innerHTML = `<div class="row mt-3"><div class="col-xl-7">${card('Журнал за період — документ SPILKA', `
        <p class="small">Створює документ із бланка № 2, 3 чи 4 (форма Інструкції) і заповнює його записами журналу за період. Далі — як із будь-яким документом SPILKA: перевірка, підпис, архів (строк зберігання журналів — 3 роки, п. 18.13 Інструкції).</p>
        <div class="row g-2"><div class="col-md-4"><label class="form-label small mb-0">Журнал</label><select class="form-select form-select-sm" id="dk">${Object.entries(this.KINDS).map(([k, l]) => `<option value="${k}" ${k === this.kind ? 'selected' : ''}>${l} (бланк № ${{ in: 2, out: 3, int: 4 }[k]})</option>`).join('')}</select></div>
          <div class="col-md-4"><label class="form-label small mb-0">З</label><input type="date" class="form-control form-control-sm" id="df" value="${y}-01-01"></div>
          <div class="col-md-4"><label class="form-label small mb-0">По</label><input type="date" class="form-control form-control-sm" id="dt" value="${y === String(new Date().getFullYear()) ? new Date().toISOString().slice(0, 10) : `${y}-12-31`}"></div></div>
        <button class="btn btn-sm btn-primary mt-3" id="dgo"><i class="bi bi-file-earmark-plus"></i> Сформувати документ</button>`)}</div>
        <div class="col-xl-5">${card('Excel', `<p class="small">Журнал за ${esc(y)} рік у формі Інструкції (кожен журнал — окремий аркуш, шапка повторюється на кожній сторінці друку).</p>${Object.entries(this.KINDS).map(([k, l]) => `<a class="btn btn-sm btn-outline-secondary me-1 mb-1" href="${url(`journals/${k}/export.xlsx?year=${encodeURIComponent(y)}`)}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-excel"></i> ${l}</a>`).join('')}`)}</div></div>`;
      $('#dgo').addEventListener('click', (e) => act(e.currentTarget, () => api(`journals/${$('#dk').value}/document`, { method: 'POST', body: { date_from: $('#df').value, date_to: $('#dt').value } }), 'Документ створено')
        .then((r) => navigate(`corp/blanky?doc=${r.doc_id}`)).catch(() => {}));
    },
  };

  // Службові чати profBOT (engine/corp/botchats.py): Голова — у «Налаштування ППОС → Телеграм-бот»,
  // власник права «Чати Телеграм-бота» — на сторінці «Права доступу».
  const BotChats = {
    async render(el) {
      if (!el) return false;
      let v;
      try { v = await api('profbot/chats'); } catch (e) { el.innerHTML = ''; return false; }
      const opts = (cur) => '<option value="">— як у .env бота —</option>' + v.known.map((k) => `<option value="${k.id}" ${String(cur) === String(k.id) ? 'selected' : ''}>${esc(k.title || String(k.id))}${k.present ? '' : ' (бота там немає)'}</option>`).join('');
      const sel = (attr, key, cur) => `<select class="form-select form-select-sm" ${attr}="${esc(key)}">${opts(cur)}</select>`;
      const A = v.assigned || { roles: {}, faculty: {} };
      el.innerHTML = card('<i class="bi bi-telegram"></i> Чати бота (службові групи profBOT)', `
        <div class="small-note mb-2">Бот повідомляє SPILKA про групи, у які його додано. Тут обирається, який чат для чого; «як у .env бота» — значення з налаштувань бота (для профбюро — адмін-чат). Групи немає в списку — додайте в неї бота або надішліть у ній <code>/spilka</code>. Бот застосовує зміни за кілька хвилин і пише в новий чат, що його призначено. В адмін-чат і чати розгляду надходять персональні дані заявників — обирайте лише закриті групи профкому.</div>
        <div class="table-responsive"><table class="table table-sm corp-table align-middle mb-2"><tbody>
          ${Object.entries(v.roles).map(([k, label]) => `<tr><td style="width:45%">${esc(label)}</td><td>${sel('data-bcr', k, A.roles[k] ?? '')}</td></tr>`).join('')}
          ${v.faculties.map((f) => `<tr><td>Розгляд заяв профбюро ${esc(f)}</td><td>${sel('data-bcf', f, A.faculty[f] ?? '')}</td></tr>`).join('')}
        </tbody></table></div>
        ${v.known.length ? '' : '<div class="small muted mb-2">Бот ще не повідомив жодної групи.</div>'}
        <div class="d-flex flex-wrap gap-2 align-items-center"><span class="small muted">${v.set_at ? `Змінено ${esc(dt(v.set_at))} · ${esc(v.set_by || '')}` : 'Ще не призначено — діють значення з .env бота'}${v.reported_at ? ` · бот звітував ${esc(dt(v.reported_at))}` : ''}</span>
          <span class="corp-spacer"></span><button class="btn btn-sm btn-primary" id="bch-save">Зберегти чати</button></div>`);
      $('#bch-save', el).addEventListener('click', (e) => {
        const roles = {}; const faculty = {};
        $$('[data-bcr]', el).forEach((x) => { roles[x.dataset.bcr] = x.value || null; });
        $$('[data-bcf]', el).forEach((x) => { faculty[x.dataset.bcf] = x.value || null; });
        act(e.currentTarget, () => api('profbot/chats', { method: 'PUT', body: { roles, faculty } }), 'Чати збережено — бот застосує їх за кілька хвилин').then(() => this.render(el));
      });
      return true;
    },
  };

  const Rights = {
    app: '',
    async render(el = root) {
      const r = await api('rights');
      const dir = r.is_director;
      const apps = ['', ...r.apps];
      const items = r.items.filter((i) => !this.app || i.app === this.app);
      const on = items.filter((i) => !i.disabled);
      const off = items.filter((i) => i.disabled);
      const MODE = { transfer: 'передано', add: 'надано', remove: 'знято' };
      const who = (h, i) => `<span class="corp-chip" title="${esc(h.source || '')}">${esc(h.name || h.holder.replace(/^tg:/, 'Telegram ID '))}${h.name ? ` <span class="muted">${esc(h.holder.replace(/^tg:/, 'TG '))}</span>` : ''}${h.source ? ` <span class="muted small">· ${esc(h.source)}</span>` : ''}${(dir || h.holder === r.me) && !i.disabled ? ` <button type="button" class="corp-chip-x" data-rrm="${esc(i.key)}" data-holder="${esc(h.holder)}" title="${h.holder === r.me && !dir ? 'Відмовитися від цього права' : 'Зняти право з цієї особи'}">×</button>` : ''}</span>`;
      const activeGrants = (i) => i.grants.filter((g) => g.active).length;
      const row = (i) => `<tr>
          <td><b>${esc(i.title)}</b><div class="small muted">${esc(i.app)} · ${esc(i.desc)}</div><div class="small muted">За замовчуванням: ${esc(i.default)}</div></td>
          <td class="small">${i.holders.map((h) => who(h, i)).join(' ') || '<span class="muted">лише Голова</span>'}</td>
          <td class="text-end text-nowrap">${i.can_grant ? `<button class="btn btn-sm btn-outline-primary" data-rg="${esc(i.key)}" data-mode="transfer" title="Передати іншій особі (у попереднього власника право забирається)"><i class="bi bi-arrow-left-right"></i> Передати</button>
            <button class="btn btn-sm btn-outline-secondary" data-rg="${esc(i.key)}" data-mode="add" title="Надати ще одній особі (обидва мають право)"><i class="bi bi-person-plus"></i> Надати</button>` : ''}
            ${dir ? `${activeGrants(i) ? `<button class="btn btn-sm btn-outline-secondary" data-rst="reset" data-key="${esc(i.key)}" title="Скинути до власників за замовчуванням (скасувати всі передачі, надання й зняття)"><i class="bi bi-arrow-counterclockwise"></i></button>` : ''}
            <button class="btn btn-sm btn-outline-danger" data-rst="disable" data-key="${esc(i.key)}" title="Вимкнути право: ним користуватиметься лише Голова (напр. підрозділу вже немає)"><i class="bi bi-slash-circle"></i></button>` : ''}</td></tr>`;
      const offRow = (i) => `<tr><td><b>${esc(i.title)}</b><div class="small muted">${esc(i.app)} · ${esc(i.desc)}</div></td>
          <td class="small">вимкнено${i.disabled_info?.at ? ` ${esc(dt(i.disabled_info.at))}` : ''}${i.disabled_info?.note ? `<div class="muted">${esc(i.disabled_info.note)}</div>` : ''}</td>
          <td class="text-end text-nowrap"><button class="btn btn-sm btn-outline-success" data-rst="enable" data-key="${esc(i.key)}"><i class="bi bi-check2-circle"></i> Увімкнути</button></td></tr>`;
      const grants = items.flatMap((i) => i.grants.map((g) => ({ ...g, title: i.title })));
      const grow = (g) => `<tr class="${g.active ? '' : 'muted'}"><td class="small">${esc(g.title)}</td><td class="small">${MODE[g.mode] || esc(g.mode)}: <b>${esc(g.holder_name || g.holder.replace(/^tg:/, 'TG '))}</b>${g.from_holder ? ` <span class="muted">(від ${esc(g.from_holder)})</span>` : ''}${g.note ? `<div class="muted">${esc(g.note)}</div>` : ''}</td>
          <td class="small text-nowrap">${esc(dt(g.created_at))}<div class="muted">${esc(g.created_by || '')}</div></td><td class="small text-nowrap">${g.mode === 'remove' ? '—' : g.until ? `до ${dnum(g.until)}` : 'безстроково'}${g.revoked_at ? `<div>скасовано ${esc(dt(g.revoked_at))}</div>` : ''}</td>
          <td class="text-end">${g.active ? `<button class="btn btn-sm btn-outline-danger" data-rv="${g.id}" title="${g.mode === 'remove' ? 'Повернути право' : 'Скасувати надання'}">×</button>` : ''}</td></tr>`;
      el.innerHTML = `
        <div class="small-note mb-2">${dir ? 'Голова має всі права завжди (закріплено), у VNESOK закріплені також права Головного бухгалтера. Решту прав, прив’язаних до посад, можна <b>передати</b> (у попереднього власника право забирається), <b>надати</b> ще одній особі — за потреби до певної дати — або <b>зняти</b> з будь-кого, зокрема з власника за замовчуванням (× біля імені). Право, яке більше не потрібне, можна <b>вимкнути</b> (<i class="bi bi-slash-circle"></i>) — тоді ним користується лише Голова — і <b>скинути</b> до початкового стану (<i class="bi bi-arrow-counterclockwise"></i>). Права підрозділу, якого вже немає, можна вимкнути тут або прибрати сам підрозділ у <a href="corp/nalashtuvannia?tab=units">«Налаштування ППОС → Підрозділи та скриньки»</a> — тоді зникне і його простір у Strike. Усе — в журналі дій; зміни діють одразу в SPILKA, за кілька хвилин — у Strike і Телеграм-боті, протягом години — у VNESOK.' : 'Тут — права, які ви маєте за посадою або які вам передали. Ви можете передати своє право іншій особі (тоді ви його втрачаєте), надати ще комусь або відмовитися від нього (× біля свого імені). Голова бачить і змінює всі права.'}</div>
        ${dir ? `<div class="corp-toolbar mb-2"><select class="form-select form-select-sm" style="max-width:220px" id="rt-app">${apps.map((a) => `<option value="${esc(a)}" ${this.app === a ? 'selected' : ''}>${a ? esc(a) : 'Усі програми'}</option>`).join('')}</select></div>` : ''}
        ${card(dir ? 'Права' : 'Мої права', on.length ? `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Право</th><th>Власники</th><th></th></tr></thead><tbody>${on.map(row).join('')}</tbody></table></div>` : '<div class="muted small">Немає прав, які можна передати.</div>')}
        ${off.length ? card(`<i class="bi bi-slash-circle"></i> Вимкнені права (${off.length})`, `<div class="small-note mb-2">Ними користується лише Голова; власники за замовчуванням, передачі й надання не діють.</div><div class="table-responsive"><table class="table table-sm corp-table align-middle mb-0"><tbody>${off.map(offRow).join('')}</tbody></table></div>`) : ''}
        ${grants.length ? card(dir ? 'Передачі, надання й зняття' : 'Мої передачі й надання', `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Право</th><th>Кому</th><th>Коли</th><th>Строк</th><th></th></tr></thead><tbody>${grants.sort((a, b) => b.id - a.id).map(grow).join('')}</tbody></table></div>`) : ''}
        ${dir && r.wiki ? card('<i class="bi bi-pencil-square"></i> Паролі редакторів вікі', `<div class="small-note mb-2">Логін — e-mail власника права «Редагування сторінок вікі». Пароль задає Голова; бот Strike надсилає його отримувачу в особисті повідомлення (у базі зберігається лише геш). Пароль перестає діяти, щойно право передано.${r.wiki_url ? ` Вікі: <a href="${esc(r.wiki_url)}" target="_blank" rel="noopener">${esc(r.wiki_url)}</a>.` : ''}</div>
          <div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Редактор</th><th>Пароль</th><th></th></tr></thead><tbody>${r.wiki.map((w) => `<tr><td><b>${esc(w.name || w.email)}</b><div class="small muted">${esc(w.email)} · ${esc(w.source)}</div></td><td class="small">${w.password_set_at ? `задано ${esc(dt(w.password_set_at))}` : '<span class="muted">не задано</span>'}</td>
            <td class="text-end text-nowrap"><button class="btn btn-sm btn-outline-primary" data-wpw="${esc(w.email)}"><i class="bi bi-key"></i> ${w.password_set_at ? 'Новий пароль' : 'Задати пароль'}</button>${w.password_set_at ? ` <button class="btn btn-sm btn-outline-danger" data-wpx="${esc(w.email)}" title="Скасувати пароль">×</button>` : ''}</td></tr>`).join('')}</tbody></table></div>`) : ''}
        ${dir ? '' : '<div id="rt-botchats"></div>'}
        <datalist id="rt-people">${(r.officials || []).map((o) => `<option value="${esc(o.email)}">${esc(o.name)}${o.positions?.length ? ` — ${esc(o.positions[0])}` : ''}</option>`).join('')}</datalist>`;
      if (!dir) BotChats.render($('#rt-botchats', el));
      $('#rt-app', el)?.addEventListener('change', (e) => { this.app = e.target.value; this.render(el); });
      $$('[data-rg]', el).forEach((b) => b.addEventListener('click', () => this.grantModal(r, r.items.find((i) => i.key === b.dataset.rg), b.dataset.mode, el)));
      $$('[data-rv]', el).forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, () => api(`rights/${b.dataset.rv}/revoke`, { method: 'POST' }), 'Скасовано').then(() => this.render(el))));
      $$('[data-rrm]', el).forEach((b) => b.addEventListener('click', (e) => {
        const item = r.items.find((i) => i.key === b.dataset.rrm); const self = b.dataset.holder === r.me;
        if (!confirm(self ? `Відмовитися від права «${item.title}»?` : `Зняти право «${item.title}» з ${b.dataset.holder.replace(/^tg:/, 'Telegram ID ')}?\nПовернути можна в таблиці «Передачі, надання й зняття».`)) return;
        act(e.currentTarget, () => api('rights/grant', { method: 'POST', body: { key: item.key, mode: 'remove', holder: b.dataset.holder } }), self ? 'Ви відмовилися від права' : 'Право знято').then(() => this.render(el));
      }));
      $$('[data-rst]', el).forEach((b) => b.addEventListener('click', (e) => {
        const item = r.items.find((i) => i.key === b.dataset.key); const action = b.dataset.rst;
        let note = '';
        if (action === 'disable') { note = prompt(`Вимкнути право «${item.title}»? Ним користуватиметься лише Голова.\nПричина (необов’язково):`, ''); if (note === null) return; }
        if (action === 'reset' && !confirm(`Скинути «${item.title}» до власників за замовчуванням? Усі чинні передачі, надання й зняття буде скасовано.`)) return;
        act(e.currentTarget, () => api('rights/state', { method: 'POST', body: { key: item.key, action, note } }), { disable: 'Право вимкнено', enable: 'Право ввімкнено', reset: 'Право скинуто до початкового стану' }[action]).then(() => this.render(el));
      }));
      $$('[data-wpw]', el).forEach((b) => b.addEventListener('click', () => this.passwordModal(b.dataset.wpw, el)));
      $$('[data-wpx]', el).forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, () => api(`rights/wiki-password/${encodeURIComponent(b.dataset.wpx)}`, { method: 'DELETE' }), 'Пароль скасовано').then(() => this.render(el))));
    },
    grantModal(r, item, mode, el) {
      const tg = item.holder_type === 'tg';
      const own = item.holders.filter((h) => r.is_director || h.holder === r.me);
      modal(`${mode === 'transfer' ? 'Передати' : 'Надати'}: ${item.title}`, `<p class="small">${mode === 'transfer' ? 'Право перейде до отримувача, у попереднього власника — забирається.' : 'Отримувач матиме право разом із чинними власниками.'}</p>
        ${mode === 'transfer' ? `<label class="form-label small mb-0">У кого забрати</label><select class="form-select form-select-sm mb-2" id="rg-from">${own.map((h) => `<option value="${esc(h.holder)}">${esc(h.name || h.holder)} (${esc(h.holder.replace(/^tg:/, 'TG '))})</option>`).join('')}</select>` : ''}
        <label class="form-label small mb-0">${tg ? 'Telegram ID отримувача (число; можна дізнатися в @userinfobot)' : 'E-mail отримувача'}</label>
        <input class="form-control form-control-sm mb-2" id="rg-to" ${tg ? 'inputmode="numeric" placeholder="123456789"' : 'list="rt-people" placeholder="адреса@pposoneu.org"'}>
        <div class="row g-2"><div class="col-md-7"><label class="form-label small mb-0">Ім’я (для журналу)</label><input class="form-control form-control-sm" id="rg-name"></div>
        <div class="col-md-5"><label class="form-label small mb-0">Діє до (необов’язково)</label><input type="date" class="form-control form-control-sm" id="rg-until"></div></div>
        <label class="form-label small mb-0 mt-2">Підстава / примітка</label><input class="form-control form-control-sm" id="rg-note" maxlength="300" placeholder="напр. відпустка голови КМК / рішення профкому">`,
      [{ label: 'Скасувати' }, { label: mode === 'transfer' ? 'Передати' : 'Надати', cls: 'btn-primary', onClick: async (m) => {
        await api('rights/grant', { method: 'POST', body: { key: item.key, mode, holder: m.querySelector('#rg-to').value, holder_name: m.querySelector('#rg-name').value,
          from_holder: m.querySelector('#rg-from')?.value || '', until: m.querySelector('#rg-until').value, note: m.querySelector('#rg-note').value } });
        toast(mode === 'transfer' ? 'Право передано' : 'Право надано'); this.render(el);
      } }]);
    },
    passwordModal(email, el) {
      const gen = () => { const a = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_!@#%'; const b = new Uint32Array(16); crypto.getRandomValues(b); return Array.from(b, (x) => a[x % a.length]).join(''); };
      const mw = modal('Пароль редактора вікі', `<p class="small">Логін: <b>${esc(email)}</b>. Бот Strike надішле пароль отримувачу в особисті повідомлення.</p>
        <div class="input-group input-group-sm"><input class="form-control" id="wp-pw" autocomplete="new-password" minlength="10" placeholder="щонайменше 10 символів"><button class="btn btn-outline-secondary" type="button" id="wp-gen" title="Згенерувати">🎲</button></div>`,
      [{ label: 'Скасувати' }, { label: 'Зберегти й надіслати', cls: 'btn-primary', onClick: async (m) => {
        const res = await api('rights/wiki-password', { method: 'PUT', body: { email, password: m.querySelector('#wp-pw').value } });
        toast(res.delivered?.ok ? 'Пароль задано й надіслано в Strike' : `Пароль задано. ${res.delivered?.error || ''}`, res.delivered?.ok ? 'ok' : 'info');
        this.render(el);
      } }]);
      const i = mw.querySelector('#wp-pw'); mw.querySelector('#wp-gen')?.addEventListener('click', () => { i.value = gen(); });
    },
  };

  const Members = {
    q: '', faculty: '', status: '', tab: 'list',
    async render() {
      if (!isStaff()) { root.innerHTML = '<div class="alert alert-warning">Реєстр членів доступний лише Голові та членам профкому.</div>'; return; }
      const tabs = [['list', 'Реєстр'], ['apps', 'Заяви на вступ'], ['import', 'Імпорт архіву'], ['security', 'Захист даних']];
      root.innerHTML = `<ul class="nav nav-tabs corp-tabs">${tabs.map(([k, l]) => `<li class="nav-item"><a class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul><div id="mb-tab"></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', () => { this.tab = a.dataset.tab; this.render(); }));
      if (this.tab === 'import') return this.renderImport();
      if (this.tab === 'security') return this.renderSecurity();
      if (this.tab === 'apps') return this.renderApps();
      return this.renderList();
    },
    async renderList() {
      const r = this.r = await api(`members?${new URLSearchParams({ q: this.q, faculty: this.faculty, status: this.status })}`);
      const st = r.stats; const dir = r.can_manage;
      const facs = Object.entries(st.by_faculty || {}).map(([f, v]) => `<span class="badge text-bg-light border me-1">${esc(f)}: ${v.member || 0}${v.applied ? ` <span class="text-warning">+${v.applied}</span>` : ''}</span>`).join('');
      const docLink = (m, d) => d.id
        ? `<a href="${BASE}documents/${d.id}/details" target="_blank" title="${esc(d.title || '')}">${d.restricted ? '<i class="bi bi-lock"></i> ' : ''}${esc(d.kind)}</a>`
        : (dir ? `<a href="${url(`members/${m.id}/file?${new URLSearchParams({ batch: d.batch, file: d.file })}`)}" title="${esc(d.title || '')}"><i class="bi bi-patch-check"></i> ${esc(d.kind)}</a>` : `<span class="muted"><i class="bi bi-lock"></i> ${esc(d.kind)}</span>`);
      const tr = (m) => `<tr data-id="${m.id}">
          <td><b>${esc(m.name)}</b>${m.dup ? ' <span class="badge text-bg-warning" title="Такі самі прізвище та ім’я є в іншому записі (інший факультет) — перевірте, чи це не дублікат">дублікат?</span>' : ''}</td>
          <td class="small">${esc(m.faculty || '—')}</td><td class="small">${esc(m.grp || '—')}</td>
          <td>${badge(ST_CLS[m.status] || 'draft', m.status_label)}</td>
          <td class="small text-nowrap">${m.applied_at ? dnum(m.applied_at.slice(0, 10)) : '—'}</td>
          <td class="small text-nowrap">${[m.phone && `<i class="bi bi-telephone"></i> ${esc(m.phone)}`, m.email && `<i class="bi bi-envelope"></i> ${esc(m.email)}`, m.tg && `<i class="bi bi-telegram"></i> ${esc(m.tg)}`].filter(Boolean).join('<br>') || '<span class="muted">—</span>'}</td>
          <td class="small">${m.docs.map((d) => docLink(m, d)).join('<br>') || '<span class="muted">—</span>'}</td>
          <td class="text-end text-nowrap">${m.has_phone || m.has_email || m.has_tg ? `<button class="btn btn-sm btn-outline-secondary" data-reveal="${m.id}" title="Показати контакти (перегляд записується в журнал)"><i class="bi bi-eye"></i></button>` : ''}
            <button class="btn btn-sm btn-outline-secondary" data-edit="${m.id}" title="Змінити">✎</button></td></tr>`;
      const li = st.last_import;
      $('#mb-tab').innerHTML = `
        <div class="corp-toolbar mt-3">
          <input class="form-control form-control-sm" style="max-width:260px" id="mb-q" placeholder="Пошук: прізвище, ім’я, група" value="${esc(this.q)}">
          <select class="form-select form-select-sm" style="max-width:150px" id="mb-f"><option value="">Усі факультети</option>${r.faculties.map((f) => `<option ${this.faculty === f ? 'selected' : ''}>${esc(f)}</option>`).join('')}</select>
          <select class="form-select form-select-sm" style="max-width:190px" id="mb-s"><option value="">Усі статуси</option>${Object.entries(st.statuses).map(([k, l]) => `<option value="${k}" ${this.status === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
          <span class="corp-spacer"></span>
          <button class="btn btn-sm btn-outline-primary" id="mb-add"><i class="bi bi-person-plus"></i> Додати</button>
          ${dir ? `<button class="btn btn-sm btn-outline-secondary" id="mb-imp"><i class="bi bi-file-earmark-arrow-up"></i> Імпорт з Excel</button>
            <a class="btn btn-sm btn-outline-secondary" href="${url('members/export')}"><i class="bi bi-file-earmark-excel"></i> Експорт</a>` : ''}
        </div>
        <div class="small-note mb-2">Членів Профспілки: <b>${st.members}</b> із ${st.total} записів ${facs}${st.duplicates ? ` · <span class="text-warning">можливих дублікатів: ${st.duplicates}</span>` : ''}
          ${li ? ` · останній імпорт: ${dt(li.at)} (${esc(li.source)}) — нових ${li.created}, оновлено ${li.updated}` : ''}.
          Контакти замасковано; кнопка <i class="bi bi-eye"></i> показує їх і записує перегляд у журнал. Персональні дані зберігаються лише зашифрованими (AES-256-GCM).</div>
        <div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Прізвище, ім’я, по батькові</th><th>Факультет</th><th>Група</th><th>Статус</th><th>Заява</th><th>Контакти</th><th>Документи</th><th></th></tr></thead>
        <tbody>${r.members.map(tr).join('') || '<tr><td colspan="8" class="muted">Записів не знайдено</td></tr>'}</tbody></table></div>`;
      let tmr;
      $('#mb-q').addEventListener('input', (e) => { clearTimeout(tmr); tmr = setTimeout(() => { this.q = e.target.value; this.renderList().then(() => { const q = $('#mb-q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }); }, 350); });
      $('#mb-f').addEventListener('change', (e) => { this.faculty = e.target.value; this.renderList(); });
      $('#mb-s').addEventListener('change', (e) => { this.status = e.target.value; this.renderList(); });
      $('#mb-add').addEventListener('click', () => this.editModal(null));
      $('#mb-imp')?.addEventListener('click', () => this.importModal());
      $$('[data-edit]').forEach((b) => b.addEventListener('click', () => this.editModal(+b.dataset.edit)));
      $$('[data-reveal]').forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const m = await api(`members/${b.dataset.reveal}/reveal`, { method: 'POST', body: { reason: '' } });
        const cell = b.closest('tr').children[5];
        cell.innerHTML = [m.phone && `<i class="bi bi-telephone"></i> <a href="tel:${esc(m.phone)}">${esc(m.phone)}</a>`, m.email && `<i class="bi bi-envelope"></i> <a href="mailto:${esc(m.email)}">${esc(m.email)}</a>`, m.tg && `<i class="bi bi-telegram"></i> ${esc(m.tg)}`].filter(Boolean).join('<br>');
        b.remove();
      })));
    },
    async editModal(id) {
      const m = id ? await api(`members/${id}/reveal`, { method: 'POST', body: { reason: 'редагування' } }) : { status: 'applied' };
      const dir = this.r?.can_manage;
      const f = (k, l, type = 'text', extra = '') => `<div class="col-md-6"><label class="form-label small mb-0">${l}</label><input class="form-control form-control-sm" data-f="${k}" type="${type}" value="${esc(m[k] || '')}" ${extra}></div>`;
      const html = `<div class="row g-2">
        ${f('name', 'Прізвище, ім’я, по батькові')}
        <div class="col-md-3"><label class="form-label small mb-0">Факультет</label><select class="form-select form-select-sm" data-f="faculty"><option value=""></option>${(this.r?.faculties || []).map((x) => `<option ${m.faculty === x ? 'selected' : ''}>${esc(x)}</option>`).join('')}</select></div>
        <div class="col-md-3"><label class="form-label small mb-0">Група</label><input class="form-control form-control-sm" data-f="grp" value="${esc(m.grp || '')}"></div>
        <div class="col-md-4"><label class="form-label small mb-0">Статус</label><select class="form-select form-select-sm" data-f="status">${Object.entries(this.r?.stats?.statuses || {}).map(([k, l]) => `<option value="${k}" ${m.status === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></div>
        <div class="col-md-4"><label class="form-label small mb-0">Контракт / бюджет</label><input class="form-control form-control-sm" data-f="funding" value="${esc(m.funding || '')}" list="dl-fund"><datalist id="dl-fund"><option>Контракт</option><option>Бюджет</option></datalist></div>
        <div class="col-md-4"><label class="form-label small mb-0">Форма навчання</label><input class="form-control form-control-sm" data-f="study_form" value="${esc(m.study_form || '')}" list="dl-form"><datalist id="dl-form"><option>Очна</option><option>Заочна</option></datalist></div>
        ${f('phone', 'Телефон', 'tel')}${f('email', 'E-mail', 'email')}${f('tg', 'Telegram ID')}
        ${f('applied_at', 'Дата заяви', 'text', 'placeholder="РРРР-ММ-ДД"')}
        <div class="col-12"><label class="form-label small mb-0">Примітка (зашифрована)</label><textarea class="form-control form-control-sm" data-f="note" rows="2">${esc(m.note || '')}</textarea></div>
        ${m.links?.length ? `<div class="col-12 small-note">Посилання з реєстру: ${m.links.map((l) => `<a href="${esc(l)}" target="_blank" rel="noopener">${esc(l.slice(0, 48))}…</a>`).join(' · ')}</div>` : ''}
      </div>${id ? '' : ''}`;
      const buttons = [{ label: 'Скасувати' }];
      if (id && dir) buttons.push({ label: 'Журнал', onClick: async () => { await this.eventsModal(id); return true; } });
      if (id && dir) buttons.push({ label: 'Видалити', cls: 'btn-outline-danger', onClick: async () => { if (!confirm('Видалити запис з реєстру назавжди? Для вибулих краще змінити статус на «Вибув(-ла)».')) return true; await api(`members/${id}`, { method: 'DELETE' }); toast('Запис видалено'); this.renderList(); } });
      buttons.push({ label: id ? 'Зберегти' : 'Додати', cls: 'btn-primary', onClick: async (mm) => {
        const body = {}; mm.querySelectorAll('[data-f]').forEach((el) => { const v = el.value.trim(); if (v !== (m[el.dataset.f] || '')) body[el.dataset.f] = v; });
        if (id) { const r = await api(`members/${id}`, { method: 'PATCH', body }); toast(r.changed.length ? 'Збережено' : 'Змін немає'); } else { await api('members', { method: 'POST', body }); toast('Додано до реєстру'); }
        this.renderList();
      } });
      modal(id ? 'Член Профспілки' : 'Новий запис реєстру', html, buttons, { wide: true });
    },
    // заяви на вступ із profBOT: перевірка ШІ-агентом → реєстрація → профком/профбюро в Strike → рішення з протоколу
    appsFilter: 'open',
    async renderApps() {
      const r = await api(`applications?${new URLSearchParams({ status: this.appsFilter })}`);
      const A_CLS = { checking: 'draft', needs_fix: 'void', registered: 'signing', delegated: 'signing', considered: 'signing', needs_decision: 'partially_signed', approved: 'signed', rejected: 'void', superseded: 'draft' };
      const OPEN = ['registered', 'delegated', 'considered', 'needs_decision'];
      const TG = r.review?.channel === 'telegram';   // екстрений режим: розгляд у Telegram-групі замість Strike
      const filters = [['open', 'У роботі'], ['', 'Усі'], ...Object.entries(r.statuses)];
      const btns = (a) => [
        r.can_decide && OPEN.includes(a.status) ? `<button class="btn btn-sm btn-outline-primary" data-adecide="${a.id}" title="Внести рішення засідання вручну">Рішення</button>` : '',
        !TG && r.strike && ['registered', 'delegated'].includes(a.status) && !a.posted ? `<button class="btn btn-sm btn-outline-secondary" data-apost="${a.id}" title="Надіслати питання в групу Strike ще раз"><i class="bi bi-send"></i></button>` : '',
        r.can_decide && ['needs_fix', 'needs_decision'].includes(a.status) && !a.doc_id ? `<button class="btn btn-sm btn-outline-secondary" data-arecheck="${a.id}" title="Перевірити ще раз"><i class="bi bi-arrow-repeat"></i></button>` : '',
      ].join(' ');
      const files = (a) => a.files.map((f) => (r.can_decide ? `<a href="${url(`applications/${a.id}/files/${f.id}`)}" title="${esc(f.filename)}"><i class="bi bi-file-earmark-lock"></i> ${esc(f.kind)}</a>` : `<span class="muted" title="Файли заявника — лише Голові"><i class="bi bi-lock"></i> ${esc(f.kind)}</span>`)).join('<br>');
      const REV = ['registered', 'delegated', 'needs_decision'];
      const postNote = (a) => {
        if (TG && REV.includes(a.status) && a.reg_number) return a.tg_posted ? '<div class="small muted"><i class="bi bi-telegram"></i> надіслано в Telegram-групу</div>' : '<div class="small text-warning"><i class="bi bi-telegram"></i> чекає на profBOT (Telegram-група)</div>';
        return !TG && ['registered', 'delegated'].includes(a.status) && !a.posted ? '<div class="small text-warning">ще не надіслано в Strike</div>' : '';
      };
      const rv = r.review || {};
      const modeNote = rv.changed_at ? ` Перемкнено ${dt(rv.changed_at)}${rv.changed_by ? ` (${esc(rv.changed_by)})` : ''}${rv.reason ? `: ${esc(rv.reason)}` : ''}.` : '';
      const modeBox = TG
        ? `<div class="alert alert-warning small py-2 d-flex align-items-start gap-2 mb-2"><i class="bi bi-exclamation-triangle-fill mt-1"></i><div class="flex-grow-1"><b>Екстрений режим: заяви розглядає Telegram-група.</b> Після перевірки та реєстрації profBOT надсилає заяву з файлами в Telegram-групу розгляду заяв (як раніше) з кнопками «Прийняти» / «Повернути на доопрацювання». У Strike заяви не надсилаються.${modeNote}</div>${r.can_decide ? '<button class="btn btn-sm btn-outline-dark text-nowrap" id="ap-mode" data-to="strike"><i class="bi bi-arrow-return-left"></i> Повернути Strike</button>' : ''}</div>`
        : `<div class="small muted d-flex align-items-center gap-2 mb-2"><span><i class="bi bi-diagram-3"></i> Розгляд заяв: <b>Strike</b> (звичайний режим).${modeNote}</span>${r.can_decide ? '<span class="corp-spacer"></span><button class="btn btn-sm btn-outline-warning text-nowrap" id="ap-mode" data-to="telegram"><i class="bi bi-telegram"></i> Екстрений режим: Telegram-група</button>' : ''}</div>`;
      const tr = (a) => `<tr>
          <td><b>${esc(a.name || '—')}</b><div class="small muted">${esc([a.faculty, a.group && `гр. ${a.group}`].filter(Boolean).join(', '))}</div><div class="small muted">подано ${dt(a.created_at)}</div></td>
          <td class="small text-nowrap">${a.reg_number ? `№ ${esc(a.reg_number)}<br>${dnum(a.reg_date)}` : '—'}${a.doc_id ? `<br><a href="#" data-adoc="${a.doc_id}">картка заяви</a>` : ''}</td>
          <td>${badge(A_CLS[a.status] || 'draft', a.status_label)}${postNote(a)}${a.error ? `<div class="small neg">${esc(a.error)}</div>` : ''}${a.decided_by ? `<div class="small muted">${esc(a.decided_by)}</div>` : ''}</td>
          <td class="small">${a.check.map((l) => `<div>${esc(l)}</div>`).join('') || '<span class="muted">—</span>'}</td>
          <td class="small">${files(a) || '—'}</td>
          <td class="text-end text-nowrap">${btns(a)}</td></tr>`;
      $('#mb-tab').innerHTML = `
        <div class="corp-toolbar mt-3">
          <select class="form-select form-select-sm" style="max-width:260px" id="ap-f">${filters.map(([k, l]) => `<option value="${esc(k)}" ${this.appsFilter === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
          <span class="corp-spacer"></span><button class="btn btn-sm btn-outline-secondary" id="ap-refresh"><i class="bi bi-arrow-clockwise"></i></button>
        </div>
        ${modeBox}
        <div class="small-note mb-2">Заяви, які вступники подали в Телеграм-боті. ШІ-агент SPILKA перевіряє електронний підпис (КЕП) і збіг ПІБ з реєстром, реєструє заяву й надсилає питання в групу профкому в Strike (в екстреному режимі — profBOT надсилає її в Telegram-групу розгляду заяв). Профком включає його до порядку денного або передає профбюро факультету; рішення з підписаного протоколу потрапляє у «Відмітку про реєстрацію» заяви та в реєстр. Остаточна криптографічна перевірка підпису — <a href="https://czo.gov.ua/verify" target="_blank" rel="noopener">czo.gov.ua/verify</a>.</div>
        <div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Заявник</th><th>Реєстрація</th><th>Стан</th><th>Перевірка</th><th>Файли</th><th></th></tr></thead>
        <tbody>${r.items.map(tr).join('') || '<tr><td colspan="6" class="muted">Заяв немає</td></tr>'}</tbody></table></div>`;
      $('#ap-f').addEventListener('change', (e) => { this.appsFilter = e.target.value; this.renderApps(); });
      $('#ap-refresh').addEventListener('click', () => this.renderApps());
      $('#ap-mode')?.addEventListener('click', (e) => {
        const to = e.currentTarget.dataset.to;
        const html = to === 'telegram'
          ? `<p class="small">Нові заяви після перевірки й реєстрації не підуть у Strike: profBOT надсилатиме їх у Telegram-групу розгляду заяв (група профбюро факультету або адмін-група бота) з кнопками «✅ Прийняти» / «❌ Повернути на доопрацювання» — так, як це працювало до Strike. Рішення з групи одразу змінює статус у реєстрі; заява й файли йдуть в архів.</p><p class="small mb-1">Зареєстровані заяви, які ще не розглянуто, теж буде надіслано в групу.</p>`
          : `<p class="small">Заяви знову розглядатиме профком у Strike. Зареєстровані заяви, які ще не розглянуто в Telegram-групі, буде надіслано в групу профкому в Strike; кнопки в Telegram-групі для них перестануть діяти.</p>`;
        modal(to === 'telegram' ? 'Увімкнути екстрений режим?' : 'Повернути розгляд у Strike?', `${html}<label class="form-label small mb-0">Причина (піде в журнал)</label><input class="form-control form-control-sm" id="am-r" maxlength="300" placeholder="${to === 'telegram' ? 'напр. Strike ще не впроваджено / сервер недоступний' : 'напр. Strike відновлено'}">`,
          [{ label: 'Скасувати' }, { label: to === 'telegram' ? 'Увімкнути' : 'Повернути Strike', cls: to === 'telegram' ? 'btn-warning' : 'btn-primary', onClick: async (m) => {
            await api('applications/review-mode', { method: 'PUT', body: { channel: to, reason: m.querySelector('#am-r').value } });
            toast(to === 'telegram' ? 'Екстрений режим увімкнено: заяви — у Telegram-групу' : 'Розгляд заяв — знову в Strike'); this.renderApps();
          } }]);
      });
      $$('[data-adoc]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); openDoc(+a.dataset.adoc); }));
      $$('[data-apost]').forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, () => api(`applications/${b.dataset.apost}/post`, { method: 'POST' }), 'Надіслано в Strike').then(() => this.renderApps())));
      $$('[data-arecheck]').forEach((b) => b.addEventListener('click', (e) => act(e.currentTarget, () => api(`applications/${b.dataset.arecheck}/recheck`, { method: 'POST' }), 'Перевірка триває').then(() => setTimeout(() => this.renderApps(), 2500))));
      $$('[data-adecide]').forEach((b) => b.addEventListener('click', () => {
        const a = r.items.find((x) => x.id === +b.dataset.adecide);
        modal('Рішення щодо заяви', `<p class="small">${esc(a.name)} — заява № ${esc(a.reg_number || '—')}. Рішення буде внесено у «Відмітку про реєстрацію» заяви, статус у реєстрі зміниться, заява й файли підуть в архів.</p>
          <div class="row g-2"><div class="col-md-4"><label class="form-label small mb-0">Рішення</label><select class="form-select form-select-sm" id="ad-d"><option value="approved">Прийняти до Профспілки</option><option value="rejected">Відмовити</option></select></div>
          <div class="col-md-4"><label class="form-label small mb-0">№ протоколу</label><input class="form-control form-control-sm" id="ad-n" placeholder="напр. 16"></div>
          <div class="col-md-4"><label class="form-label small mb-0">Дата протоколу</label><input class="form-control form-control-sm" id="ad-t" type="date"></div></div>`,
        [{ label: 'Скасувати' }, { label: 'Внести', cls: 'btn-primary', onClick: async (m) => {
          await api(`applications/${a.id}/decide`, { method: 'POST', body: { decision: m.querySelector('#ad-d').value, protocol_number: m.querySelector('#ad-n').value, protocol_date: m.querySelector('#ad-t').value } });
          toast('Рішення внесено'); this.renderApps();
        } }]);
      }));
    },
    async eventsModal(id) {
      const r = await api(`members/${id}/events`);
      const L = { create: 'створено', update: 'змінено', reveal: 'перегляд контактів', delete: 'видалено', application: 'заява з profBOT', application_delegated: 'заяву передано профбюро', bot_note: 'примітка', bot_document: 'документ із profBOT' };
      modal('Журнал запису', `<table class="table table-sm corp-table"><thead><tr><th>Коли</th><th>Хто</th><th>Дія</th><th>Деталі</th></tr></thead><tbody>${r.events.map((e) => `<tr><td class="small text-nowrap">${dt(e.ts)}</td><td class="small">${esc(e.actor)}</td><td class="small">${esc(L[e.action] || e.action)}</td><td class="small muted">${esc(e.details || '')}</td></tr>`).join('') || '<tr><td colspan="4" class="muted">—</td></tr>'}</tbody></table>`, [], { wide: true });
    },
    importModal() {
      modal('Імпорт реєстру з Excel', `<p class="small">Файл .xlsx з аркушами «Кадри — ФМЕ», «Кадри - ФЕУП» тощо (стовпці: ID, ФІО, Номер тел, Пошта, Група, Контракт/Бюджет, Факультет, Форма навчання, Статус, Дата подачі, Посилання на документ 1–2, Хто підтвердив).</p>
        
        <input type="file" class="form-control form-control-sm" id="mb-file" accept=".xlsx">`, [{ label: 'Скасувати' }, { label: 'Імпортувати', cls: 'btn-primary', onClick: async (m) => {
        const file = m.querySelector('#mb-file').files[0]; if (!file) { toast('Оберіть файл', 'err'); return true; }
        const form = new FormData(); form.append('file', file);
        const r = await api('members/import', { method: 'POST', form });
        toast(`Імпортовано: нових ${r.created}, оновлено ${r.updated}, без змін ${r.same}`); this.renderList();
      } }]);
    },
    async renderImport() {
      const r = await api('import');
      const dir = isDirector();
      const b = (x) => {
        if (x.error) return card(esc(x.batch), `<div class="alert alert-danger small mb-0">${esc(x.error)}</div>`);
        const s = x.summary; const fin = x.last?.finish; const reg = x.last?.registry;
        return card(`${esc(x.title)} <span class="small-note">· ${esc(x.batch)}</span>`, `
          <div class="mb-2">${badge(s.done === s.total ? 'signed' : 'signing', `${s.done} з ${s.total} документів в архіві`)}${s.waiting ? ` ${badge('signing', `обробляється: ${s.waiting}`)}` : ''}${s.errors.length ? ` ${badge('void', `помилок: ${s.errors.length}`)}` : ''}</div>
          ${fin ? `<div class="small">Пов’язано документів: ${fin.links} · зареєстровано в журналах: ${fin.journal} · прив’язано до реєстру членів: ${fin.members}</div>` : ''}
          ${s.journal.length ? `<div class="small-note">Номери в журналах: ${s.journal.map(esc).join(', ')}</div>` : ''}
          ${x.registry ? `<div class="small mt-1">Реєстр членів з пакета: ${reg?.error ? `<span class="neg">${esc(reg.error)}</span>` : reg ? `імпортовано ${dt(reg.at)} (нових ${reg.created ?? '—'}, оновлено ${reg.updated ?? '—'}) — <b>видаліть Excel-файл із теки _private пакета</b>` : 'ще не імпортовано'}</div>` : ''}
          ${(fin?.warnings || []).length ? `<details class="small mt-2"><summary>Попередження (${fin.warnings.length})</summary>${fin.warnings.map((w) => `<div>${esc(w)}</div>`).join('')}</details>` : ''}
          ${s.errors.length ? `<details class="small mt-2" open><summary>Помилки</summary>${s.errors.map((e) => `<div><code>${esc(e.key)}</code> — ${esc(e.error)} (спроб: ${e.attempts})</div>`).join('')}</details>` : ''}
          ${x.last ? `<div class="small-note mt-2">Останній прохід: ${dt(x.last.at)} (${esc(x.last.by)})</div>` : ''}`,
          { tools: dir ? `<button class="btn btn-sm btn-outline-primary" data-run="${esc(x.batch)}"><i class="bi bi-play"></i> Імпортувати зараз</button>` : '' });
      };
      $('#mb-tab').innerHTML = `<div class="mt-3"></div>
        ${r.running?.running ? `<div class="alert alert-info small"><span class="spinner-border spinner-border-sm"></span> Імпорт виконується: ${esc(r.running.batch || '')} — ${r.running.done} з ${r.running.total}</div>` : ''}
        ${r.running?.error ? `<div class="alert alert-danger small">${esc(r.running.error)}</div>` : ''}
        ${r.batches.map(b).join('') || '<div class="muted small">Пакетів немає.</div>'}`;
      $$('[data-run]').forEach((x) => x.addEventListener('click', (e) => act(e.currentTarget, () => api('import/run', { method: 'POST', body: { batch: x.dataset.run } }), 'Імпорт запущено').then(() => setTimeout(() => this.tab === 'import' && root && this.renderImport(), 4000))));
      if (r.running?.running && ctx) ctx.timers.push(setTimeout(() => this.tab === 'import' && root && this.renderImport(), 5000));
    },
    async renderSecurity() {
      const r = await api('members?status=__none__');
      const c = r.stats.crypto; const dir = r.can_manage;
      $('#mb-tab').innerHTML = `<div class="mt-3"></div>${dir ? card('Шифрування реєстру', `${dir ? `<button class="btn btn-sm btn-outline-secondary" id="mb-rewrap"><i class="bi bi-key"></i> Перешифрувати поточним ключем</button>
          ` : ''}`) : ''}`;
      $('#mb-rewrap')?.addEventListener('click', (e) => act(e.currentTarget, () => api('members/rewrap', { method: 'POST' }), 'Реєстр перешифровано'));
    },
  };

  // помилки, уже показані користувачеві (toast), не дублюємо в консолі як «Uncaught (in promise)»
  window.addEventListener('unhandledrejection', (e) => { if (e.reason && e.reason.corpShown) e.preventDefault(); });
  window.PposCorp = { mount, unmount, version: '1.2.0' };
  // сторінки, відкриті прямим посиланням до завантаження Angular
  document.dispatchEvent(new CustomEvent('ppos-corp-ready'));
})();
