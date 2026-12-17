/*!
 * Корпоративна збірка VNESOK · ППОС ОНЕУ (ЄДРПОУ 35991611)
 * Сторінки: Дашборди, ШІ-аналітика, Інвентар, Звітність, Ризик-аналітика (реєстр, матриця), Налаштування ППОС.
 * Без збирача: чистий JS + Bootstrap 5 (стилі VNESOK) + Chart.js 4.
 */
(() => {
  'use strict';
  const root = document.getElementById('corp-app');
  if (!root) return;
  const CFG = {
    page: root.dataset.page, api: root.dataset.api.replace(/\/$/, ''), base: (root.dataset.base || '').replace(/\/$/, ''),
    role: root.dataset.role || 'viewer', user: root.dataset.user || '', csrf: root.dataset.csrf ||
      (document.querySelector('meta[name="csrf-token"]') || {}).content || '',
  };
  const CAN_EDIT = CFG.role === 'director' || CFG.role === 'editor';
  const IS_DIRECTOR = CFG.role === 'director';
  const charts = [];

  // ------------------------------------------------------------------ утиліти
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const nf = new Intl.NumberFormat('uk-UA', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf0 = new Intl.NumberFormat('uk-UA', { maximumFractionDigits: 0 });
  const uah = (v, sign = false) => (v === null || v === undefined || Number.isNaN(v)) ? '—' : `${sign && v > 0 ? '+' : ''}${nf.format(v)} ₴`;
  const cls = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
  const MONTHS = ['січень', 'лютий', 'березень', 'квітень', 'травень', 'червень', 'липень', 'серпень', 'вересень', 'жовтень', 'листопад', 'грудень'];
  const WD = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
  const monthLabel = (m) => `${MONTHS[+m.slice(5, 7) - 1]} ${m.slice(0, 4)}`;
  const dayLabel = (d) => { const dt = new Date(d + 'T00:00:00'); return `${d.slice(8, 10)}.${d.slice(5, 7)} (${WD[dt.getDay()]})`; };
  const dt = (s) => s ? new Date(s).toLocaleString('uk-UA', { dateStyle: 'short', timeStyle: 'short' }) : '—';
  const $ = (sel, el = root) => el.querySelector(sel);
  const $$ = (sel, el = root) => Array.from(el.querySelectorAll(sel));

  async function api(path, { method = 'GET', body, form } = {}) {
    const opt = { method, headers: { 'X-CSRF-TOKEN': CFG.csrf, Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' };
    if (form) opt.body = form;
    else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    const res = await fetch(`${CFG.api}/${path.replace(/^\//, '')}`, opt);
    const text = await res.text();
    let data; try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text.slice(0, 300) }; }
    if (!res.ok) {
      const msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || data);
      throw new Error(msg || `HTTP ${res.status}`);
    }
    return data;
  }
  const fileUrl = (path) => `${CFG.api}/${path.replace(/^\//, '')}`;

  function toast(msg, type = 'ok') {
    let wrap = document.querySelector('.corp-toast-wrap');
    if (!wrap) { wrap = document.createElement('div'); wrap.className = 'corp-toast-wrap'; document.body.appendChild(wrap); }
    const t = document.createElement('div'); t.className = `corp-toast ${type}`; t.textContent = msg; wrap.appendChild(t);
    setTimeout(() => t.remove(), type === 'err' ? 9000 : 4500);
  }
  async function act(btn, fn, okMsg) {
    const old = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + old; }
    try { const r = await fn(); if (okMsg) toast(okMsg); return r; } catch (e) { toast(e.message, 'err'); throw e; } finally { if (btn) { btn.disabled = false; btn.innerHTML = old; } }
  }
  function modal(title, html, buttons = []) {
    const back = document.createElement('div'); back.className = 'corp-modal-back';
    back.innerHTML = `<div class="corp-modal" role="dialog" aria-modal="true"><div class="hd"><span>${esc(title)}</span><button type="button" class="btn-close" aria-label="Закрити"></button></div><div class="bd">${html}</div><div class="ft"></div></div>`;
    const close = () => back.remove();
    back.querySelector('.btn-close').addEventListener('click', close);
    back.addEventListener('click', (e) => { if (e.target === back) close(); });
    const ft = back.querySelector('.ft');
    for (const b of buttons) {
      const el = document.createElement('button'); el.type = 'button'; el.className = `btn btn-sm ${b.cls || 'btn-secondary'}`; el.textContent = b.label;
      el.addEventListener('click', async () => { try { const keep = await b.onClick?.(back, el); if (!keep) close(); } catch (e) { toast(e.message, 'err'); } });
      ft.appendChild(el);
    }
    if (!buttons.length) { const el = document.createElement('button'); el.className = 'btn btn-sm btn-secondary'; el.textContent = 'Закрити'; el.onclick = close; ft.appendChild(el); }
    document.body.appendChild(back);
    return back;
  }
  function card(title, body, { id = '', tools = '', cls: c = '' } = {}) {
    return `<div class="card ${c}" ${id ? `id="${id}"` : ''}><div class="card-header d-flex align-items-center gap-2"><h3 class="card-title flex-grow-1">${title}</h3>${tools}</div><div class="card-body">${body}</div></div>`;
  }
  function md(text) {
    const lines = esc(text || '').split('\n'); const out = []; let list = null;
    const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(^|\W)_(.+?)_(?=\W|$)/g, '$1<i>$2</i>').replace(/`(.+?)`/g, '<code>$1</code>');
    for (const l of lines) {
      const m = l.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
      if (m) { if (!list) { list = []; } list.push(`<li>${inline(m[1])}</li>`); continue; }
      if (list) { out.push(`<ul>${list.join('')}</ul>`); list = null; }
      const h = l.match(/^(#{1,4})\s+(.*)$/);
      if (h) out.push(`<h3>${inline(h[2])}</h3>`); else if (l.trim()) out.push(`<p>${inline(l)}</p>`);
    }
    if (list) out.push(`<ul>${list.join('')}</ul>`);
    return out.join('');
  }

  // ------------------------------------------------------------------ графіки
  const css = (v, f) => (getComputedStyle(document.documentElement).getPropertyValue(v) || '').trim() || f;
  const PALETTE = ['#2f6fd6', '#1f9d55', '#d64545', '#e0a100', '#7b4fd6', '#0fa3b1', '#d6589f', '#6b8e23', '#c46a12', '#4f6d7a', '#9c27b0', '#00897b', '#8d6e63', '#5c6bc0'];
  function chart(canvas, cfg) {
    if (!window.Chart) { canvas.parentElement.innerHTML = '<div class="small-note">Chart.js не завантажено</div>'; return null; }
    const color = css('--bs-body-color', '#333'); const grid = css('--bs-border-color', '#ddd');
    Chart.defaults.color = color; Chart.defaults.borderColor = grid; Chart.defaults.font.family = css('--bs-body-font-family', 'system-ui');
    cfg.options = Object.assign({ responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false } }, cfg.options || {});
    cfg.options.plugins = Object.assign({ tooltip: { callbacks: { label: (c) => `${c.dataset.label || c.label}: ${uah(c.parsed.y ?? c.parsed)}` } } }, cfg.options.plugins || {});
    const ch = new Chart(canvas, cfg); charts.push(ch); return ch;
  }
  const moneyAxis = (extra = {}) => Object.assign({ ticks: { callback: (v) => nf0.format(v) } }, extra);
  function destroyCharts() { while (charts.length) charts.pop().destroy(); }

  // ------------------------------------------------------------------ сторінка: Дашборди
  const Dash = {
    state: { account: 'all', data: null, months: {} },
    async render() {
      root.innerHTML = '<div class="text-muted p-4"><span class="spinner-border spinner-border-sm"></span> Завантаження даних…</div>';
      const [st, data] = await Promise.all([api('status'), api(`dashboard?account=${encodeURIComponent(this.state.account)}`)]);
      this.state.data = data; this.state.months = {}; this.state.status = st;
      const cm = data.current_month;
      root.innerHTML = `
        <div class="corp-toolbar">
          <select class="form-select form-select-sm w-auto" id="acc">${['all', ...data.accounts].map((a) => `<option value="${esc(a)}" ${a === this.state.account ? 'selected' : ''}>${a === 'all' ? 'Усі рахунки організації' : esc(a)}</option>`).join('')}</select>
          <span class="corp-spacer"></span>
          <span class="small-note">${this.syncNote(st)}</span>
          ${CAN_EDIT ? '<button class="btn btn-sm btn-primary" id="sync"><i class="bi bi-arrow-repeat"></i> Оновити з monobank</button>' : ''}
          <button class="btn btn-sm btn-outline-secondary" id="reload"><i class="bi bi-arrow-clockwise"></i> Перечитати VNESOK</button>
        </div>
        ${data.source !== 'firefly' ? '<div class="alert alert-warning py-2">Дані ще не записані у VNESOK — показано попередні дані з банківського імпорту. Перевірте підключення на сторінці «Налаштування ППОС».</div>' : ''}
        <div class="corp-kpis">
          ${this.kpi('Залишок зараз', uah(data.balance_now), data.account === 'all' ? 'усі рахунки' : esc(data.account))}
          ${this.kpi(`Доходи · ${monthLabel(cm.month)}`, uah(cm.totals.income), `за весь час: ${uah(data.totals.income)}`, 'pos')}
          ${this.kpi(`Витрати · ${monthLabel(cm.month)}`, uah(cm.totals.expense), `за весь час: ${uah(data.totals.expense)}`, 'neg')}
          ${this.kpi(`Сальдо · ${monthLabel(cm.month)}`, uah(cm.totals.net, true), `за весь час: ${uah(data.totals.net, true)}`, cls(cm.totals.net))}
        </div>
        ${card('Залишки на рахунках', `<div class="cat-chips">${data.balances.map((b) => `<span class="cat-chip">${esc(b.account)}: <b class="${cls(b.balance)}">${uah(b.balance)}</b></span>`).join('')}</div>`)}
        ${card('Потік доходів і витрат по місяцях', '<div class="chart-box"><canvas id="ch-flow"></canvas></div>')}
        <div class="grid-2">
          ${card('Доходи за категоріями (по місяцях)', '<div class="chart-box"><canvas id="ch-in"></canvas></div>')}
          ${card('Витрати за категоріями (по місяцях)', '<div class="chart-box"><canvas id="ch-out"></canvas></div>')}
        </div>
        ${card(`Поточний місяць подобово · ${monthLabel(cm.month)}`, '<div class="chart-box sm"><canvas id="ch-days"></canvas></div>')}
        ${card('Місяці та дні: доходи й витрати за категоріями', `<div class="table-responsive"><table class="table table-sm corp-table align-middle mb-0" id="tree">
            <thead><tr><th>Період</th><th class="text-end">Доходи</th><th class="text-end">Витрати</th><th class="text-end">Сальдо</th><th class="text-end">Залишок на кінець</th><th>Категорії</th></tr></thead><tbody></tbody></table></div>
            `)}
        ${data.unallocated.length ? card(`Потребують категорії (${data.unallocated.length})`, this.unallocTable(data.unallocated)) : ''}
      `;
      $('#acc').addEventListener('change', (e) => { this.state.account = e.target.value; this.render(); });
      $('#reload').addEventListener('click', (e) => act(e.currentTarget, () => api('sync/firefly', { method: 'POST' }), 'Дані перечитано').then(() => this.render()));
      $('#sync')?.addEventListener('click', (e) => act(e.currentTarget, () => api('sync/mono', { method: 'POST' }), 'Синхронізацію з monobank запущено — дані оновляться за хвилину').then(() => setTimeout(() => this.render(), 20000)));
      this.drawCharts();
      this.drawTree();
    },
    syncNote(st) {
      const l = st.mono.last_sync; if (!st.mono.token_configured) return 'monobank не підключено';
      return `monobank: ${l ? `оновлено ${dt(l.at)}` : 'ще не синхронізовано'} · наступне: ${st.mono.next_sync ? dt(st.mono.next_sync) : 'найближчим часом'} (кожні ${st.mono.every_days} дн.)`;
    },
    kpi(lbl, val, sub = '', c = '') { return `<div class="corp-kpi"><div class="lbl">${lbl}</div><div class="val ${c}">${val}</div><div class="sub">${sub}</div></div>`; },
    unallocTable(rows) {
      return `<div class="table-responsive"><table class="table table-sm corp-table"><thead><tr><th>Дата</th><th class="text-end">Сума</th><th>Контрагент</th><th>Призначення</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.date)}</td><td class="money ${cls(r.amount)}">${uah(r.amount)}</td><td>${esc(r.counterparty)}</td><td class="small">${esc(r.description)}</td></tr>`).join('')}</tbody></table></div>
        `;
    },
    drawCharts() {
      destroyCharts();
      const d = this.state.data; const months = d.months; const labels = months.map((m) => monthLabel(m.month));
      chart($('#ch-flow'), {
        type: 'bar', data: { labels, datasets: [
          { label: 'Доходи', data: months.map((m) => m.income), backgroundColor: '#1f9d55cc', order: 2 },
          { label: 'Витрати', data: months.map((m) => -m.expense), backgroundColor: '#d64545cc', order: 2 },
          { label: 'Залишок на кінець місяця', type: 'line', data: months.map((m) => m.balance_end), borderColor: '#2f6fd6', backgroundColor: '#2f6fd6', tension: .25, pointRadius: 2, order: 1 }] },
        options: { scales: { y: moneyAxis({ title: { display: true, text: 'грн' } }) } },
      });
      const stack = (canvas, cats, sign) => chart(canvas, {
        type: 'bar', data: { labels, datasets: cats.map((c, i) => ({ label: c.slice(2), data: months.map((m) => m.by_category[c] || 0), backgroundColor: PALETTE[i % PALETTE.length] + 'd0', stack: sign })) },
        options: { scales: { x: { stacked: true }, y: moneyAxis({ stacked: true }) }, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 } } } } },
      });
      stack($('#ch-in'), d.categories.income, 'in');
      stack($('#ch-out'), d.categories.expense, 'out');
      const days = d.current_month.days;
      chart($('#ch-days'), {
        type: 'bar', data: { labels: days.map((x) => x.date.slice(8, 10)), datasets: [
          { label: 'Доходи', data: days.map((x) => x.income), backgroundColor: '#1f9d55cc' },
          { label: 'Витрати', data: days.map((x) => -x.expense), backgroundColor: '#d64545cc' },
          { label: 'Залишок', type: 'line', data: days.map((x) => x.balance_end), borderColor: '#2f6fd6', yAxisID: 'y1', pointRadius: 0, tension: .2 }] },
        options: { scales: { y: moneyAxis({ suggestedMin: -100, suggestedMax: 100, title: { display: true, text: 'рух за день, грн' } }), y1: moneyAxis({ position: 'right', beginAtZero: true, grid: { drawOnChartArea: false }, title: { display: true, text: 'залишок, грн' } }) } },
      });
    },
    // пояснення руху залишку, який не є доходом чи витратою (щоб різниця залишків сходилася)
    moves(m) {
      const parts = [['opening', 'вхідний залишок'], ['transfers', 'перекази між рахунками'], ['technical', 'технічні операції']]
        .filter(([k]) => Math.abs(m[k] || 0) >= 0.005).map(([k, l]) => `${l} ${uah(m[k], true)}`);
      return parts.length ? `<div class="small muted fw-normal" title="Залишок змінився на ${esc(uah(m.change, true))}: доходи − витрати ${esc(uah(m.net, true))} та інше">у т.ч. ${parts.join(' · ')}</div>` : '';
    },
    chips(by) {
      const e = Object.entries(by || {}); if (!e.length) return '<span class="muted">—</span>';
      return `<div class="cat-chips">${e.map(([k, v]) => `<span class="cat-chip">${esc(k.slice(2))}: <b class="${k[0] === '+' ? 'pos' : 'neg'}">${nf.format(v)}</b></span>`).join('')}</div>`;
    },
    drawTree() {
      const tb = $('#tree tbody'); const d = this.state.data;
      const rows = [...d.months].reverse();
      tb.innerHTML = rows.map((m) => `<tr class="clickable month-row" data-month="${m.month}"><td><b>${monthLabel(m.month)}</b></td><td class="money pos">${uah(m.income)}</td><td class="money neg">${uah(m.expense)}</td><td class="money ${cls(m.net)}">${uah(m.net, true)}</td><td class="money">${uah(m.balance_end)}${this.moves(m)}</td><td>${this.chips(m.by_category)}</td></tr>`).join('');
      tb.addEventListener('click', (e) => {
        const tr = e.target.closest('tr'); if (!tr) return;
        if (tr.classList.contains('month-row')) this.toggleMonth(tr);
        else if (tr.classList.contains('day-row') && !tr.classList.contains('empty')) this.toggleDay(tr);
      });
      const cur = tb.querySelector(`tr[data-month="${d.current_month.month}"]`);
      if (cur) this.toggleMonth(cur, d.current_month);
    },
    async toggleMonth(tr, preloaded) {
      const m = tr.dataset.month;
      if (tr.classList.contains('open')) { $$(`tr[data-parent="${m}"]`).forEach((x) => x.remove()); tr.classList.remove('open'); return; }
      tr.classList.add('open');
      let det = preloaded || this.state.months[m];
      if (!det) det = this.state.months[m] = await api(`dashboard/month/${m}?account=${encodeURIComponent(this.state.account)}`);
      const html = det.days.map((x) => {
        const empty = !x.operations.length;
        return `<tr class="day-row ${empty ? 'empty' : 'clickable'}" data-parent="${m}" data-day="${x.date}"><td class="ps-4">${dayLabel(x.date)}${empty ? '' : ` <span class="badge text-bg-light">${x.operations.length}</span>`}</td><td class="money ${x.income ? 'pos' : 'muted'}">${uah(x.income)}</td><td class="money ${x.expense ? 'neg' : 'muted'}">${uah(x.expense)}</td><td class="money ${cls(x.net)}">${uah(x.net, true)}</td><td class="money">${uah(x.balance_end)}${this.moves(x)}</td><td>${empty ? '' : this.chips(x.by_category)}</td></tr>`;
      }).join('');
      tr.insertAdjacentHTML('afterend', html);
      this._days = this._days || {}; det.days.forEach((x) => { this._days[x.date] = x; });
    },
    toggleDay(tr) {
      const d = tr.dataset.day; const next = tr.nextElementSibling;
      if (next && next.classList.contains('ops-row')) { next.remove(); return; }
      const ops = (this._days[d] || {}).operations || [];
      tr.insertAdjacentHTML('afterend', `<tr class="ops-row" data-parent="${tr.dataset.parent}"><td colspan="6"><table class="table table-sm mb-0"><tbody>${ops.map((o) => `<tr><td style="width:4rem">${esc(o.time)}</td><td class="money ${cls(o.amount)}" style="width:9rem">${uah(o.amount, true)}</td><td style="width:15rem">${esc(o.category)}</td><td>${esc(o.counterparty)}</td><td class="small">${esc(o.description)}</td><td class="small muted">${esc(o.account)}</td></tr>`).join('')}</tbody></table></td></tr>`);
    },
  };

  // ------------------------------------------------------------------ сторінка: ШІ-аналітика
  const Analytics = {
    period: null,
    async render() {
      root.innerHTML = '<div class="text-muted p-4"><span class="spinner-border spinner-border-sm"></span> Розрахунок показників…</div>';
      const d = await api(`analytics${this.period ? `?period=${this.period}` : ''}`);
      this.period = d.period; const f = d.facts;
      const fmtVal = (k) => k.value === null ? '—' : k.format === 'pct' ? `${(k.value * 100).toFixed(1)}%` : k.format === 'uah' ? uah(k.value) : k.format === 'months' ? `${k.value.toFixed(1)} міс.` : k.value.toFixed(2);
      const st = { ok: 'у нормі', warn: 'увага', bad: 'критично' };
      root.innerHTML = `
        <div class="corp-toolbar">
          <label class="small-note">Період:</label>
          <select class="form-select form-select-sm w-auto" id="per">${[...d.history].reverse().map((h) => `<option value="${h.period}" ${h.period === d.period ? 'selected' : ''}>${esc(h.label)}</option>`).join('')}</select>
          <span class="corp-spacer"></span>
          
        </div>
        <div class="corp-kpis">
          <div class="corp-kpi"><div class="lbl">Залишок на початок</div><div class="val">${uah(f.opening)}</div><div class="sub">${esc(f.start)}</div></div>
          <div class="corp-kpi"><div class="lbl">Доходи</div><div class="val pos">${uah(f.income)}</div><div class="sub">попереднє півріччя: ${uah(d.previous.income)}</div></div>
          <div class="corp-kpi"><div class="lbl">Витрати</div><div class="val neg">${uah(f.expense)}</div><div class="sub">попереднє півріччя: ${uah(d.previous.expense)}</div></div>
          <div class="corp-kpi"><div class="lbl">Сальдо</div><div class="val ${cls(f.income - f.expense)}">${uah(f.income - f.expense, true)}</div><div class="sub">залишок на кінець: ${uah(f.closing)}</div></div>
        </div>
        ${card('Висновки ШІ щодо фінансового стану', `<div id="ai-out" class="ai-text"></div>`,
          { tools: '<button class="btn btn-sm btn-primary" id="ai-go"><i class="bi bi-stars"></i> Сформувати висновки</button><button class="btn btn-sm btn-outline-secondary" id="ai-force" title="Згенерувати заново">↻</button>' })}
        ${card('Фінансові показники (автоматичний розрахунок)', `<div class="ind-grid">${d.indicators.map((k) => `<div class="ind ${k.status || ''}"><div class="name">${esc(k.name)}</div><div class="value">${fmtVal(k)} ${k.status ? `<span class="badge ${k.status === 'ok' ? 'text-bg-success' : k.status === 'warn' ? 'text-bg-warning' : 'text-bg-danger'}">${st[k.status]}</span>` : ''}</div><div class="formula">${esc(k.formula)}</div>${k.norm ? `<div class="note">Орієнтир: ${esc(k.norm)}</div>` : ''}${k.note ? `<div class="note">${esc(k.note)}</div>` : ''}</div>`).join('')}</div>`)}
        <div class="grid-2">
          ${card('Динаміка по півріччях', '<div class="chart-box"><canvas id="ch-hist"></canvas></div>')}
          ${card('Структура доходів і витрат', '<div class="row"><div class="col-6"><div class="chart-box sm"><canvas id="ch-sin"></canvas></div></div><div class="col-6"><div class="chart-box sm"><canvas id="ch-sout"></canvas></div></div></div>')}
        </div>
        ${card('Виконання кошторису за статтями', d.deviations.length ? `<div class="table-responsive"><table class="table table-sm corp-table"><thead><tr><th>Код</th><th>Стаття</th><th class="text-end">План</th><th class="text-end">Факт</th><th class="text-end">Відхилення</th><th class="text-end">%</th></tr></thead><tbody>${d.deviations.map((x) => `<tr class="${x.flag ? 'table-warning' : ''}"><td>${esc(x.code)}</td><td>${esc(x.title)}</td><td class="money">${uah(x.plan)}</td><td class="money">${uah(x.fact)}</td><td class="money ${cls(x.abs)}">${uah(x.abs, true)}</td><td class="money">${x.rel === null ? '—' : `${(x.rel * 100).toFixed(1)}%`}</td></tr>`).join('')}</tbody></table></div>` : '<div class="small-note">Кошторис на цей період ще не складено.</div>')}
        ${card('Ризики та зауваження', d.risks.length ? `<ul class="mb-0">${d.risks.map((r) => `<li><b>${esc(r.title)}.</b> ${esc(r.detail)}</li>`).join('')}</ul>` : '<span class="pos">Суттєвих ризиків не виявлено.</span>')}
        ${CAN_EDIT ? card('Підказки ШІ для нерозподілених операцій', '<div id="ai-cats" class="small-note"></div>', { tools: '<button class="btn btn-sm btn-outline-primary" id="ai-cat">Запропонувати</button>' }) : ''}
      `;
      $('#per').addEventListener('change', (e) => { this.period = e.target.value; this.render(); });
      const runAI = (force) => (e) => act(e.currentTarget, async () => {
        $('#ai-out').innerHTML = '<span class="spinner-border spinner-border-sm"></span> Аналіз…';
        const r = await api('analytics/ai', { method: 'POST', body: { period: this.period, force } });
        $('#ai-out').innerHTML = md(r.text) + ``;
      });
      $('#ai-go').addEventListener('click', runAI(false));
      $('#ai-force').addEventListener('click', runAI(true));
      $('#ai-cat')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const r = await api('ai/categories', { method: 'POST' });
        const map = Object.fromEntries((r.suggestions || []).map((s) => [s.ext_id, s]));
        $('#ai-cats').innerHTML = r.items.length ? `<table class="table table-sm corp-table"><thead><tr><th>Дата</th><th class="text-end">Сума</th><th>Призначення</th><th>Пропозиція ШІ</th></tr></thead><tbody>${r.items.map((i) => `<tr><td>${esc(i.date)}</td><td class="money ${cls(i.amount)}">${uah(i.amount)}</td><td class="small">${esc(i.counterparty)} — ${esc(i.description)}</td><td>${map[i.ext_id] ? `<b>${esc(map[i.ext_id].category)}</b><div class="small-note">${esc(map[i.ext_id].reason || '')}</div>` : '<span class="muted">—</span>'}</td></tr>`).join('')}</tbody></table>` : 'Нерозподілених операцій немає.';
      }));
      destroyCharts();
      const h = d.history;
      chart($('#ch-hist'), { type: 'bar', data: { labels: h.map((x) => x.label.replace(' року', '')), datasets: [
        { label: 'Доходи', data: h.map((x) => x.income), backgroundColor: '#1f9d55cc' }, { label: 'Витрати', data: h.map((x) => x.expense), backgroundColor: '#d64545cc' },
        { label: 'Залишок на кінець', type: 'line', data: h.map((x) => x.closing), borderColor: '#2f6fd6', yAxisID: 'y1', tension: .2 }] },
        options: { scales: { y: moneyAxis(), y1: moneyAxis({ position: 'right', grid: { drawOnChartArea: false } }) } } });
      const dough = (canvas, obj, title) => { const e = Object.entries(obj).filter(([, v]) => v > 0); chart(canvas, { type: 'doughnut', data: { labels: e.map(([k]) => k), datasets: [{ data: e.map(([, v]) => v), backgroundColor: PALETTE }] }, options: { interaction: { mode: 'nearest' }, plugins: { title: { display: true, text: title }, legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 10 } } }, tooltip: { callbacks: { label: (c) => `${c.label}: ${uah(c.parsed)}` } } } } }); };
      dough($('#ch-sin'), d.structure.income, 'Доходи'); dough($('#ch-sout'), d.structure.expense, 'Витрати');
    },
  };

  // ------------------------------------------------------------------ сторінка: Звітність
  const KIND = { zvit: 'Звіт', kosht: 'Кошторис', compliance: 'Комплаєнс', bcp: 'План безперервності' };
  const Reports = {
    tab: 'docs', current: null,
    async render() {
      try { const pend = sessionStorage.getItem('corp.openDoc'); if (pend) { sessionStorage.removeItem('corp.openDoc'); this.tab = 'docs'; this.current = +pend; } } catch { /* */ }
      root.innerHTML = `
        <ul class="nav nav-tabs corp-tabs">${[['docs', 'Документи'], ['archive', 'Архів затверджених'], ['signers', 'Підписанти'], ['params', 'Параметри']].map(([k, l]) => `<li class="nav-item"><a href="#" class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul>
        <div id="tab"></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); this.tab = a.dataset.tab; this.current = null; this.render(); }));
      const t = $('#tab'); t.innerHTML = '<div class="text-muted p-3"><span class="spinner-border spinner-border-sm"></span></div>';
      try {
        if (this.tab === 'docs') await (this.current ? this.docView(t, this.current) : this.docs(t));
        else if (this.tab === 'archive') await this.archive(t);
        else if (this.tab === 'signers') await this.signers(t);
        else await this.params(t);
      } catch (e) { t.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
    },
    statusBadge: (s, l) => `<span class="badge st-${s}">${esc(l)}</span>`,
    periodOptions(selected) {
      const y = new Date().getFullYear(); const out = [];
      for (let yy = y + 1; yy >= 2023; yy--) for (const h of [2, 1]) out.push(`<option value="H${h}-${yy}" ${selected === `H${h}-${yy}` ? 'selected' : ''}>${h === 1 ? 'І' : 'ІІ'} півріччя ${yy}</option>`);
      return out.join('');
    },
    async docs(t) {
      const r = await api('reports'); const s = r.suggest;
      t.innerHTML = `
        ${card('Формування документів', `
          <p class="mb-2">Сьогодні ${esc(new Date(s.today).toLocaleDateString('uk-UA'))}: за правилами з приміток до шаблонів складається <b>Звіт ${esc(s.zvit.label.replace('півріччя', 'півріччя'))}</b>${s.zvit.in_window ? '' : ' <span class="badge text-bg-warning">поза строком подання</span>'} і <b>Кошторис на ${esc(s.kosht.label)}</b>${s.kosht.in_window ? '' : ' <span class="badge text-bg-warning">поза строком</span>'}.</p>
          <div class="row g-2 align-items-end">
            <div class="col-auto"><label class="form-label small mb-0">Дата Конференції, що затверджує Кошторис</label><input type="date" class="form-control form-control-sm" id="conf"></div>
            <div class="col-auto"><button class="btn btn-primary btn-sm" id="gen-pair" ${r.can_finance ? '' : 'disabled title="Звіт і Кошторис складають лише Голова або Головний бухгалтер"'}><i class="bi bi-magic"></i> Сформувати Звіт і Кошторис</button></div>
            <div class="col-auto ms-md-4"><label class="form-label small mb-0">Або окремо</label><div class="input-group input-group-sm"><select class="form-select" id="g-kind"><option value="zvit">Звіт</option><option value="kosht">Кошторис</option></select><select class="form-select" id="g-per">${this.periodOptions(s.zvit.period)}</select><button class="btn btn-outline-primary" id="gen-one" ${r.can_finance ? '' : 'disabled'}>Сформувати</button></div></div>
          </div>
          <div class="small-note mt-2">${esc(s.windows)}</div>`)}
        ${card('Квартальні документи ризик-менеджменту', `
          <p class="mb-2">Щокварталу складаються <b>«Комплаєнс»</b> (за ${esc(s.compliance.label)}) і <b>«План безперервності»</b> (на ${esc(s.bcp.label)}) — з даних «Ризик-аналітики», з розділами для кожного профбюро факультету як першої лінії ризик-менеджменту.</p>
          <div class="row g-2 align-items-end">
            <div class="col-auto"><div class="input-group input-group-sm"><select class="form-select" id="q-kind"><option value="compliance">Комплаєнс</option><option value="bcp">План безперервності</option></select><select class="form-select" id="q-per">${(s.quarters || []).map((q) => `<option value="${q.key}" ${q.key === s.compliance.period ? 'selected' : ''}>${esc(q.label)}</option>`).join('')}</select><button class="btn btn-outline-primary" id="gen-q" ${r.can_quarterly ? '' : 'disabled'}><i class="bi bi-shield-check"></i> Сформувати</button></div></div>
          </div>
          `)}
        ${card('Документи', r.documents.length ? `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Документ</th><th>Період</th><th>Ред.</th><th>Статус</th><th class="text-end">Доходи (факт)</th><th class="text-end">Витрати (факт)</th><th>Перевірки</th><th>Оновлено</th><th></th></tr></thead><tbody>${r.documents.map((d) => `<tr><td><b>${KIND[d.kind]}</b>${d.legacy ? ' <span class="badge text-bg-light">архівний файл</span>' : ''}</td><td>${esc(d.period)}</td><td>v${d.version}</td><td>${this.statusBadge(d.status, d.status_label)}</td><td class="money">${uah(d.totals?.income_fact)}</td><td class="money">${uah(d.totals?.expense_fact)}</td><td>${d.warnings ? `<span class="badge text-bg-warning">${d.warnings}</span>` : '<span class="pos">✓</span>'}</td><td class="small">${dt(d.updated_at)}</td><td><button class="btn btn-sm btn-outline-primary" data-open="${d.id}">Відкрити</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="small-note">Документів ще немає.</div>')}`;
      const gen = (body) => async (e) => {
        const res = await act(e.currentTarget, () => api('reports/generate', { method: 'POST', body }), 'Документ(и) сформовано');
        this.current = res.documents[res.documents.length - 1].id; this.render();
      };
      $('#gen-pair').addEventListener('click', (e) => gen({ kind: 'pair', conference: $('#conf').value || null })(e));
      $('#gen-one').addEventListener('click', (e) => gen({ kind: $('#g-kind').value, period: $('#g-per').value, conference: $('#conf').value || null })(e));
      $('#q-kind').addEventListener('change', (e) => { $('#q-per').value = e.target.value === 'bcp' ? s.bcp.period : s.compliance.period; });
      $('#gen-q').addEventListener('click', (e) => gen({ kind: $('#q-kind').value, period: $('#q-per').value })(e));
      $$('[data-open]').forEach((b) => b.addEventListener('click', () => { this.current = +b.dataset.open; this.render(); }));
    },
    async docView(t, id) {
      const d = await api(`reports/${id}`); const data = d.data; const ov = d.overrides || {};
      const locked = ['signing', 'partially_signed', 'signed', 'archived'].includes(d.status) || d.legacy;
      const canEd = d.can_edit ?? CAN_EDIT;
      const editable = canEd && !locked;
      const inp = (path, val, opts = {}) => {
        const o = Object.prototype.hasOwnProperty.call(ov, path);
        if (!editable) return `<span class="${opts.money === false ? '' : 'money'}">${opts.money === false ? esc(val ?? '') : uah(val)}</span>`;
        return `<div class="input-group input-group-sm ${o ? 'overridden' : ''}"><input class="form-control form-control-sm ${o ? 'overridden' : ''}" data-path="${path}" value="${val === null || val === undefined ? '' : esc(opts.money === false ? val : Number(val).toFixed(2).replace('.', ','))}" type="${opts.type || 'text'}" ${opts.money === false ? 'style="text-align:left"' : ''}>${o ? `<button class="btn btn-outline-secondary" data-reset="${path}" title="Скинути ручну правку">↺</button>` : ''}</div>`;
      };
      const rowsHtml = (side) => d.articles.filter((a) => a.side === side).map((a) => `<tr><td>${esc(a.code)}</td><td>${esc(a.title)}</td><td>${inp(`rows|${a.key}|plan`, data.rows[a.key]?.plan)}</td><td>${inp(`rows|${a.key}|fact`, data.rows[a.key]?.fact)}</td></tr>`).join('');
      const files = d.files.map((f) => `<a class="btn btn-sm btn-outline-secondary me-1 mb-1" href="${fileUrl(`reports/${id}/files/${f.id}`)}" target="_blank" rel="noopener"><i class="bi bi-download"></i> ${esc(f.fmt.toUpperCase())}${f.role !== 'generated' ? ` · ${esc({ manual: 'ручний', signature: 'підпис', legacy: 'архів', signed: 'підписаний' }[f.role] || f.role)}` : ''}</a>`).join('');
      const sigs = d.signatures.filter((s) => s.status !== 'canceled');
      const sigRole = { director: 'Голова', finance_director: 'Головний бухгалтер' };
      const deeplink = sigs.find((s) => s.deeplink)?.deeplink;
      t.innerHTML = `
        <div class="corp-toolbar"><button class="btn btn-sm btn-outline-secondary" id="back"><i class="bi bi-arrow-left"></i> До списку</button>
          <h4 class="mb-0 ms-2">${KIND[d.kind]} · ${esc(data.label)} <small class="muted">v${d.version}</small></h4> ${this.statusBadge(d.status, d.status_label)}
          <span class="corp-spacer"></span>
          ${canEd && !locked ? '<button class="btn btn-sm btn-success" id="save"><i class="bi bi-save"></i> Зберегти правки</button><button class="btn btn-sm btn-outline-primary" id="rerender"><i class="bi bi-file-earmark-arrow-down"></i> Сформувати файли</button>' : ''}
          ${canEd && !locked && !d.legacy ? '<button class="btn btn-sm btn-warning" id="sign-manual" title="Голова й Головний бухгалтер підписують PDF у форматі PAdES-B-LTA (czo.gov.ua/sign або id.gov.ua/sign)"><i class="bi bi-pen"></i> На підпис (PAdES-B-LTA)</button>' : ''}
          ${['signing', 'partially_signed'].includes(d.status) ? '<button class="btn btn-sm btn-outline-primary" id="check-sign">Перевірити підписи</button>' : ''}
          ${IS_DIRECTOR && ['signing', 'partially_signed'].includes(d.status) ? '<button class="btn btn-sm btn-outline-danger" id="cancel-sign">Скасувати підписання</button>' : ''}
          ${canEd && locked && !d.legacy ? '<button class="btn btn-sm btn-outline-secondary" id="newver">Нова редакція</button>' : ''}
          ${IS_DIRECTOR && !['signed', 'archived'].includes(d.status) && !d.legacy ? '<button class="btn btn-sm btn-outline-success" id="paper">Затверджено на папері</button>' : ''}
          ${IS_DIRECTOR && !['signed', 'archived'].includes(d.status) ? '<button class="btn btn-sm btn-outline-danger" id="void">Анулювати</button>' : ''}
        </div>
        ${data.warnings?.length ? `<div class="alert alert-warning py-2">${data.warnings.map(esc).join('<br>')}</div>` : ''}
        <div class="row">
          <div class="col-xl-8">
            ${d.quarterly && !d.legacy ? this.quarterlyBody(d, data, ov, editable) : ''}
            ${d.quarterly && !d.legacy ? '' : d.legacy ? card('Архівний документ', `<p>${esc(data.note || 'Завантажений файл затвердженого документа.')}</p>`) : card('Суми за статтями (грн з коп.)', `<div class="table-responsive doc-edit"><table class="table table-sm corp-table align-middle"><thead><tr><th>Код</th><th>Стаття</th><th>За кошторисом</th><th>${d.kind === 'zvit' ? 'Фактично' : 'Фактичне виконання'}</th></tr></thead><tbody>
              <tr><td></td><td>Залишок бюджетних коштів на ${inp('dates|opening', data.dates.opening, { money: false })}</td><td>${inp('opening|plan', data.opening.plan)}</td><td>${inp('opening|fact', data.opening.fact)}</td></tr>
              <tr class="total"><td>I</td><td>ДОХОДИ ВСЬОГО</td><td class="money">${uah(data.totals.income_plan)}</td><td class="money">${uah(data.totals.income_fact)}</td></tr>${rowsHtml('income')}
              <tr class="total"><td>II</td><td>ВИТРАТИ ВСЬОГО</td><td class="money">${uah(data.totals.expense_plan)}</td><td class="money">${uah(data.totals.expense_fact)}</td></tr>${rowsHtml('expense')}
              <tr class="total"><td></td><td>Залишок бюджетних коштів на ${inp('dates|closing', data.dates.closing, { money: false })}</td><td>${inp('closing|plan', data.closing.plan)}</td><td>${inp('closing|fact', data.closing.fact)}</td></tr>
            </tbody></table></div>`)}
            ${d.legacy || d.quarterly ? '' : card('Реквізити та підписанти', `<div class="row g-2 doc-edit">
              ${d.kind === 'zvit' ? `<div class="col-md-6"><label class="form-label small mb-0">Заголовок періоду</label>${inp('dates|title', data.dates.title, { money: false })}</div><div class="col-md-6"><label class="form-label small mb-0">Баланс на</label>${inp('dates|balance_sheet', data.dates.balance_sheet, { money: false })}</div>`
                : `<div class="col-md-3"><label class="form-label small mb-0">Півріччя</label>${inp('dates|title_half', data.dates.title_half, { money: false })}</div><div class="col-md-3"><label class="form-label small mb-0">Рік</label>${inp('dates|title_year', data.dates.title_year, { money: false })}</div><div class="col-md-6"><label class="form-label small mb-0">Дата Конференції (затвердження)</label>${editable ? `<input type="date" class="form-control form-control-sm" data-path="dates|conference" value="${esc(data.dates.conference || '')}">` : esc(data.dates.conference_text)}</div>`}
              <div class="col-md-8"><label class="form-label small mb-0">Адреса</label>${inp('header|address', data.header.address, { money: false })}</div>
              <div class="col-md-4"><label class="form-label small mb-0">Телефон</label>${inp('header|phone', data.header.phone, { money: false })}</div>
              ${d.kind === 'kosht' ? `<div class="col-md-6"><label class="form-label small mb-0">Розрахунковий рахунок</label>${inp('header|iban', data.header.iban, { money: false })}</div><div class="col-md-6"><label class="form-label small mb-0">Банк</label>${inp('header|bank', data.header.bank, { money: false })}</div>`
                : `<div class="col-md-4"><label class="form-label small mb-0">Працюючих членів Профспілки</label>${inp('header|members_working', data.header.members_working, { money: false })}</div><div class="col-md-4"><label class="form-label small mb-0">Баланс: 311 Поточні рахунки</label>${inp('balance_sheet|assets|311', data.balance_sheet?.assets?.['311'])}</div><div class="col-md-4"><label class="form-label small mb-0">Баланс: 481 Цільове фінансування</label>${inp('balance_sheet|liabilities|481', data.balance_sheet?.liabilities?.['481'])}</div>`}
              <div class="col-md-6"><label class="form-label small mb-0">Голова (з ЄДР)</label>${inp('signers|director|name', data.signers.director.name, { money: false })}</div>
              <div class="col-md-6"><label class="form-label small mb-0">Головний бухгалтер</label>${inp('signers|finance_director|name', data.signers.finance_director.name, { money: false })}</div>
            </div>`)}
          </div>
          <div class="col-xl-4">
            ${card('Файли', `${files || '<div class="small-note">Файли ще не сформовано.</div>'}${canEd && !locked ? `<hr><label class="form-label small">Замінити файл вручну (якщо потрібно виправити форму)</label><input type="file" class="form-control form-control-sm" id="manual-file" accept=".pdf,.xlsx,.xls,.docx"><button class="btn btn-sm btn-outline-secondary mt-2" id="manual-up">Завантажити</button>` : ''}`)}
            ${d.files.some((f) => f.fmt === 'pdf') ? card('Попередній перегляд', `<div class="doc-preview"><img alt="Сторінка 1" src="${fileUrl(`reports/${id}/preview.png`)}?t=${Date.now()}"></div>`) : ''}
            ${d.legacy ? '' : card('Перевірки', `<ul class="check-list small mb-0">${(data.checks || []).map((c) => `<li class="${c.ok ? 'ok' : c.level}">${esc(c.name)}${c.detail && !c.ok ? `<div class="muted">${esc(c.detail)}</div>` : ''}</li>`).join('')}</ul>`)}
            ${card('Підписання', `${sigs.length ? `<table class="table table-sm small"><tbody>${sigs.map((s) => `<tr><td>${sigRole[s.role]}</td><td>${s.status === 'signed' ? `<span class="pos">підписано</span> ${esc(s.signer_name || '')} <span class="muted">${dt(s.signed_at)}</span>` : esc({ pending: 'очікує', expired: 'прострочено', rejected: 'відхилено' }[s.status] || s.status)}</td><td>${esc(s.method === 'monokep' ? 'monoКЕП' : 'вручну')}</td></tr>`).join('')}</tbody></table>` : '<div class="small-note">Документ ще не надсилався на підпис.</div>'}
              ${deeplink && ['signing', 'partially_signed'].includes(d.status) ? `<div class="d-flex gap-3 align-items-center"><div class="qr"><img alt="QR" src="${fileUrl('qr')}?text=${encodeURIComponent(deeplink)}" width="160" height="160"></div><div class="small">Відскануйте QR телефоном із застосунком monobank або відкрийте <a href="${esc(deeplink)}" target="_blank" rel="noopener">посилання</a>. Дійсне 72 год.</div></div>` : ''}
              ${canEd && ['signing', 'partially_signed'].includes(d.status) ? `<hr><div class="small mb-1">Завантажити підписаний PDF — лише PAdES-B-LTA (czo.gov.ua/sign або id.gov.ua/sign → формат PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»). Другий підписант може підписати вже підписаний PDF.</div><div class="input-group input-group-sm mb-1"><select class="form-select" id="sig-role"><option value="director">Голова</option><option value="finance_director">Головний бухгалтер</option></select><input class="form-control" id="sig-name" placeholder="ПІБ підписанта"></div><input type="file" class="form-control form-control-sm" id="sig-file" accept=".pdf,application/pdf"><button class="btn btn-sm btn-outline-success mt-2" id="sig-up">Завантажити підпис</button>` : ''}`)}
            ${card('Історія змін', `<ul class="small mb-0 ps-3">${(d.audit || []).slice(0, 15).map((a) => `<li>${dt(a.ts)} — ${esc(a.actor)}: ${esc(a.action)}</li>`).join('') || '<li>—</li>'}</ul>`)}
          </div>
        </div>`;
      $('#back').addEventListener('click', () => { this.current = null; this.render(); });
      const collect = () => {
        const changes = {};
        $$('[data-path]', t).forEach((el) => {
          const p = el.dataset.path; const v = el.value.trim();
          const orig = p.split('|').reduce((o, k) => (o == null ? o : o[k]), data);
          const isMoney = /^(rows|opening|closing|balance_sheet)\|/.test(p);
          const norm = isMoney ? (v === '' ? null : Number(v.replace(/\s/g, '').replace(',', '.'))) : v;
          if (isMoney && v !== '' && Number.isNaN(norm)) throw new Error(`Некоректна сума: ${v}`);
          const same = isMoney ? (norm === null ? orig == null : orig != null && Math.abs(norm - orig) < 0.005) : String(orig ?? '') === norm;
          if (!same) changes[p] = norm === null ? '' : norm;
        });
        return changes;
      };
      $('#save')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const ch = collect(); if (!Object.keys(ch).length) { toast('Змін немає', 'info'); return; }
        await api(`reports/${id}`, { method: 'PATCH', body: { changes: ch } }); this.render();
      }, 'Збережено, файли переформовано'));
      $$('[data-reset]', t).forEach((b) => b.addEventListener('click', () => act(b, async () => { await api(`reports/${id}`, { method: 'PATCH', body: { changes: { [b.dataset.reset]: null } } }); this.render(); })));
      $('#rerender')?.addEventListener('click', (e) => act(e.currentTarget, () => api(`reports/${id}/render`, { method: 'POST' }), 'Файли сформовано').then(() => this.render()));
      const sendSign = (method) => (e) => {
        const pair = method === 'monokep' ? 'Документ буде надіслано на підпис Голові та Головному бухгалтеру через monoКЕП (посилання прийде на e-mail, а QR — тут).' : 'PDF буде надіслано e-mail і в Strike Голові та Головному бухгалтеру. Підписати потрібно у форматі PAdES-B-LTA (czo.gov.ua/sign або id.gov.ua/sign) і завантажити підписаний PDF сюди.';
        modal('Надіслати на підпис', `<p>${pair}</p>${d.quarterly ? '' : '<div class="form-check"><input class="form-check-input" type="checkbox" id="with-pair" checked><label class="form-check-label" for="with-pair">Додати парний документ того ж пакета (Звіт + Кошторис), якщо він готовий</label></div>'}`, [
          { label: 'Скасувати' },
          { label: 'Надіслати', cls: 'btn-warning', onClick: async (back) => {
            const ids = [id];
            if (back.querySelector('#with-pair')?.checked) {
              const list = (await api('reports')).documents;
              const other = list.find((x) => x.kind !== d.kind && ['draft', 'generated'].includes(x.status) && x.id !== id && !x.legacy && (d.kind === 'zvit' ? (x.year * 2 + x.half) === (d.year * 2 + d.half) + 1 : (x.year * 2 + x.half) === (d.year * 2 + d.half) - 1));
              if (other) ids.push(other.id);
            }
            const res = await api('reports/sign', { method: 'POST', body: { doc_ids: ids, method } }); toast(res.strike?.length ? `Надіслано на підпис в особисті повідомлення Strike: ${res.strike.join(', ')}` : res.mail ? 'Надіслано на підпис поштою' : 'Документи на підписі — Strike не підключено, передайте PDF підписантам вручну', res.strike?.length || res.mail ? 'ok' : 'info'); this.render();
          } }]);
      };
      $('#sign-mono')?.addEventListener('click', sendSign('monokep'));
      $('#sign-manual')?.addEventListener('click', sendSign('manual'));
      $('#check-sign')?.addEventListener('click', (e) => act(e.currentTarget, () => api(`reports/${id}/signatures/check`, { method: 'POST' }), 'Статус оновлено').then(() => this.render()));
      $('#cancel-sign')?.addEventListener('click', (e) => { if (confirm('Скасувати запит на підпис?')) act(e.currentTarget, () => api(`reports/${id}/cancel-signing`, { method: 'POST' }), 'Скасовано').then(() => this.render()); });
      $('#newver')?.addEventListener('click', (e) => act(e.currentTarget, async () => { const n = await api(`reports/${id}/new-version`, { method: 'POST' }); this.current = n.id; this.render(); }, 'Створено нову редакцію'));
      $('#paper')?.addEventListener('click', () => modal('Документ затверджено й підписано на папері', '<p class="small">Використовуйте, якщо документ (напр. Кошторис попереднього періоду) уже затверджено Конференцією і підписано власноруч. Суми з нього підставлятимуться у пов\'язані документи.</p><label class="form-label small mb-0">Скан підписаного документа (необов\'язково)</label><input type="file" class="form-control form-control-sm" id="pp-file"><label class="form-label small mb-0 mt-2">Примітка (напр. протокол № і дата)</label><input class="form-control form-control-sm" id="pp-note">', [
        { label: 'Скасувати' }, { label: 'Затвердити', cls: 'btn-success', onClick: async (b) => {
          const fdx = new FormData(); fdx.append('note', b.querySelector('#pp-note').value); const f = b.querySelector('#pp-file').files[0]; if (f) fdx.append('file', f);
          await api(`reports/${id}/approve-paper`, { method: 'POST', form: fdx }); toast('Документ затверджено'); this.render();
        } }]));
      $('#void')?.addEventListener('click', (e) => { if (confirm('Анулювати документ?')) act(e.currentTarget, () => api(`reports/${id}/void`, { method: 'POST' }), 'Анульовано').then(() => { this.current = null; this.render(); }); });
      $('#manual-up')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const f = $('#manual-file').files[0]; if (!f) throw new Error('Оберіть файл');
        const fd = new FormData(); fd.append('file', f); await api(`reports/${id}/upload`, { method: 'POST', form: fd }); this.render();
      }, 'Файл завантажено'));
      $('#sig-up')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const f = $('#sig-file').files[0]; if (!f) throw new Error('Оберіть підписаний PDF (PAdES-B-LTA)');
        const fd = new FormData(); fd.append('role', $('#sig-role').value); fd.append('signer_name', $('#sig-name').value); fd.append('file', f);
        await api(`reports/${id}/signatures/upload`, { method: 'POST', form: fd }); this.render();
      }, 'Підпис додано'));
    },
    quarterlyBody(d, data, ov, editable) {
      const has = (p) => Object.prototype.hasOwnProperty.call(ov, p);
      const ta = (path, val, rows = 4) => (editable
        ? `<div class="mb-2 ${has(path) ? 'overridden' : ''}"><textarea class="form-control form-control-sm ${has(path) ? 'overridden' : ''}" data-path="${path}" rows="${rows}">${esc(val || '')}</textarea>${has(path) ? `<button class="btn btn-sm btn-link p-0" data-reset="${path}">↺ повернути автоматичний текст</button>` : ''}</div>`
        : `<p class="small">${esc(val || '')}</p>`);
      const cell = (path, val, short = false, cpl = 34) => {
        if (!editable) return esc(val || '');
        const o = has(path) ? 'overridden' : '';
        if (short) return `<input class="form-control form-control-sm ${o}" data-path="${path}" value="${esc(val || '')}" style="text-align:left;min-width:0">`;
        const rows = Math.min(7, Math.max(2, Math.ceil(String(val || '').length / cpl)));
        return `<textarea class="form-control form-control-sm ${o}" data-path="${path}" rows="${rows}">${esc(val || '')}</textarea>`;
      };
      const evRows = (list) => list.map((o) => `<tr class="${o.flag === 'overdue' ? 'neg' : ''}"><td>${esc(o.title)}<div class="muted small">${esc(o.basis)}</div></td><td>${esc(o.period)}</td><td>${esc(o.due)}</td><td class="small">${esc(o.responsible)}</td><td>${esc(o.status)}</td></tr>`).join('');
      const link = `<a href="${CFG.base}/corp/risks" class="small">Відкрити «Ризик-аналітика → Реєстр»</a>`;
      if (d.kind === 'compliance') {
        const sm = data.summary;
        return card('Загальні положення', ta('text|intro', data.text.intro, 5))
          + card(`Виконання зобов'язань · ${esc(data.label)}`, `<div class="corp-kpis sm mb-2">
              <div class="corp-kpi"><div class="lbl">Строків</div><div class="val">${sm.total}</div></div><div class="corp-kpi"><div class="lbl">Вчасно</div><div class="val pos">${sm.filed_on_time}</div></div>
              <div class="corp-kpi"><div class="lbl">Із запізненням</div><div class="val ${sm.late ? 'neg' : ''}">${sm.late}</div></div><div class="corp-kpi"><div class="lbl">Прострочено</div><div class="val ${sm.overdue ? 'neg' : ''}">${sm.overdue}</div></div></div>
            <div class="table-responsive"><table class="table table-sm corp-table small"><thead><tr><th>Зобов'язання</th><th>Період</th><th>Строк</th><th>Відповідальний</th><th>Стан</th></tr></thead><tbody>${evRows(data.obligations) || '<tr><td colspan="5" class="muted">Зобов\'язань у кварталі немає</td></tr>'}</tbody></table></div>
            `)
          + card('Профбюро факультетів — перша лінія', data.bureaus.length ? `<div class="table-responsive"><table class="table table-sm corp-table small"><thead><tr><th>Профбюро</th><th>Голова</th><th class="text-end">Членів</th><th>Ризики</th><th>Обов'язки на наступний квартал</th></tr></thead><tbody>${data.bureaus.map((b) => `<tr><td><b>${esc(b.code)}</b> ${esc(b.name)}</td><td>${esc(b.head || '—')}</td><td class="text-end">${b.members}</td><td>${b.risks.map((r) => `<span class="badge lvl-${({ 'Низький': 'low', 'Помірний': 'medium', 'Високий': 'high', 'Критичний': 'critical' })[r.level] || 'none'}" title="${esc(r.title)}">${esc(r.code)}</span>`).join(' ')}</td><td><ul class="mb-0 ps-3">${b.duties.slice(0, 4).map((x) => `<li>${esc(x)}</li>`).join('')}</ul></td></tr>`).join('')}</tbody></table></div>` : `<div class="small-note">Профбюро ще не внесено. ${link}</div>`)
          + card('Висновки', ta('text|conclusion', data.text.conclusion, 5));
      }
      return card('Мета і сфера застосування', ta('text|purpose', data.text.purpose, 4))
        + card('Критичні процеси', `<div class="table-responsive doc-edit"><table class="table table-sm corp-table small align-middle" style="table-layout:fixed"><thead><tr><th style="width:20%">Процес</th><th style="width:17%">Власник</th><th style="width:12%;white-space:normal">Макс. перерва</th><th style="width:12%;white-space:normal">Час відновлення</th><th>Порядок відновлення</th></tr></thead><tbody>${Object.entries(data.processes).map(([k, p]) => `<tr><td>${cell(`processes|${k}|name`, p.name, false, 18)}</td><td>${cell(`processes|${k}|owner`, p.owner, false, 16)}</td><td>${cell(`processes|${k}|mtpd`, p.mtpd, false, 10)}</td><td>${cell(`processes|${k}|rto`, p.rto, false, 10)}</td><td>${cell(`processes|${k}|recovery`, p.recovery, false, 34)}</td></tr>`).join('')}</tbody></table></div>`)
        + card('Сценарії порушень і дії', `<div class="table-responsive doc-edit"><table class="table table-sm corp-table small align-middle" style="table-layout:fixed"><thead><tr><th style="width:30%">Сценарій</th><th>Дії</th><th style="width:20%">Відповідальний</th></tr></thead><tbody>${Object.entries(data.scenarios).map(([k, x]) => `<tr><td>${cell(`scenarios|${k}|title`, x.title, false, 28)}<div class="muted">Ознака: ${esc(x.trigger)}</div></td><td>${cell(`scenarios|${k}|actions`, x.actions, false, 40)}</td><td>${cell(`scenarios|${k}|responsible`, x.responsible, false, 18)}</td></tr>`).join('')}</tbody></table></div>`)
        + card('Кадрова безперервність профбюро', data.bureaus.length ? data.bureaus.map((b) => `<div class="fw-semibold mt-2">${esc(b.code)} · ${esc(b.name)} <span class="muted small">— членів ${b.members}; очікувані виходи: за бажанням ≈ ${b.exp_voluntary}, випуск ≈ ${b.exp_graduation}</span></div><table class="table table-sm corp-table small mb-1"><thead><tr><th>Посада</th><th>Виконавець</th><th>Курс</th><th>Резерв</th><th>Ризик вакансії</th><th>Дія</th></tr></thead><tbody>${b.positions.map((p) => `<tr><td>${esc(p.position)}${p.critical ? ' <span class="badge text-bg-secondary">ключова</span>' : ''}</td><td>${esc(p.holder)}</td><td>${esc(p.course)}</td><td>${esc(p.reserve)}</td><td class="${p.risk.startsWith('випуск') || p.risk === 'вакантна' ? 'neg' : ''}">${esc(p.risk)}</td><td>${esc(p.action)}</td></tr>`).join('')}</tbody></table>`).join('') + `` : `<div class="small-note">Профбюро ще не внесено. ${link}</div>`)
        + card('Тестування і перегляд плану', ta('text|review', data.text.review, 3));
    },
    async archive(t) {
      const r = await api('archive');
      t.innerHTML = `${card('Затверджені та підписані документи', r.documents.length ? `<div class="table-responsive"><table class="table table-sm corp-table align-middle"><thead><tr><th>Документ</th><th>Період</th><th>Ред.</th><th>Підписи</th><th>Файли</th><th></th></tr></thead><tbody>${r.documents.map((d) => `<tr><td><b>${KIND[d.kind]}</b>${d.legacy ? ' <span class="badge text-bg-light">завантажено</span>' : ''}</td><td>${esc(d.period)}</td><td>v${d.version}</td><td class="small">${d.signatures.map((s) => `${s.role === 'director' ? 'Голова' : 'Гол. бухгалтер'}: ${esc(s.signer_name || '✓')} (${dt(s.signed_at)})`).join('<br>') || '—'}</td><td>${d.files.map((f) => `<a class="me-2" href="${fileUrl(`reports/${d.id}/files/${f.id}`)}" target="_blank" rel="noopener">${esc(f.fmt.toUpperCase())}</a>`).join('')}</td><td><button class="btn btn-sm btn-outline-secondary" data-open="${d.id}">Відкрити</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="small-note">Архів порожній.</div>')}
        ${r.can_finance ? card('Додати до архіву затверджений документ', `<div class="row g-2 align-items-end"><div class="col-auto"><label class="form-label small mb-0">Тип</label><select class="form-select form-select-sm" id="a-kind"><option value="zvit">Звіт</option><option value="kosht">Кошторис</option></select></div><div class="col-auto"><label class="form-label small mb-0">Період</label><select class="form-select form-select-sm" id="a-per">${this.periodOptions()}</select></div><div class="col"><label class="form-label small mb-0">Примітка (напр. протокол Конференції)</label><input class="form-control form-control-sm" id="a-note"></div><div class="col-12 col-md-auto"><input type="file" class="form-control form-control-sm" id="a-file"></div><div class="col-auto"><button class="btn btn-sm btn-primary" id="a-up">Додати</button></div></div>`) : ''}`;
      $$('[data-open]', t).forEach((b) => b.addEventListener('click', () => { this.tab = 'docs'; this.current = +b.dataset.open; this.render(); }));
      $('#a-up')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const f = $('#a-file').files[0]; if (!f) throw new Error('Оберіть файл');
        const fd = new FormData(); fd.append('kind', $('#a-kind').value); fd.append('period', $('#a-per').value); fd.append('note', $('#a-note').value); fd.append('file', f);
        await api('archive/upload', { method: 'POST', form: fd }); this.render();
      }, 'Додано до архіву'));
    },
    async signers(t) {
      const [o, mk] = await Promise.all([api('org'), api('monokep')]); const org = o.org; const fd = o.finance_director || {};
      const ro = IS_DIRECTOR ? '' : 'disabled';
      t.innerHTML = `<div class="grid-2">
        ${card('Голова (з ЄДР за кодом 35991611)', `
          <div class="fs-5 fw-semibold">${esc(org.director_display)}</div>
          <div class="small-note mb-2">${esc(org.head_raw)} · ${esc(org.head_role || 'керівник')}${org.head_since ? `, з ${esc(org.head_since)}` : ''}<br>E-mail облікового запису Голови: <b>${esc(org.director_email)}</b></div>
          ${o.error ? `<div class="alert alert-warning py-1 small">Останню перевірку ЄДР не виконано: ${esc(o.error.error)}</div>` : ''}
          <div class="small mb-2">Адреса: ${esc(org.address)}<br>Телефон: ${esc(org.phone)}</div>
          <button class="btn btn-sm btn-outline-primary" id="edr">Перевірити ЄДР зараз</button>
          ${IS_DIRECTOR ? `<details class="mt-2"><summary class="small">Ручне уточнення (якщо реєстр недоступний)</summary><div class="row g-2 mt-1"><div class="col-12"><input class="form-control form-control-sm" id="m-dir" placeholder="ПІБ керівника (як у ЄДР)" value="${esc(org.manual?.director_name || '')}"></div><div class="col-12"><input class="form-control form-control-sm" id="m-addr" placeholder="Адреса" value="${esc(org.manual?.address || '')}"></div><div class="col-6"><input class="form-control form-control-sm" id="m-phone" placeholder="Телефон" value="${esc(org.manual?.phone || '')}"></div><div class="col-6"><input class="form-control form-control-sm" id="m-iban" placeholder="IBAN" value="${esc(org.manual?.iban || '')}"></div></div><button class="btn btn-sm btn-outline-secondary mt-2" id="m-save">Зберегти уточнення</button></details>` : ''}`)}
        ${card('Головний бухгалтер', `
          ${IS_DIRECTOR ? '' : ''}
          <div class="row g-2">
            <div class="col-12"><label class="form-label small mb-0">Прізвище, ім'я, по батькові</label><input class="form-control form-control-sm" id="fd-name" value="${esc(fd.full_name || '')}" ${ro}></div>
            <div class="col-md-6"><label class="form-label small mb-0">E-mail (для надсилання на підпис)</label><input class="form-control form-control-sm" id="fd-email" type="email" value="${esc(fd.email || '')}" ${ro}></div>
            <div class="col-md-6"><label class="form-label small mb-0">Телефон</label><input class="form-control form-control-sm" id="fd-phone" value="${esc(fd.phone || '')}" ${ro}></div>
            <div class="col-md-6"><label class="form-label small mb-0">РНОКПП (для звірки підпису КЕП)</label><input class="form-control form-control-sm" id="fd-tin" value="${esc(fd.tin || '')}" ${ro} maxlength="10"></div>
            <div class="col-md-6"><label class="form-label small mb-0">Обіймає посаду з</label><input class="form-control form-control-sm" id="fd-since" type="date" value="${esc(fd.since || '')}" ${ro}></div>
          </div>
          <div class="small-note mt-2">У документах: <b>${esc(o.finance_director_display || '—')}</b>.</div>
          ${IS_DIRECTOR ? '<button class="btn btn-sm btn-primary mt-2" id="fd-save">Зберегти</button>' : ''}`)}
      </div>
      ${card('Підписання через monoКЕП (API)', `<div class="alert alert-warning small py-1 mb-2">Надсилання на підпис через API monoКЕП вимкнено: monobank повертає окремий CAdES-підпис геша, а для архіву потрібен PAdES-B-LTA. Ключ і заявку можна зберегти на майбутнє.</div>
        <div class="mb-2">Стан: ${mk.ready ? '<span class="badge text-bg-success">готово</span>' : mk.has_key ? `<span class="badge text-bg-warning">ключ є, реєстрація: ${esc(mk.registration?.status || 'не подано')}</span>` : '<span class="badge text-bg-secondary">не підключено</span>'} ${mk.key_id ? `<span class="small-note">X-Key-Id: ${esc(mk.key_id)}</span>` : ''}</div>
        ${IS_DIRECTOR ? `<div class="d-flex flex-wrap gap-2">${mk.has_key ? '' : '<button class="btn btn-sm btn-outline-primary" id="mk-gen">1. Згенерувати ключ</button>'}${mk.has_key ? '<button class="btn btn-sm btn-outline-primary" id="mk-reg">2. Подати заявку в monobank</button><button class="btn btn-sm btn-outline-secondary" id="mk-chk">3. Перевірити статус</button>' : ''}</div>` : ''}
        ${mk.public_pem ? `<details class="mt-2"><summary class="small">Публічний ключ</summary><pre class="small">${esc(mk.public_pem)}</pre></details>` : ''}
        `)}`;
      $('#edr').addEventListener('click', (e) => act(e.currentTarget, async () => { const r = await api('org/refresh', { method: 'POST' }); if (!r.ok) throw new Error(r.error); toast(Object.keys(r.changed || {}).length ? 'Дані ЄДР змінилися — оновлено' : 'Змін у ЄДР немає'); this.render(); }));
      $('#m-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('org/manual', { method: 'PUT', body: { director_name: $('#m-dir').value, address: $('#m-addr').value, phone: $('#m-phone').value, iban: $('#m-iban').value } }), 'Збережено').then(() => this.render()));
      $('#fd-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('signers/finance-director', { method: 'PUT', body: { full_name: $('#fd-name').value, email: $('#fd-email').value, phone: $('#fd-phone').value, tin: $('#fd-tin').value, since: $('#fd-since').value } }), 'Дані Головного бухгалтера збережено').then(() => this.render()));
      $('#mk-gen')?.addEventListener('click', (e) => act(e.currentTarget, () => api('monokep/keygen', { method: 'POST' }), 'Ключ згенеровано').then(() => this.render()));
      $('#mk-chk')?.addEventListener('click', (e) => act(e.currentTarget, () => api('monokep/check', { method: 'POST' }), 'Статус оновлено').then(() => this.render()));
      $('#mk-reg')?.addEventListener('click', () => modal('Заявка на підключення monoКЕП (Corporate API)', `<div class="row g-2"><div class="col-12"><label class="form-label small mb-0">Назва сервісу</label><input class="form-control form-control-sm" id="r-name" value="ППОС ОНЕУ — звітність"></div><div class="col-12"><label class="form-label small mb-0">Опис</label><input class="form-control form-control-sm" id="r-desc" value="Підписання фінансової звітності первинної профспілкової організації (ЄДРПОУ 35991611)"></div><div class="col-md-6"><label class="form-label small mb-0">Контактна особа</label><input class="form-control form-control-sm" id="r-person" value="${esc(org.director_display)}"></div><div class="col-md-6"><label class="form-label small mb-0">Телефон</label><input class="form-control form-control-sm" id="r-phone" value="${esc(org.phone)}"></div><div class="col-12"><label class="form-label small mb-0">E-mail</label><input class="form-control form-control-sm" id="r-email" value="${esc(org.director_email)}"></div><div class="col-12"><label class="form-label small mb-0">Логотип (PNG/JPEG до 1 МБ)</label><input type="file" class="form-control form-control-sm" id="r-logo" accept="image/png,image/jpeg"></div></div>`, [
        { label: 'Скасувати' }, { label: 'Подати заявку', cls: 'btn-primary', onClick: async (b) => {
          const fdx = new FormData(); fdx.append('name', b.querySelector('#r-name').value); fdx.append('description', b.querySelector('#r-desc').value); fdx.append('contactPerson', b.querySelector('#r-person').value); fdx.append('phone', b.querySelector('#r-phone').value); fdx.append('email', b.querySelector('#r-email').value);
          const logo = b.querySelector('#r-logo').files[0]; if (logo) fdx.append('logo', logo);
          await api('monokep/register', { method: 'POST', form: fdx }); toast('Заявку подано'); this.render();
        } }]));
    },
    async params(t) {
      const s = await api('settings'); const m = s.members || {}; const dd = s.dues_distribution || {};
      const pct = (v) => (v === null || v === undefined || v === '' ? '' : Math.round(v * 1000) / 10);
      t.innerHTML = `<div class="grid-2">
        ${card('Члени Профспілки та внески (для Звіту)', `<div class="row g-2">
          <div class="col-md-6"><label class="form-label small mb-0">Загальна кількість членів</label><input class="form-control form-control-sm" id="p-total" type="number" min="0" value="${esc(m.total ?? '')}"></div>
          <div class="col-md-6"><label class="form-label small mb-0">Сплатили внески</label><input class="form-control form-control-sm" id="p-paid" type="number" min="0" value="${esc(m.paid ?? '')}"></div>
          <div class="col-12"><div class="form-check"><input class="form-check-input" type="checkbox" id="p-auto" ${m.paid_auto ? 'checked' : ''}><label class="form-check-label small" for="p-auto">Якщо поле «Сплатили» порожнє — рахувати платників за банківськими операціями (лише індивідуальні платежі; утримання з стипендії через ОНЕУ не розкладаються на осіб)</label></div></div>
          <div class="col-md-6"><label class="form-label small mb-0">Працюючих членів Профспілки</label><input class="form-control form-control-sm" id="p-work" type="number" min="0" value="${esc(s.members_working ?? 0)}"></div>
          <div class="col-12 small-note">Відсоток у клітинці «Загальна сума зібраних профвнесків» = сплатили / загальна кількість (примітка до шаблону Звіту).</div>
          <div class="col-md-4"><label class="form-label small mb-0">Частка ППО, %</label><input class="form-control form-control-sm" id="p-ppo" value="${pct(dd.ppo)}"></div>
          <div class="col-md-4"><label class="form-label small mb-0">Обласному комітету, %</label><input class="form-control form-control-sm" id="p-obl" value="${pct(dd.oblast)}"></div>
          <div class="col-md-4"><label class="form-label small mb-0">Територіальному, %</label><input class="form-control form-control-sm" id="p-ter" value="${pct(dd.territorial)}"></div>
        </div>${s.can_finance ? '<button class="btn btn-sm btn-primary mt-2" id="p-save">Зберегти</button>' : ''}`)}
        ${card('Дати «Залишок бюджетних коштів на…»', `<div class="form-check"><input class="form-check-input" type="radio" name="dm" id="dm-p" value="period" ${s.date_mode !== 'literal' ? 'checked' : ''}><label class="form-check-label" for="dm-p"><b>За періодом документа</b> (рекомендовано): початок і кінець півріччя, напр. Кошторис на І півріччя 2027 → 01.01.2027 і 01.07.2027.</label></div>
          <div class="form-check mt-2"><input class="form-check-input" type="radio" name="dm" id="dm-l" value="literal" ${s.date_mode === 'literal' ? 'checked' : ''}><label class="form-check-label" for="dm-l"><b>Дослівно за примітками</b>: у листопаді–січні 01.07.хххх / 01.01.хххх, у квітні–липні 01.01.хххх / 01.07.хххх (у примітках Кошторису ці дати збігаються з датами Звіту).</label></div>
          ${s.can_finance ? '<button class="btn btn-sm btn-primary mt-2" id="dm-save">Зберегти</button>' : ''}`)}
        ${card('Шаблони документів', `<p class="small">Використовуються ваші файли «Звіт.xls» і «Кошторис.docx». Щоб змінити форму, завантажте оновлений шаблон із тими самими примітками.</p>${IS_DIRECTOR ? '<div class="input-group input-group-sm mb-2"><span class="input-group-text">Звіт (.xls/.xlsx)</span><input type="file" class="form-control" id="t-zvit" accept=".xls,.xlsx"><button class="btn btn-outline-secondary" id="t-zvit-up">Завантажити</button></div><div class="input-group input-group-sm"><span class="input-group-text">Кошторис (.docx)</span><input type="file" class="form-control" id="t-kosht" accept=".docx"><button class="btn btn-outline-secondary" id="t-kosht-up">Завантажити</button></div>' : ''}`)}
        ${card('Нормативна база', `<ul class="small mb-0">
          <li>Закон України «Про професійні спілки, їх права та гарантії діяльності» № 1045-XIV (ст. 44 — відрахування роботодавця ≥ 0,3% ФОП; дію статті призупинено на час воєнного стану).</li>
          <li>Податковий кодекс України, п. 133.4 — вимоги до неприбуткових організацій; Звіт про використання доходів (прибутків) неприбуткової організації — наказ Мінфіну № 553 від 17.06.2016.</li>
          <li>Закон «Про бухгалтерський облік та фінансову звітність в Україні»; НП(С)БО 25 «Спрощена фінансова звітність»; План рахунків (наказ Мінфіну № 291) — кореспонденції у стовпці «Рахунок Н(с)БО».</li>
          <li>ДСТУ 4163:2020 — реквізити документів; підпис: посада, особистий підпис, <b>Власне ім'я ПРІЗВИЩЕ</b>.</li>
          <li>Закон «Про електронну ідентифікацію та електронні довірчі послуги» — кваліфікований електронний підпис (monoКЕП).</li>
          <li>Тексти законів: <a href="https://zakon.rada.gov.ua/laws/main/index" target="_blank" rel="noopener">zakon.rada.gov.ua</a>.</li></ul>`)}
      </div>`;
      const num = (v) => (v === '' ? null : Number(String(v).replace(',', '.')));
      $('#p-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('settings', { method: 'PUT', body: {
        members: { total: num($('#p-total').value), paid: num($('#p-paid').value), paid_auto: $('#p-auto').checked }, members_working: num($('#p-work').value) || 0,
        dues_distribution: { ppo: $('#p-ppo').value === '' ? null : num($('#p-ppo').value) / 100, oblast: $('#p-obl').value === '' ? null : num($('#p-obl').value) / 100, territorial: $('#p-ter').value === '' ? null : num($('#p-ter').value) / 100 } } }), 'Збережено. Переформуйте документ, щоб застосувати.'));
      $('#dm-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('settings', { method: 'PUT', body: { date_mode: $('input[name=dm]:checked').value } }), 'Збережено'));
      const up = (kind) => (e) => act(e.currentTarget, async () => { const f = $(`#t-${kind}`).files[0]; if (!f) throw new Error('Оберіть файл'); const fd = new FormData(); fd.append('file', f); await api(`templates/${kind}`, { method: 'POST', form: fd }); }, 'Шаблон оновлено');
      $('#t-zvit-up')?.addEventListener('click', up('zvit')); $('#t-kosht-up')?.addEventListener('click', up('kosht'));
    },
  };

  // ------------------------------------------------------------------ сторінка: Налаштування ППОС
  const Settings = {
    async render() {
      const [st, sy, rules, audit] = await Promise.all([api('status'), api('sync'), api('rules'), api('audit').catch(() => [])]);
      const runRow = (r) => `<tr><td>${dt(r.started_at)}</td><td>${esc({ mono: 'monobank', oschad: 'Ощадбанк', mirror: 'VNESOK', edr: 'ЄДР' }[r.kind] || r.kind)}</td><td>${esc({ schedule: 'за розкладом', manual: 'вручну', startup: 'під час запуску' }[r.trigger] || r.trigger || '')}</td><td>${r.status === 'ok' ? '<span class="pos">успішно</span>' : r.status === 'running' ? 'виконується' : `<span class="neg">${esc(r.status)}</span>`}</td><td class="small">${esc(r.message || '')}</td></tr>`;
      const v = st.oschad?.verify;
      const cats = [...rules.categories.income, ...rules.categories.expense, ...rules.categories.special];
      root.innerHTML = `<div class="grid-2">
        ${card('monobank · рахунок ППОС ОНЕУ', `<div class="small mb-2">Рахунок ${esc(sy.account?.iban || '—')} · баланс у банку: <b>${uah(sy.account?.balance)}</b><br>Останнє оновлення: ${sy.mono ? dt(sy.mono.at) : 'ще не було'} · наступне: ${sy.next ? dt(sy.next) : 'під час найближчої перевірки'} (кожні ${st.mono.every_days} днів)${sy.opening ? `<br>Вхідний залишок рахунку визначено автоматично: ${uah(sy.opening.amount)} на ${esc(sy.opening.date)}` : ''}</div>
          ${sy.balance_diff ? `<div class="alert alert-warning py-1 small">Розбіжність із банком: у банку ${uah(sy.balance_diff.bank)}, у VNESOK ${uah(sy.balance_diff.firefly)} (різниця ${uah(sy.balance_diff.diff, true)}). Можливі незавершені операції (холди) або ручні правки.</div>` : ''}
          ${st.mono.token_configured ? '' : '<div class="alert alert-warning py-1 small">monobank не підключено.</div>'}
          ${CAN_EDIT ? '<button class="btn btn-sm btn-primary" id="s-mono"><i class="bi bi-arrow-repeat"></i> Синхронізувати зараз</button>' : ''}`)}
        ${card('Ощадбанк · архів закритого рахунку', v ? `<div class="small">Рахунок ${esc(st.oschad.account)} · ${esc(st.oschad.period)}<br>Операцій: <b>${v.operations}</b> · дебет ${uah(v.debit)} · кредит ${uah(v.credit)} · вихідний залишок ${uah(v.closing_calc)} ${v.ok ? '<span class="badge text-bg-success">звірено з випискою</span>' : '<span class="badge text-bg-danger">розбіжність</span>'}</div>` : '<div class="small-note">Архів ще не імпортовано.</div>',
          {})}
        ${card('Підключення до VNESOK', `<div class="small mb-2">Записи в VNESOK: ${st.firefly.token ? '<span class="badge text-bg-success">підключено</span>' : '<span class="badge text-bg-warning">немає токена</span>'} · джерело аналітики: <b>${st.ledger_source === 'firefly' ? 'VNESOK' : 'імпорт банку (ще не записано)'}</b> · операцій у черзі: ${st.staging.unpushed} з ${st.staging.total}${st.mirror_refreshed_at ? ` · перечитано ${dt(st.mirror_refreshed_at)}` : ''}</div>
          
          ${CAN_EDIT ? '<div class="input-group input-group-sm"><input class="form-control" id="s-pat" placeholder="Personal Access Token VNESOK"><button class="btn btn-outline-primary" id="s-pat-save">Підключити</button><button class="btn btn-outline-secondary" id="s-push">Записати і перечитати</button></div>' : ''}`)}
        ${card('ШІ, сповіщення й підпис', `<div class="small">ШІ: <b>${esc(st.ai.provider)}</b>${st.ai.model ? ` · модель ${esc(st.ai.model)}` : ''}${st.ai.base_url ? ` · ${esc(st.ai.base_url)}` : ''}<br>Сповіщення й документи на підпис: бот <b>Strike</b> в особисті повідомлення${st.notify?.strike_configured === false ? ' — <span class="neg">Strike не підключено</span>' : ''}${st.mail ? ' (і пошта SMTP)' : ' (пошту вимкнено)'}<br>Підпис: лише PAdES-B-LTA (czo.gov.ua/sign, id.gov.ua/sign); підписаний PDF завантажується у «Звітність».</div>`)}
        ${card('Доступ і права', `<table class="table table-sm corp-table mb-2"><tbody>
            <tr><td class="small"><b>Голова</b><div class="muted">закріплено</div></td><td class="small">${esc(st.access?.director || '—')} — усе, зокрема Звіт, Кошторис, ризик-аналітика й ці налаштування</td></tr>
            <tr><td class="small"><b>Головний бухгалтер</b><div class="muted">закріплено</div></td><td class="small">${esc(st.access?.finance_director_name || '')} ${esc(st.access?.finance_director || 'не внесено («Звітність → Підписанти»)')} — Звіт, Кошторис, ризик-аналітика</td></tr>
            <tr><td class="small"><b>Квартальні документи</b><div class="muted">динамічне право</div></td><td class="small">${(st.access?.editors || []).map(esc).join(', ') || 'немає'} — «Комплаєнс», «План безперервності»</td></tr>
            <tr><td class="small"><b>Решта</b></td><td class="small">перегляд</td></tr></tbody></table>
          <div class="small-note">Квартальні документи можна передати чи надати іншій особі в SPILKA: «Права доступу» (Голова або поточний власник права). VNESOK отримує зміни разом із реєстром (щогодини)${st.access?.rights_at ? `; останні — ${dt(st.access.rights_at)}` : ''}.${(st.access?.env_editors || []).length ? ` Також із .env (CORP_EDITOR_EMAILS): ${st.access.env_editors.map(esc).join(', ')}.` : ''}</div>`)}
      </div>
      ${card('Відповідність категорій VNESOK статтям Звіту/Кошторису', `<div class="table-responsive"><table class="table table-sm corp-table"><thead><tr><th>Категорія</th><th>Стаття</th></tr></thead><tbody>${Object.entries(rules.category_map).map(([c, a]) => `<tr><td>${esc(c)}</td><td><select class="form-select form-select-sm" data-cat="${esc(c)}" ${IS_DIRECTOR ? '' : 'disabled'}>${[...rules.articles.map((x) => [x.key, `${x.code || '—'} ${x.title}`]), ['excluded', 'Не враховувати (технічні)'], ['unallocated', 'Не розподілено']].map(([k, l]) => `<option value="${esc(k)}" ${k === a ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></td></tr>`).join('')}</tbody></table></div>${IS_DIRECTOR ? '<button class="btn btn-sm btn-primary" id="s-map">Зберегти відповідність</button>' : ''}`)}
      ${card('Правила автоматичної категоризації (JSON)', `
        <textarea class="form-control code" id="s-rules" ${IS_DIRECTOR ? '' : 'readonly'}>${esc(JSON.stringify(rules.rules, null, 1))}</textarea>
        ${IS_DIRECTOR ? '<div class="mt-2 d-flex gap-2"><button class="btn btn-sm btn-primary" id="s-rules-save">Зберегти правила</button><button class="btn btn-sm btn-outline-secondary" id="s-rules-def">Відновити типові</button><button class="btn btn-sm btn-outline-secondary" id="s-recat">Перекатегоризувати незаписані</button></div>' : ''}`)}
      ${card('Журнал синхронізацій', `<div class="table-responsive"><table class="table table-sm corp-table"><thead><tr><th>Початок</th><th>Джерело</th><th>Запуск</th><th>Результат</th><th>Повідомлення</th></tr></thead><tbody>${sy.runs.map(runRow).join('') || '<tr><td colspan="5">—</td></tr>'}</tbody></table></div>`)}
      ${card('Журнал дій', `<div class="table-responsive" style="max-height:320px;overflow:auto"><table class="table table-sm corp-table"><tbody>${(audit || []).map((a) => `<tr><td class="small">${dt(a.ts)}</td><td class="small">${esc(a.actor)}</td><td class="small">${esc(a.action)}</td><td class="small">${esc(a.object || '')}</td></tr>`).join('')}</tbody></table></div>`)}`;
      $('#s-mono')?.addEventListener('click', (e) => act(e.currentTarget, () => api('sync/mono', { method: 'POST' }), 'Синхронізацію запущено').then(() => setTimeout(() => this.render(), 15000)));
      $('#s-pat-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('firefly/token', { method: 'POST', body: { token: $('#s-pat').value.trim() } }), 'Підключено').then(() => this.render()));
      $('#s-push')?.addEventListener('click', (e) => act(e.currentTarget, () => api('sync/firefly', { method: 'POST' }), 'Виконано').then(() => this.render()));
      $('#s-map')?.addEventListener('click', (e) => act(e.currentTarget, () => api('rules', { method: 'PUT', body: { category_map: Object.fromEntries($$('[data-cat]').map((s) => [s.dataset.cat, s.value])) } }), 'Збережено'));
      $('#s-rules-save')?.addEventListener('click', (e) => act(e.currentTarget, () => { let r; try { r = JSON.parse($('#s-rules').value); } catch (x) { throw new Error(`JSON: ${x.message}`); } return api('rules', { method: 'PUT', body: { rules: r } }); }, 'Правила збережено'));
      $('#s-rules-def')?.addEventListener('click', () => { $('#s-rules').value = JSON.stringify(rules.default, null, 1); toast('Типові правила підставлено — натисніть «Зберегти»', 'info'); });
      $('#s-recat')?.addEventListener('click', (e) => act(e.currentTarget, async () => { const r = await api('rules/recategorize', { method: 'POST' }); toast(`Змінено: ${r.changed_unpushed}. ${r.note}`, 'info'); }));
    },
  };

  // ------------------------------------------------------------------ сторінка: Інвентар
  const Inventory = {
    tab: 'journal', data: null, editId: null, prefill: null, q: '', status: 'active', closed: null, open: new Set(), page: 1,
    async render() {
      root.innerHTML = `
        <ul class="nav nav-tabs corp-tabs">${[['journal', 'Журнал обліку'], ['form', 'Заповнення'], ['doc', 'Документ'], ['groups', 'Групи та параметри']].map(([k, l]) => `<li class="nav-item"><a href="#" class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul>
        <div id="tab"><div class="text-muted p-3"><span class="spinner-border spinner-border-sm"></span></div></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); this.tab = a.dataset.tab; this.render(); }));
      const t = $('#tab');
      try {
        this.data = await api('inventory');
        if (this.tab === 'journal') this.journal(t);
        else if (this.tab === 'form') await this.form(t);
        else if (this.tab === 'doc') this.doc(t);
        else this.groups(t);
      } catch (e) { t.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
    },
    go(tab, editId = null, prefill = null) { this.tab = tab; this.editId = editId; this.prefill = prefill; this.render(); window.scrollTo(0, 0); },
    fmtD: (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : ''),
    qty: (v) => (v === null || v === undefined ? '—' : (Number.isInteger(v) ? String(v) : nf.format(v))),
    gLabel: (g) => `${g.code ? `${esc(g.code)} · ` : ''}${esc(g.name)}`,
    match(i) {
      if (this.status === 'active' && i.written_off) return false;
      if (this.status === 'off' && !i.written_off) return false;
      if (!this.q) return true;
      const s = `${i.name} ${i.nomenclature || ''} ${i.location || ''} ${i.unit || ''} ${i.note || ''}`.toLowerCase();
      return this.q.toLowerCase().split(/\s+/).every((w) => s.includes(w));
    },

    // ---------------- Журнал
    saveClosed() { try { localStorage.setItem('corp.inv.closed', JSON.stringify([...this.closed])); } catch { /* сховище недоступне */ } },
    journal(t) {
      const d = this.data; const m = d.meta; const tot = d.totals;
      if (!this.closed) {
        let saved = null; try { saved = JSON.parse(localStorage.getItem('corp.inv.closed') || 'null'); } catch { /* */ }
        this.closed = new Set(Array.isArray(saved) ? saved : d.groups.map((g) => g.id));
      }
      const off = d.groups.reduce((n, g) => n + g.items.filter((i) => i.written_off).length, 0);
      t.innerHTML = `
        <div class="corp-toolbar">
          <input class="form-control form-control-sm w-auto" id="iq" placeholder="Пошук: назва, номер, місце…" value="${esc(this.q)}" style="min-width:260px">
          <select class="form-select form-select-sm w-auto" id="ist"><option value="active" ${this.status === 'active' ? 'selected' : ''}>На обліку</option><option value="all" ${this.status === 'all' ? 'selected' : ''}>Усі позиції</option><option value="off" ${this.status === 'off' ? 'selected' : ''}>Списані</option></select>
          <button class="btn btn-sm btn-outline-secondary" id="iexp" title="Розгорнути всі групи"><i class="bi bi-arrows-expand"></i> Розгорнути</button><button class="btn btn-sm btn-outline-secondary" id="icol" title="Згорнути всі групи і позиції"><i class="bi bi-arrows-collapse"></i> Згорнути</button>
          <span class="corp-spacer"></span>
          <a class="btn btn-sm btn-outline-secondary" href="${fileUrl('inventory/export/xlsx')}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-excel"></i> XLSX</a>
          <a class="btn btn-sm btn-outline-secondary" href="${fileUrl('inventory/export/pdf')}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-pdf"></i> PDF</a>
          ${CAN_EDIT ? '<button class="btn btn-sm btn-primary" id="iadd"><i class="bi bi-plus-lg"></i> Додати позицію</button>' : ''}
        </div>
        <div class="corp-kpis">
          <div class="corp-kpi"><div class="lbl">Позицій на обліку</div><div class="val">${tot.positions_active}</div><div class="sub">усього в журналі: ${tot.positions}</div></div>
          <div class="corp-kpi"><div class="lbl">Одиниць на обліку</div><div class="val">${nf0.format(tot.quantity_active)}</div><div class="sub">${d.groups.length} груп (субрахунків)</div></div>
          <div class="corp-kpi"><div class="lbl">Вартість на обліку</div><div class="val">${uah(tot.active)}</div><div class="sub">підсумок «ВСЬОГО»</div></div>
          <div class="corp-kpi"><div class="lbl">Списано</div><div class="val ${tot.written_off ? 'neg' : ''}">${uah(tot.written_off)}</div><div class="sub">${off} поз.</div></div>
        </div>
        <div class="small-note mb-2">Журнал розпочато: <b>${esc(this.fmtD(m.started) || '—')}</b> · закінчено: <b>${esc(this.fmtD(m.finished) || '—')}</b>.</div>
        <div class="card"><div class="card-body p-0"><div class="table-responsive"><table class="table table-sm corp-table inv-table mb-0" id="inv">
          <thead><tr><th class="text-center">№</th><th>Дата надх.</th><th>Найменування інвентаря, характеристики</th><th>Од.</th><th class="text-end">К-сть</th><th class="text-end">Ціна, грн</th><th class="text-end">Сума, грн</th><th>Ном. №</th><th>Місце зберігання, відповідальна особа</th><th>Вибуття (списання)</th></tr></thead>
          <tbody></tbody>
          <tfoot><tr class="inv-total"><td></td><td></td><td>ВСЬОГО на обліку</td><td></td><td class="text-end">${nf0.format(tot.quantity_active)}</td><td></td><td class="money">${nf.format(tot.active)}</td><td colspan="3"></td></tr></tfoot>
        </table></div></div></div>
        ${d.checks.some((c) => !c.ok) ? card('Перевірки журналу', this.checksHtml(d.checks)) : ''}`;
      this.drawJournal();
      $('#iq').addEventListener('input', (e) => { this.q = e.target.value; this.drawJournal(); });
      $('#ist').addEventListener('change', (e) => { this.status = e.target.value; this.drawJournal(); });
      $('#iexp').addEventListener('click', () => { this.closed.clear(); this.saveClosed(); this.drawJournal(); });
      $('#icol').addEventListener('click', () => { this.open.clear(); this.data.groups.forEach((g) => this.closed.add(g.id)); this.saveClosed(); this.drawJournal(); });
      $('#iadd')?.addEventListener('click', () => this.go('form'));
      $('#inv tbody').addEventListener('click', (e) => {
        const b = e.target.closest('[data-act]');
        if (b) { e.stopPropagation(); this.action(b.dataset.act, +b.dataset.id, b); return; }
        const tr = e.target.closest('tr'); if (!tr) return;
        if (tr.dataset.group) { const g = +tr.dataset.group; this.closed.has(g) ? this.closed.delete(g) : this.closed.add(g); this.saveClosed(); this.drawJournal(); }
        else if (tr.dataset.item) { const i = +tr.dataset.item; this.open.has(i) ? this.open.delete(i) : this.open.add(i); this.drawJournal(); }
      });
    },
    drawJournal() {
      const tb = $('#inv tbody'); if (!tb) return;
      const rows = [];
      for (const g of this.data.groups) {
        const items = g.items.filter((i) => this.match(i));
        if (!items.length && (this.q || this.status !== 'all')) continue;
        const closed = this.closed.has(g.id) && !this.q;
        rows.push(`<tr class="inv-group clickable ${closed ? '' : 'open'}" data-group="${g.id}"><td colspan="6"><b>${this.gLabel(g)}</b> <span class="muted">· ${items.length} поз.${g.count !== items.length ? ` із ${g.count}` : ''}</span></td><td class="money">${nf.format(g.total_active)}</td><td colspan="3" class="small muted">Всього за субрахунком${g.total_written_off ? ` · списано ${nf.format(g.total_written_off)}` : ''}</td></tr>`);
        if (closed) continue;
        for (const i of items) {
          rows.push(`<tr class="inv-item clickable ${i.written_off ? 'inv-off' : ''} ${this.open.has(i.id) ? 'open' : ''}" data-item="${i.id}"><td class="text-center">${i.no}</td><td>${esc(this.fmtD(i.received))}</td><td class="inv-name">${esc(i.name)}</td><td>${esc(i.unit || '')}</td><td class="text-end">${this.qty(i.qty)}</td><td class="money">${i.price === null ? '—' : nf.format(i.price)}</td><td class="money">${nf.format(i.total)}</td><td>${esc(i.nomenclature || '')}</td><td class="small">${esc(i.location || '')}</td><td class="small">${i.written_off ? `<span class="neg">${esc(i.writeoff_text)}</span>` : ''}</td></tr>`);
          if (this.open.has(i.id)) rows.push(this.detailRow(i));
        }
      }
      tb.innerHTML = rows.join('') || '<tr><td colspan="10" class="text-center muted p-3">Нічого не знайдено</td></tr>';
      $$('[data-hist]', tb).forEach((el) => this.loadHistory(el));
    },
    detailRow(i) {
      return `<tr class="inv-detail" data-parent="${i.id}"><td></td><td colspan="9"><div class="row g-2 small">
        <div class="col-md-4"><div class="muted">Група (субрахунок)</div>${this.gLabel(this.data.groups.find((g) => g.id === i.group_id) || { name: '—' })}</div>
        <div class="col-md-4"><div class="muted">Номенклатурний номер</div>${esc(i.nomenclature || '—')}</div>
        <div class="col-md-4"><div class="muted">Джерело запису</div>${esc(i.source === 'import' ? 'імпорт журналу' : (i.source || '').startsWith('bank:') ? 'з банківської операції' : 'внесено вручну')}${i.updated_by && i.updated_at !== i.created_at ? ` · змінив ${esc(i.updated_by)} ${dt(i.updated_at)}` : ''}</div>
        ${i.note ? `<div class="col-12"><div class="muted">Примітка</div>${esc(i.note)}</div>` : ''}
        <div class="col-12"><div class="muted">Історія змін</div><ul class="mb-1 ps-3" data-hist="${i.id}"><li class="muted">завантаження…</li></ul></div>
        <div class="col-12 d-flex flex-wrap gap-2">
          ${CAN_EDIT ? `<button class="btn btn-sm btn-outline-primary" data-act="edit" data-id="${i.id}"><i class="bi bi-pencil"></i> Редагувати</button>` : ''}
          ${CAN_EDIT && !i.written_off ? `<button class="btn btn-sm btn-outline-warning" data-act="writeoff" data-id="${i.id}"><i class="bi bi-box-arrow-right"></i> Списати</button>` : ''}
          ${IS_DIRECTOR && i.written_off ? `<button class="btn btn-sm btn-outline-success" data-act="restore" data-id="${i.id}">Скасувати списання</button>` : ''}
          ${CAN_EDIT ? `<button class="btn btn-sm btn-outline-secondary" data-act="up" data-id="${i.id}" title="Вище">↑</button><button class="btn btn-sm btn-outline-secondary" data-act="down" data-id="${i.id}" title="Нижче">↓</button>` : ''}
          ${IS_DIRECTOR ? `<button class="btn btn-sm btn-outline-danger ms-auto" data-act="delete" data-id="${i.id}">Видалити помилковий запис</button>` : ''}
        </div></div></td></tr>`;
    },
    async loadHistory(el) {
      const ACT = { create: 'створено', edit: 'змінено', write_off: 'списано', restore: 'списання скасовано', delete: 'видалено', move: 'переміщено' };
      const FIELD = { received: 'дата', name: 'найменування', unit: 'од.', qty: 'к-сть', price: 'ціна', nomenclature: 'ном. №', location: 'місце', writeoff_date: 'дата списання', writeoff_basis: 'підстава', group_id: 'група', note: 'примітка' };
      try {
        const it = await api(`inventory/items/${el.dataset.hist}`);
        el.innerHTML = it.history.slice(0, 12).map((h) => {
          let ch = {}; try { ch = JSON.parse(h.changes || '{}'); } catch { /* */ }
          const det = h.action === 'edit' ? Object.entries(ch).map(([k, v]) => `${FIELD[k] || k}: ${esc(v.from ?? '—')} → ${esc(v.to ?? '—')}`).join('; ') : '';
          return `<li>${dt(h.ts)} · ${esc(h.actor)} · ${ACT[h.action] || esc(h.action)}${det ? ` — ${det}` : ''}</li>`;
        }).join('') || '<li class="muted">—</li>';
      } catch (e) { el.innerHTML = `<li class="neg">${esc(e.message)}</li>`; }
    },
    async action(kind, id, btn) {
      if (kind === 'edit') return this.go('form', id);
      if (kind === 'writeoff') return this.writeOffDialog(id);
      if (kind === 'restore') return act(btn, () => api(`inventory/items/${id}/restore`, { method: 'POST' }), 'Списання скасовано').then(() => this.render());
      if (kind === 'up' || kind === 'down') return act(btn, () => api(`inventory/items/${id}/move`, { method: 'POST', body: { direction: kind === 'up' ? -1 : 1 } })).then(() => this.render());
      if (kind === 'delete' && confirm('Видалити запис як помилковий? (Для вибуття майна використовуйте «Списати»)')) return act(btn, () => api(`inventory/items/${id}`, { method: 'DELETE' }), 'Запис видалено').then(() => this.render());
      return null;
    },
    writeOffDialog(id) {
      const i = this.data.groups.flatMap((g) => g.items).find((x) => x.id === id);
      const today = new Date().toISOString().slice(0, 10);
      modal(`Списання: № ${i.no} ${i.name}`, `<div class="row g-2"><div class="col-md-4"><label class="form-label small mb-0">Дата вибуття</label><input type="date" class="form-control form-control-sm" id="wo-d" value="${today}"></div><div class="col-md-8"><label class="form-label small mb-0">Підстава (акт, протокол, рішення)</label><input class="form-control form-control-sm" id="wo-b" placeholder="Акт списання № … від …"></div></div><div class="small-note mt-2">Позиція лишиться в журналі з відміткою у стовпці 10 і не входитиме до підсумків «Всього за субрахунком».</div>`, [
        { label: 'Скасувати' },
        { label: 'Списати', cls: 'btn-warning', onClick: async (b) => { await api(`inventory/items/${id}/writeoff`, { method: 'POST', body: { date: b.querySelector('#wo-d').value, basis: b.querySelector('#wo-b').value } }); toast('Позицію списано'); this.render(); } }]);
    },
    checksHtml(list) {
      return `<ul class="check-list small mb-0">${list.map((c) => `<li class="${c.level === 'info' ? 'info' : c.ok ? 'ok' : c.level}">${esc(c.name)}${!c.ok && c.items.length ? `<div class="muted">№ ${c.items.join(', ')}</div>` : ''}</li>`).join('')}</ul>`;
    },

    // ---------------- Заповнення
    async form(t) {
      const d = this.data; const all = d.groups.flatMap((g) => g.items);
      const it = this.editId ? all.find((x) => x.id === this.editId) : null;
      const p = this.prefill || {};
      const v = (k, def = '') => (it ? (it[k] ?? def) : (p[k] ?? def));
      const num = (x) => (x === null || x === undefined || x === '' ? '' : String(x).replace('.', ','));
      const sugg = CAN_EDIT ? await api('inventory/suggestions').catch(() => ({ suggestions: [] })) : { suggestions: [] };
      const ro = CAN_EDIT ? '' : 'disabled';
      t.innerHTML = `
        <div class="row">
          <div class="col-xl-7">
            ${card(it ? `Редагування позиції № ${it.no}` : 'Нова позиція журналу', `
              <form id="iform" class="row g-2 doc-edit" autocomplete="off">
                <div class="col-md-6"><label class="form-label small mb-0">Група (субрахунок) — стовпець 11</label><select class="form-select form-select-sm" name="group_id" ${ro}>${d.groups.map((g) => `<option value="${g.id}" ${(v('group_id') || d.groups[d.groups.length - 1]?.id) === g.id ? 'selected' : ''}>${this.gLabel(g)}</option>`).join('')}</select></div>
                <div class="col-md-6"><label class="form-label small mb-0">2 · Дата надходження</label><input type="date" class="form-control form-control-sm" name="received" value="${esc(v('received'))}" ${ro}></div>
                <div class="col-12"><label class="form-label small mb-0">3 · Найменування інвентаря, характеристики *</label><input class="form-control form-control-sm" name="name" required value="${esc(v('name'))}" ${ro} style="text-align:left"></div>
                <div class="col-md-3"><label class="form-label small mb-0">4 · Од. виміру</label><input class="form-control form-control-sm" name="unit" list="inv-units" value="${esc(v('unit', 'шт.'))}" ${ro} style="text-align:left"></div>
                <div class="col-md-3"><label class="form-label small mb-0">5 · Кількість *</label><input class="form-control form-control-sm" name="qty" inputmode="decimal" value="${esc(num(v('qty', 1)))}" ${ro}></div>
                <div class="col-md-3"><label class="form-label small mb-0">6 · Ціна за од., грн</label><input class="form-control form-control-sm" name="price" inputmode="decimal" value="${esc(num(v('price')))}" ${ro}></div>
                <div class="col-md-3"><label class="form-label small mb-0">7 · Сума, грн</label><input class="form-control form-control-sm" id="itotal" readonly tabindex="-1"></div>
                <div class="col-md-5"><label class="form-label small mb-0">8 · Номенклатурний номер</label><input class="form-control form-control-sm" name="nomenclature" value="${esc(v('nomenclature'))}" ${ro} style="text-align:left"><div class="small neg" id="inom-warn"></div></div>
                <div class="col-md-7"><label class="form-label small mb-0">9 · Місце зберігання, відповідальна особа</label><input class="form-control form-control-sm" name="location" list="inv-locs" value="${esc(v('location'))}" ${ro} style="text-align:left"></div>
                <div class="col-12"><label class="form-label small mb-0">Примітка (не друкується)</label><input class="form-control form-control-sm" name="note" value="${esc(v('note'))}" ${ro} style="text-align:left"></div>
                ${it ? `<div class="col-12"><hr class="my-1"><div class="small fw-semibold">10 · Відмітка про вибуття (списання)</div></div>
                <div class="col-md-4"><label class="form-label small mb-0">Дата</label><input type="date" class="form-control form-control-sm" name="writeoff_date" value="${esc(it.writeoff_date || '')}" ${ro}></div>
                <div class="col-md-8"><label class="form-label small mb-0">Підстава</label><input class="form-control form-control-sm" name="writeoff_basis" value="${esc(it.writeoff_basis || '')}" ${ro} style="text-align:left"></div>` : ''}
                ${p.source_ext_id ? `<input type="hidden" name="source_ext_id" value="${esc(p.source_ext_id)}"><div class="col-12 small-note">Заповнено з банківської операції — перевірте найменування і кількість.</div>` : ''}
                <datalist id="inv-units">${d.units.map((u) => `<option value="${esc(u)}">`).join('')}</datalist>
                <datalist id="inv-locs">${d.locations.map((u) => `<option value="${esc(u)}">`).join('')}</datalist>
                ${CAN_EDIT ? `<div class="col-12 d-flex gap-2 mt-2"><button class="btn btn-sm btn-success" type="submit"><i class="bi bi-save"></i> ${it ? 'Зберегти зміни' : 'Додати до журналу'}</button>${it ? '<button class="btn btn-sm btn-outline-secondary" type="button" id="icancel">Нова позиція</button>' : '<button class="btn btn-sm btn-outline-secondary" type="reset">Очистити</button>'}${it && !it.written_off ? '<button class="btn btn-sm btn-outline-warning ms-auto" type="button" id="iwo">Списати…</button>' : ''}</div>` : ''}
              </form>`)}
          </div>
          <div class="col-xl-5">
            ${card('Шапка журналу', `<div class="row g-2"><div class="col-6"><label class="form-label small mb-0">Розпочато</label><input type="date" class="form-control form-control-sm" id="m-start" value="${esc(d.meta.started || '')}" ${ro}></div><div class="col-6"><label class="form-label small mb-0">Закінчено</label><input type="date" class="form-control form-control-sm" id="m-fin" value="${esc(d.meta.finished || '')}" ${ro}></div></div>${CAN_EDIT ? '<button class="btn btn-sm btn-outline-primary mt-2" id="m-save">Зберегти</button>' : ''}`)}
            ${CAN_EDIT ? card(`Підказки з банку (${sugg.suggestions.length})`, sugg.suggestions.length ? `<div style="max-height:320px;overflow:auto"><table class="table table-sm corp-table small mb-0"><tbody>${sugg.suggestions.map((s) => `<tr><td>${esc(this.fmtD(s.date))}</td><td class="money">${nf.format(s.amount)}</td><td>${esc(s.description)}<div class="muted">${esc(s.counterparty)}</div></td><td class="text-nowrap"><button class="btn btn-sm btn-outline-primary" data-fill="${esc(s.ext_id)}">Заповнити</button> <button class="btn btn-sm btn-link p-0" data-dismiss="${esc(s.ext_id)}" title="Не інвентар">✕</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="small-note">Нових покупок, схожих на інвентар, немає.</div>') : ''}
            ${card('Перевірки', this.checksHtml(d.checks))}
          </div>
        </div>
        ${card('Таблиця для швидкого редагування', `
          <div class="table-responsive doc-edit" style="max-height:70vh;overflow:auto"><table class="table table-sm corp-table align-middle inv-grid" id="igrid"><thead><tr><th>№</th><th>Дата надх.</th><th>Найменування</th><th>Од.</th><th>К-сть</th><th>Ціна</th><th class="text-end">Сума</th><th>Ном. №</th><th>Місце, відповідальна особа</th></tr></thead><tbody>
          ${d.groups.map((g) => `<tr class="inv-group"><td colspan="9"><b>${this.gLabel(g)}</b> <span class="muted">· ${nf.format(g.total_active)}</span></td></tr>${g.items.map((i) => `<tr class="${i.written_off ? 'inv-off' : ''}" data-id="${i.id}"><td class="text-center">${i.no}</td>
            <td><input type="date" class="form-control form-control-sm" data-f="received" value="${esc(i.received || '')}" ${ro}></td>
            <td><input class="form-control form-control-sm" data-f="name" value="${esc(i.name)}" ${ro} style="text-align:left;min-width:16rem"></td>
            <td><input class="form-control form-control-sm" data-f="unit" value="${esc(i.unit || '')}" ${ro} style="text-align:left;min-width:4rem;width:4.5rem"></td>
            <td><input class="form-control form-control-sm" data-f="qty" value="${esc(num(i.qty))}" ${ro} style="min-width:4rem;width:5rem"></td>
            <td><input class="form-control form-control-sm" data-f="price" value="${esc(num(i.price))}" ${ro} style="min-width:6rem;width:7rem"></td>
            <td class="money" data-sum>${nf.format(i.total)}</td>
            <td><input class="form-control form-control-sm" data-f="nomenclature" value="${esc(i.nomenclature || '')}" ${ro} style="text-align:left;min-width:7rem"></td>
            <td><input class="form-control form-control-sm" data-f="location" value="${esc(i.location || '')}" ${ro} style="text-align:left;min-width:12rem"></td></tr>`).join('')}`).join('')}
          </tbody></table></div>${CAN_EDIT ? '<div class="mt-2 d-flex gap-2 align-items-center"><button class="btn btn-sm btn-success" id="gsave" disabled>Зберегти зміни</button><button class="btn btn-sm btn-outline-secondary" id="greset">Скасувати</button><span class="small-note" id="gcount"></span></div>' : ''}`)}`;
      const f = $('#iform');
      const parse = (x) => Number(String(x || '').replace(/\s/g, '').replace(',', '.'));
      const recalc = () => { const q = parse(f.qty.value); const pr = parse(f.price.value); $('#itotal').value = Number.isFinite(q * pr) && f.price.value !== '' ? nf.format(q * pr) : ''; };
      const nomCheck = () => {
        const n = f.nomenclature.value.trim();
        const dup = n && all.find((x) => x.nomenclature === n && x.id !== this.editId && !x.written_off);
        $('#inom-warn').textContent = dup ? `Такий номер уже має позиція № ${dup.no} (${dup.name})` : '';
      };
      f.qty.addEventListener('input', recalc); f.price.addEventListener('input', recalc); f.nomenclature.addEventListener('input', nomCheck); recalc(); nomCheck();
      f.addEventListener('submit', (e) => {
        e.preventDefault();
        const body = Object.fromEntries(new FormData(f).entries());
        const btn = f.querySelector('[type=submit]');
        act(btn, async () => {
          if (it) await api(`inventory/items/${it.id}`, { method: 'PATCH', body }); else await api('inventory/items', { method: 'POST', body });
          this.prefill = null; if (!it) this.editId = null;
        }, it ? 'Зміни збережено' : 'Позицію додано до журналу').then(() => this.render());
      });
      f.addEventListener('reset', () => setTimeout(() => { recalc(); nomCheck(); }, 0));
      $('#icancel')?.addEventListener('click', () => this.go('form'));
      $('#iwo')?.addEventListener('click', () => this.writeOffDialog(it.id));
      $('#m-save')?.addEventListener('click', (e) => act(e.currentTarget, () => api('inventory/meta', { method: 'PUT', body: { started: $('#m-start').value, finished: $('#m-fin').value } }), 'Шапку журналу збережено'));
      $$('[data-fill]', t).forEach((b) => b.addEventListener('click', () => {
        const s = sugg.suggestions.find((x) => x.ext_id === b.dataset.fill);
        this.go('form', null, { received: s.date, name: s.description.slice(0, 160), qty: 1, price: s.amount, unit: 'шт.', source_ext_id: s.ext_id, note: `Банк: ${this.fmtD(s.date)}, ${nf.format(s.amount)} грн${s.counterparty ? `, ${s.counterparty}` : ''}` });
      }));
      $$('[data-dismiss]', t).forEach((b) => b.addEventListener('click', () => act(b, () => api('inventory/suggestions/dismiss', { method: 'POST', body: { ext_id: b.dataset.dismiss } })).then(() => this.render())));
      // таблиця швидкого редагування
      const grid = $('#igrid'); const orig = new Map();
      $$('input[data-f]', grid).forEach((el) => orig.set(el, el.value));
      const changed = () => $$('input[data-f]', grid).filter((el) => el.value !== orig.get(el));
      const upd = () => { const n = changed().length; const b = $('#gsave'); if (b) { b.disabled = !n; $('#gcount').textContent = n ? `Змінено клітинок: ${n}` : ''; } };
      grid.addEventListener('input', (e) => {
        const el = e.target; if (!el.dataset.f) return;
        el.classList.toggle('overridden', el.value !== orig.get(el));
        const tr = el.closest('tr'); const q = parse(tr.querySelector('[data-f=qty]').value); const pr = parse(tr.querySelector('[data-f=price]').value);
        tr.querySelector('[data-sum]').textContent = Number.isFinite(q * pr) ? nf.format(q * pr) : '—';
        upd();
      });
      $('#greset')?.addEventListener('click', () => { orig.forEach((v, el) => { el.value = v; el.classList.remove('overridden'); }); upd(); });
      $('#gsave')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const changes = {};
        for (const el of changed()) { const id = el.closest('tr').dataset.id; (changes[id] = changes[id] || {})[el.dataset.f] = el.value; }
        const r = await api('inventory/bulk', { method: 'POST', body: { changes } });
        toast(`Збережено позицій: ${r.updated}`);
      }).then(() => this.render()));
    },

    // ---------------- Документ
    doc(t) {
      t.innerHTML = `<div class="row"><div class="col-xl-8">${card(`Журнал обліку інвентаря · сторінка ${this.page}`, `<div class="doc-preview text-center"><img id="iprev" alt="Сторінка ${this.page}" src="${fileUrl('inventory/preview.png')}?page=${this.page}&t=${Date.now()}"></div>`,
        { tools: `<button class="btn btn-sm btn-outline-secondary" id="pprev" ${this.page <= 1 ? 'disabled' : ''}>‹</button><button class="btn btn-sm btn-outline-secondary" id="pnext">›</button>` })}</div>
        <div class="col-xl-4">${card('Завантажити', `<a class="btn btn-sm btn-outline-secondary me-1" href="${fileUrl('inventory/export/xlsx')}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-excel"></i> XLSX</a><a class="btn btn-sm btn-outline-secondary" href="${fileUrl('inventory/export/pdf')}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-pdf"></i> PDF</a>
          <ul class="small mt-3 mb-0"><li>Форма — ваш «Журнал обліку інвентаря» (стовпці 1–11).</li><li>XLSX містить робочі формули: сума = ціна × кількість, «Всього за субрахунком» без списаних позицій, «ВСЬОГО».</li><li>Для друку: А4 альбомна, у ширину сторінки, шапка таблиці повторюється на кожному аркуші.</li></ul>`)}</div></div>`;
      $('#pprev').addEventListener('click', () => { this.page = Math.max(1, this.page - 1); this.doc(t); });
      $('#pnext').addEventListener('click', () => { this.page += 1; this.doc(t); });
      $('#iprev').addEventListener('error', () => { if (this.page > 1) { this.page -= 1; toast('Це остання сторінка', 'info'); this.doc(t); } });
    },

    // ---------------- Групи та параметри
    groups(t) {
      const d = this.data;
      t.innerHTML = `<div class="row"><div class="col-xl-7">${card('Групи (субрахунки)', `
          <table class="table table-sm corp-table align-middle doc-edit"><thead><tr><th>№ п/п</th><th>Код</th><th style="width:100%">Назва</th><th class="text-end">Позицій</th><th class="text-end">На обліку, грн</th><th></th></tr></thead><tbody>
          ${d.groups.map((g) => `<tr data-g="${g.id}"><td><input class="form-control form-control-sm" data-k="ord" value="${g.ord}" style="min-width:3.5rem;width:4rem" ${CAN_EDIT ? '' : 'disabled'}></td><td><input class="form-control form-control-sm" data-k="code" value="${esc(g.code || '')}" style="text-align:left;min-width:5rem;width:6.5rem" ${CAN_EDIT ? '' : 'disabled'}></td><td><input class="form-control form-control-sm" data-k="name" value="${esc(g.name)}" style="text-align:left;min-width:14rem" ${CAN_EDIT ? '' : 'disabled'}></td><td class="text-end">${g.count}</td><td class="money">${nf.format(g.total_active)}</td><td class="text-nowrap">${CAN_EDIT ? `<button class="btn btn-sm btn-outline-primary" data-gsave="${g.id}">Зберегти</button>` : ''}${IS_DIRECTOR && !g.count ? ` <button class="btn btn-sm btn-outline-danger" data-gdel="${g.id}">✕</button>` : ''}</td></tr>`).join('')}
          </tbody></table>
          ${CAN_EDIT ? '<div class="input-group input-group-sm"><input class="form-control" id="ng-code" placeholder="Код" style="max-width:8rem"><input class="form-control" id="ng-name" placeholder="Назва нової групи"><button class="btn btn-outline-primary" id="ng-add">Додати групу</button></div>' : ''}`)}</div>
        <div class="col-xl-5">${IS_DIRECTOR ? card('Імпорт журналу з Excel', `<p class="small">Завантажте «Журнал обліку інвентаря.xlsx» у тому ж форматі. Групи визначаються за підсумками «Всього за субрахунком».</p><input type="file" class="form-control form-control-sm" id="imp-file" accept=".xlsx"><div class="form-check mt-2"><input class="form-check-input" type="checkbox" id="imp-replace"><label class="form-check-label small" for="imp-replace">Замінити поточний журнал (поточні записи буде приховано, історія збережеться)</label></div><button class="btn btn-sm btn-outline-primary mt-2" id="imp-go">Імпортувати</button>`) +
          card('Шаблон друкованої форми', `<p class="small">За замовчуванням використовується ваш файл журналу. Щоб змінити оформлення (шапку, шрифти), завантажте оновлений бланк — рядки з даними буде заповнено автоматично.</p><input type="file" class="form-control form-control-sm" id="tpl-file" accept=".xlsx"><button class="btn btn-sm btn-outline-secondary mt-2" id="tpl-go">Завантажити шаблон</button>`) : card('Права', '')}</div></div>`;
      $$('[data-gsave]', t).forEach((b) => b.addEventListener('click', () => { const tr = b.closest('tr'); act(b, () => api(`inventory/groups/${b.dataset.gsave}`, { method: 'PATCH', body: Object.fromEntries($$('[data-k]', tr).map((i) => [i.dataset.k, i.value])) }), 'Групу збережено').then(() => this.render()); }));
      $$('[data-gdel]', t).forEach((b) => b.addEventListener('click', () => act(b, () => api(`inventory/groups/${b.dataset.gdel}`, { method: 'DELETE' }), 'Групу видалено').then(() => this.render())));
      $('#ng-add')?.addEventListener('click', (e) => act(e.currentTarget, () => api('inventory/groups', { method: 'POST', body: { code: $('#ng-code').value, name: $('#ng-name').value } }), 'Групу додано').then(() => this.render()));
      $('#imp-go')?.addEventListener('click', (e) => {
        const file = $('#imp-file').files[0]; if (!file) { toast('Оберіть файл', 'err'); return; }
        const replace = $('#imp-replace').checked;
        if (replace && !confirm('Замінити весь поточний журнал даними з файлу?')) return;
        const fd = new FormData(); fd.append('file', file); fd.append('replace', replace ? '1' : '0');
        act(e.currentTarget, () => api('inventory/import', { method: 'POST', form: fd }), 'Журнал імпортовано').then(() => this.render());
      });
      $('#tpl-go')?.addEventListener('click', (e) => { const file = $('#tpl-file').files[0]; if (!file) { toast('Оберіть файл', 'err'); return; } const fd = new FormData(); fd.append('file', file); act(e.currentTarget, () => api('inventory/template', { method: 'POST', form: fd }), 'Шаблон оновлено'); });
    },
  };

  // ------------------------------------------------------------------ сторінки: Ризик-аналітика
  const P_LABELS = { 1: 'Рідко', 2: 'Малоймовірно', 3: 'Можливо', 4: 'Ймовірно', 5: 'Майже напевно' };
  const MONTHS_GEN = ['', 'січня', 'лютого', 'березня', 'квітня', 'травня', 'червня', 'липня', 'серпня', 'вересня', 'жовтня', 'листопада', 'грудня'];
  const mLabelGen = (k) => (k && /^\d{4}-\d{2}$/.test(k) ? `${MONTHS_GEN[+k.slice(5, 7)]} ${k.slice(0, 4)}` : (k || ''));
  const mLabel = (k) => (k && /^\d{4}-\d{2}$/.test(k) ? monthLabel(k) : (k || ''));
  const plural = (n) => { const a = n % 10; const b = n % 100; return `${n} ${a === 1 && b !== 11 ? 'місяць' : a >= 2 && a <= 4 && !(b >= 12 && b <= 14) ? 'місяці' : 'місяців'}`; };
  const debtBadge = (c) => (c ? `<span class="badge debt-${esc(c.color || 'grey')}">${esc(c.label)}</span>` : '<span class="muted">—</span>');
  const I_LABELS = { 1: 'Незначний', 2: 'Малий', 3: 'Помірний', 4: 'Значний', 5: 'Критичний' };
  const lvlBadge = (lv, score) => (lv ? `<span class="badge lvl-${lv.key}" title="${esc(lv.label)}">${score ?? ''} · ${esc(lv.label)}</span>` : '<span class="badge lvl-none">немає даних</span>');
  const lvlOf = (score, levels) => { if (!score) return null; const l = levels.find((x) => score <= x.max); return l ? { key: l.key, label: l.label } : null; };
  const fmtD = (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : '');
  const trendIcon = (t) => ({ up: '<i class="bi bi-arrow-up-right neg" title="Зріс за квартал"></i>', down: '<i class="bi bi-arrow-down-right pos" title="Знизився за квартал"></i>', same: '<i class="bi bi-dash muted" title="Без змін"></i>' }[t] || '');
  const sel = (id, opts, cur, attrs = '') => `<select class="form-select form-select-sm" ${id ? `id="${id}"` : ''} ${attrs}>${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(cur ?? '') === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const scoreOpts = (labels) => [['', '—'], ...[1, 2, 3, 4, 5].map((n) => [n, `${n} — ${labels[n]}`])];

  const Risks = {
    tab: 'list', data: null, f: { q: '', bureau: '', category: '', level: '', status: 'active' }, open: new Set(),
    async render() {
      root.innerHTML = `
        <ul class="nav nav-tabs corp-tabs">${[['list', 'Ризики'], ['bureaus', 'Дані профбюро'], ['members', 'Члени та внески'], ['compliance', 'Комплаєнс-календар'], ['method', 'Методика']].map(([k, l]) => `<li class="nav-item"><a href="#" class="nav-link ${this.tab === k ? 'active' : ''}" data-tab="${k}">${l}</a></li>`).join('')}</ul>
        <div id="tab"><div class="text-muted p-3"><span class="spinner-border spinner-border-sm"></span> Перераховую ризики…</div></div>`;
      $$('[data-tab]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); this.tab = a.dataset.tab; this.render(); }));
      const t = $('#tab');
      try {
        this.data = await api('risk');
        if (this.tab === 'list') this.list(t);
        else if (this.tab === 'bureaus') await this.bureaus(t);
        else if (this.tab === 'members') await this.members(t);
        else if (this.tab === 'compliance') await this.compliance(t);
        else this.method(t);
      } catch (e) { t.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; }
    },
    get can() { return !!this.data?.can_edit; },

    // ---------------- Реєстр ризиків
    list(t) {
      const d = this.data; const k = d.kpi;
      t.innerHTML = `
        <div class="corp-kpis">
          <div class="corp-kpi"><div class="lbl">Активних ризиків</div><div class="val">${k.active}</div><div class="sub">${esc(d.quarter_label)}</div></div>
          <div class="corp-kpi"><div class="lbl">Критичні / високі</div><div class="val ${k.by_level.critical ? 'neg' : ''}">${k.by_level.critical} / ${k.by_level.high}</div><div class="sub">помірні ${k.by_level.medium} · низькі ${k.by_level.low}</div></div>
          <div class="corp-kpi"><div class="lbl">Фінансова оцінка</div><div class="val">${uah(k.financial)}</div><div class="sub">можливі втрати за рік</div></div>
          <div class="corp-kpi"><div class="lbl">Без заходів</div><div class="val ${k.without_measures ? 'neg' : ''}">${k.without_measures}</div><div class="sub">високі й критичні</div></div>
          ${k.no_data ? `<div class="corp-kpi"><div class="lbl">Немає даних</div><div class="val">${k.no_data}</div><div class="sub">внесіть дані профбюро</div></div>` : ''}
        </div>
        <div class="row">
          <div class="col-xl-9">
            <div class="corp-toolbar">
              <input class="form-control form-control-sm w-auto" id="rq" placeholder="Пошук: код, назва, заходи…" value="${esc(this.f.q)}" style="min-width:220px">
              ${sel('rb', [['', 'Усі носії'], ['ppos', 'ППОС ОНЕУ (загалом)'], ...d.bureaus.map((b) => [b.id, b.code ? `${b.code} — ${b.name}` : b.name])], this.f.bureau, 'style="width:auto;max-width:15rem"')}
              ${sel('rc', [['', 'Усі категорії'], ...Object.entries(d.categories)], this.f.category, 'style="width:auto;max-width:15rem"')}
              ${sel('rl', [['', 'Усі рівні'], ...d.levels.map((l) => [l.key, l.label])], this.f.level, 'style="width:auto"')}
              ${sel('rs', [['active', 'Відкриті й моніторинг'], ['all', 'Усі'], ['closed', 'Закриті']], this.f.status, 'style="width:auto"')}
              <span class="corp-spacer"></span>
              ${this.can ? '<button class="btn btn-sm btn-primary" id="radd"><i class="bi bi-plus-lg"></i> Ризик</button>' : ''}
            </div>
            <div class="card"><div class="card-body p-0"><div class="table-responsive"><table class="table table-sm corp-table risk-table mb-0" id="rt">
              <thead><tr><th>Код</th><th>Ризик</th><th>Носій ризику</th><th class="text-center" title="Ймовірність">Й</th><th class="text-center" title="Вплив">В</th><th>Рівень</th><th></th><th class="text-end">Оцінка, грн</th><th>Заходи</th><th>Статус</th></tr></thead>
              <tbody></tbody></table></div></div></div>
            
          </div>
          <div class="col-xl-3">
            ${card('Носії ризику', `<table class="table table-sm corp-table small mb-0"><thead><tr><th>Профбюро</th><th class="text-center">К</th><th class="text-center">В</th><th class="text-center">П</th><th class="text-center">Н</th></tr></thead><tbody>${d.per_bureau.map((b) => `<tr class="clickable" data-pb="${b.bureau_id ?? 'ppos'}"><td title="${esc(b.name)}">${esc(b.code || b.name)}</td>${['critical', 'high', 'medium', 'low'].map((l) => `<td class="text-center">${b.by_level[l] ? `<span class="badge lvl-${l}">${b.by_level[l]}</span>` : '<span class="muted">·</span>'}</td>`).join('')}</tr>`).join('')}</tbody></table><div class="small-note mt-1">К — критичні, В — високі, П — помірні, Н — низькі.</div>`)}
            ${card('Квартальні документи', `<p class="small mb-2">«Комплаєнс» за ${esc(d.prev_quarter_label)} і «План безперервності» на ${esc(d.next_quarter_label)} формуються з цього реєстру, з розділом для кожного профбюро.</p>
              <button class="btn btn-sm btn-outline-primary w-100 mb-1" data-gen="compliance"><i class="bi bi-clipboard-check"></i> Сформувати «Комплаєнс»</button>
              <button class="btn btn-sm btn-outline-primary w-100" data-gen="bcp"><i class="bi bi-life-preserver"></i> Сформувати «План безперервності»</button>
              `)}
          </div>
        </div>`;
      this.draw();
      const on = (id, k, ev = 'change') => $(`#${id}`).addEventListener(ev, (e) => { this.f[k] = e.target.value; this.draw(); });
      on('rq', 'q', 'input'); on('rb', 'bureau'); on('rc', 'category'); on('rl', 'level'); on('rs', 'status');
      $$('[data-pb]').forEach((tr) => tr.addEventListener('click', () => { this.f.bureau = tr.dataset.pb; $('#rb').value = this.f.bureau; this.draw(); }));
      $('#radd')?.addEventListener('click', () => this.editDialog(null));
      $$('[data-gen]').forEach((b) => b.addEventListener('click', () => this.genDoc(b.dataset.gen, b)));
      $('#rt tbody').addEventListener('click', (e) => {
        const b = e.target.closest('[data-act]');
        if (b) { e.stopPropagation(); this.action(b.dataset.act, +b.dataset.id, b); return; }
        const tr = e.target.closest('tr[data-id]'); if (!tr) return;
        const id = +tr.dataset.id; this.open.has(id) ? this.open.delete(id) : this.open.add(id); this.draw();
      });
    },
    filtered() {
      const f = this.f;
      return this.data.risks.filter((r) => {
        if (f.status === 'active' && r.status === 'closed') return false;
        if (f.status === 'closed' && r.status !== 'closed') return false;
        if (f.bureau === 'ppos' && r.bureau_id) return false;
        if (f.bureau && f.bureau !== 'ppos' && String(r.bureau_id) !== f.bureau) return false;
        if (f.category && r.category !== f.category) return false;
        if (f.level && (r.level?.key || '') !== f.level) return false;
        if (f.q) { const s = `${r.code} ${r.title} ${r.description || ''} ${r.measures || ''} ${r.owner || ''}`.toLowerCase(); if (!f.q.toLowerCase().split(/\s+/).every((w) => s.includes(w))) return false; }
        return true;
      });
    },
    draw() {
      const tb = $('#rt tbody'); if (!tb) return;
      const rows = this.filtered().map((r) => {
        const main = `<tr class="clickable ${this.open.has(r.id) ? 'open' : ''} ${r.status === 'closed' ? 'muted' : ''}" data-id="${r.id}">
          <td class="text-nowrap">${r.kind === 'auto' ? '<i class="bi bi-cpu muted" title="Автоматичний"></i> ' : ''}${esc(r.code)}</td>
          <td><b>${esc(r.title)}</b><div class="small muted risk-desc">${esc(r.description || '')}</div></td>
          <td class="small">${esc(r.bureau_id ? (this.data.bureaus.find((b) => b.id === r.bureau_id)?.code || r.bureau_name) : 'ППОС')}<div class="muted">${esc(r.owner || '')}</div></td>
          <td class="text-center">${r.probability ?? '—'}</td><td class="text-center">${r.impact ?? '—'}</td>
          <td>${lvlBadge(r.level, r.score)}${r.residual_level ? `<div class="small muted mt-1">після заходів: ${lvlBadge(r.residual_level, r.residual_score)}</div>` : ''}</td>
          <td>${trendIcon(r.trend)}</td>
          <td class="money">${r.financial ? uah(r.financial) : '—'}</td>
          <td class="small">${r.measures ? esc(r.measures).slice(0, 120) + (r.measures.length > 120 ? '…' : '') : (r.level && ['high', 'critical'].includes(r.level.key) && r.status !== 'closed' ? '<span class="neg">не визначено</span>' : '—')}${r.due ? `<div class="muted">до ${fmtD(r.due)}</div>` : ''}</td>
          <td class="small">${esc(r.status_label)}</td></tr>`;
        return main + (this.open.has(r.id) ? this.detail(r) : '');
      });
      tb.innerHTML = rows.join('') || '<tr><td colspan="10" class="text-center muted p-3">Ризиків за фільтром немає</td></tr>';
    },
    detail(r) {
      const calc = Object.entries(r.calc || {}).filter(([k]) => !['історія', 'перелік', 'деталі', 'розподіл за курсами'].includes(k));
      const extra = r.calc?.['історія'] || [];
      const list = r.calc?.['перелік'] || r.calc?.['деталі'] || [];
      return `<tr class="risk-detail"><td></td><td colspan="9"><div class="row g-3 small">
        <div class="col-lg-6">
          <div class="muted">Опис</div><div class="mb-2">${esc(r.description || '—')}</div>
          ${calc.length ? `<div class="muted">Розрахунок</div><table class="table table-sm mb-2"><tbody>${calc.map(([k, v]) => `<tr><td class="muted">${esc(k)}</td><td>${esc(typeof v === 'number' ? (Math.abs(v) < 1 && v !== 0 && !Number.isInteger(v) ? `${(v * 100).toFixed(2)} %` : nf.format(v).replace(/,00$/, '')) : v)}</td></tr>`).join('')}</tbody></table>` : ''}
          ${extra.length ? `<div class="muted">Історія виходів</div><table class="table table-sm mb-2"><thead><tr>${Object.keys(extra[0]).map((k) => `<th>${esc(k)}</th>`).join('')}</tr></thead><tbody>${extra.map((h) => `<tr>${Object.values(h).map((v) => `<td>${esc(typeof v === 'number' && v < 1 && v > 0 ? `${(v * 100).toFixed(1)} %` : v)}</td>`).join('')}</tr>`).join('')}</tbody></table>` : ''}
          ${list.length ? `<ul class="mb-0 ps-3">${list.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        </div>
        <div class="col-lg-6">
          <div class="row g-2"><div class="col-6"><div class="muted">Категорія</div>${esc(r.category_label)}</div><div class="col-6"><div class="muted">Стратегія реагування</div>${esc(r.response_label || '—')}</div>
          <div class="col-12"><div class="muted">Заходи</div>${esc(r.measures || '—')}</div>
          <div class="col-6"><div class="muted">Строк</div>${fmtD(r.due) || '—'}</div><div class="col-6"><div class="muted">Оцінка після заходів</div>${r.residual_score ? `${r.residual_p} × ${r.residual_i} = ${lvlBadge(r.residual_level, r.residual_score)}` : '—'}</div>
          <div class="col-12 muted">${r.updated_by ? `Змінив ${esc(r.updated_by)} ${dt(r.updated_at)}` : ''}</div></div>
          <div class="d-flex gap-2 mt-2">${this.can ? `<button class="btn btn-sm btn-outline-primary" data-act="edit" data-id="${r.id}"><i class="bi bi-pencil"></i> ${r.kind === 'auto' ? 'Заходи й стан' : 'Редагувати'}</button>` : ''}
          <button class="btn btn-sm btn-outline-secondary" data-act="hist" data-id="${r.id}">Історія</button>
          ${this.can && r.kind === 'manual' ? `<button class="btn btn-sm btn-outline-danger ms-auto" data-act="del" data-id="${r.id}">Видалити</button>` : ''}</div>
        </div></div></td></tr>`;
    },
    async action(kind, id, btn) {
      if (kind === 'edit') return this.editDialog(this.data.risks.find((r) => r.id === id));
      if (kind === 'hist') {
        const r = await api(`risk/items/${id}`);
        const fmtCh = (c) => { try { return Object.entries(JSON.parse(c || '{}')).map(([k, v]) => `${esc(k)}: ${esc(Array.isArray(v) ? `${v[0] ?? '—'} → ${v[1] ?? '—'}` : v)}`).join('; '); } catch { return ''; } };
        modal(`Історія ${r.code}`, `<ul class="small ps-3">${r.history.map((h) => `<li>${dt(h.ts)} · ${esc(h.actor)} · ${esc({ create: 'створено', edit: 'змінено', recalc: 'перераховано', delete: 'видалено' }[h.action] || h.action)} ${fmtCh(h.changes)}</li>`).join('') || '<li>—</li>'}</ul>
          ${r.snapshots.length ? `<div class="small muted">Бал за кварталами: ${r.snapshots.map((s) => `${esc(s.quarter)} — ${s.score ?? '—'}`).join(' · ')}</div>` : ''}`);
        return null;
      }
      if (kind === 'del' && confirm('Видалити ризик з реєстру?')) return act(btn, () => api(`risk/items/${id}`, { method: 'DELETE' }), 'Ризик видалено').then(() => this.render());
      return null;
    },
    editDialog(r) {
      const d = this.data; const manual = !r || r.kind === 'manual';
      const v = (k, def = '') => (r ? (r[k] ?? def) : def);
      const html = `<form class="row g-2" id="rf">
        ${manual ? `<div class="col-12"><label class="form-label small mb-0">Назва ризику *</label><input class="form-control form-control-sm" name="title" value="${esc(v('title'))}" required></div>
        <div class="col-md-6"><label class="form-label small mb-0">Категорія</label>${sel('', Object.entries(d.categories), v('category', 'operational'), 'name="category"')}</div>
        <div class="col-md-6"><label class="form-label small mb-0">Носій ризику</label>${sel('', [['', 'ППОС ОНЕУ (загалом)'], ...d.bureaus.map((b) => [b.id, `${b.code || ''} ${b.name}`])], v('bureau_id'), 'name="bureau_id"')}</div>
        <div class="col-12"><label class="form-label small mb-0">Опис (причини, наслідки)</label><textarea class="form-control form-control-sm" name="description" rows="2">${esc(v('description'))}</textarea></div>
        <div class="col-md-4"><label class="form-label small mb-0">Ймовірність *</label>${sel('', scoreOpts(P_LABELS), v('probability'), 'name="probability"')}</div>
        <div class="col-md-4"><label class="form-label small mb-0">Вплив *</label>${sel('', scoreOpts(I_LABELS), v('impact'), 'name="impact"')}</div>
        <div class="col-md-4"><label class="form-label small mb-0">Фінансова оцінка, грн</label><input class="form-control form-control-sm" name="financial" inputmode="decimal" value="${esc(v('financial') ?? '')}"></div>`
        : `<div class="col-12"><b>${esc(r.code)} · ${esc(r.title)}</b><div class="small muted">${esc(r.description || '')}</div><div class="small mt-1">Поточна оцінка: ${r.probability ?? '—'} × ${r.impact ?? '—'} = ${lvlBadge(r.level, r.score)} (автоматично)</div></div>`}
        <div class="col-md-6"><label class="form-label small mb-0">Власник / відповідальна особа</label><input class="form-control form-control-sm" name="owner" value="${esc(v('owner'))}"></div>
        <div class="col-md-3"><label class="form-label small mb-0">Стратегія</label>${sel('', [['', '—'], ...Object.entries(d.responses)], v('response'), 'name="response"')}</div>
        <div class="col-md-3"><label class="form-label small mb-0">Стан</label>${sel('', Object.entries(d.statuses), v('status', 'open'), 'name="status"')}</div>
        <div class="col-12"><label class="form-label small mb-0">Заходи реагування (що, хто, як)</label><textarea class="form-control form-control-sm" name="measures" rows="3">${esc(v('measures'))}</textarea></div>
        <div class="col-md-4"><label class="form-label small mb-0">Строк виконання заходів</label><input type="date" class="form-control form-control-sm" name="due" value="${esc(v('due'))}"></div>
        <div class="col-md-4"><label class="form-label small mb-0">Ймовірність після заходів</label>${sel('', scoreOpts(P_LABELS), v('residual_p'), 'name="residual_p"')}</div>
        <div class="col-md-4"><label class="form-label small mb-0">Вплив після заходів</label>${sel('', scoreOpts(I_LABELS), v('residual_i'), 'name="residual_i"')}</div>
      </form>`;
      modal(r ? `Ризик ${r.code}` : 'Новий ризик', html, [{ label: 'Скасувати' }, {
        label: r ? 'Зберегти' : 'Додати до реєстру', cls: 'btn-success', onClick: async (b) => {
          const body = Object.fromEntries(new FormData(b.querySelector('#rf')).entries());
          for (const k of ['probability', 'impact', 'residual_p', 'residual_i', 'bureau_id', 'financial', 'due', 'response']) if (body[k] === '') body[k] = null;
          if (r) await api(`risk/items/${r.id}`, { method: 'PATCH', body }); else await api('risk/items', { method: 'POST', body });
          toast(r ? 'Ризик оновлено' : 'Ризик додано'); this.render();
        },
      }]);
    },
    async genDoc(kind, btn) {
      const s = (await api('reports')).suggest;
      const res = await act(btn, () => api('reports/generate', { method: 'POST', body: { kind, period: s[kind].period } }), 'Документ сформовано');
      try { sessionStorage.setItem('corp.openDoc', String(res.documents[0].id)); } catch { /* */ }
      window.location.href = `${CFG.base}/corp/reporting`;
    },

    // ---------------- Дані профбюро
    async bureaus(t) {
      const d = await api('risk/data'); const can = d.can_edit; const mv = d.moves;
      const reg = mv.registry;
      const courseStr = (c) => [1, 2, 3, 4, 5, 6].map((n) => `<span class="text-nowrap">${n} к — ${c?.[n] ?? c?.[String(n)] ?? 0}</span>`).join(' · ');
      t.innerHTML = `
        <div class="row">
          <div class="col-xl-5">
            ${d.spilka?.active ? card('Реєстр членів — з SPILKA', `<p class="small mb-2 ${d.spilka.ok === false ? 'neg' : ''}">${d.spilka.at ? `${d.spilka.ok ? 'Синхронізовано' : 'Помилка синхронізації'} ${dt(d.spilka.at)}${d.spilka.ok ? `: отримано ${d.spilka.received}, з них членів ${d.spilka.members} (чинних ${d.spilka.active})` : ` — ${esc(d.spilka.error || '')}`}.` : 'Ще не синхронізовано.'} У VNESOK записів: <b>${d.members_count}</b>, діючих — <b>${d.members_active}</b>.</p>
              ${can ? '<div class="d-flex gap-2"><button class="btn btn-sm btn-primary" id="reg-sync"><i class="bi bi-arrow-repeat"></i> Синхронізувати</button><button class="btn btn-sm btn-outline-secondary ms-auto" id="reg-list">Члени та внески</button></div>' : ''}`)
            : card('Реєстр членів', `<p class="small mb-2">${reg ? `Імпортовано ${dt(reg.at)} (${esc(reg.by)}): <b>${reg.count}</b> записів з файлу «${esc(reg.file)}».` : 'Реєстр ще не імпортовано.'} У VNESOK записів: <b>${d.members_count}</b>, з них діючих членів — <b>${d.members_active}</b>.</p>
              
              ${can ? `<input type="file" class="form-control form-control-sm" id="reg-file" accept=".xlsx,.csv"><div class="form-check mt-1"><input class="form-check-input" type="checkbox" id="reg-replace" checked><label class="form-check-label small" for="reg-replace">Замінити попередній імпорт (ручні дані зберігаються)</label></div>
              <div class="d-flex gap-2 mt-2"><button class="btn btn-sm btn-primary" id="reg-go">Імпортувати</button><a class="btn btn-sm btn-outline-secondary" href="${fileUrl('risk/registry/template')}" target="_blank" rel="noopener">Шаблон реєстру</a><button class="btn btn-sm btn-outline-secondary ms-auto" id="reg-list">Переглянути членів</button></div>
              <div id="reg-res"></div>` : ''}`)}
            ${card('Внески — фінансова база', `<table class="table table-sm small mb-0"><tbody><tr><td class="muted">Членські внески за 4 квартали</td><td class="money">${uah(d.dues.year)}</td></tr><tr><td class="muted">За останній квартал (${esc(d.dues.last_quarter_key)})</td><td class="money">${uah(d.dues.last_quarter)}</td></tr><tr><td class="muted">Членів зараз</td><td class="text-end">${d.dues.members}</td></tr><tr><td class="muted">Внесок на члена за квартал / рік</td><td class="money">${uah(d.dues.per_member_quarter)} / ${uah(d.dues.per_member_year)}</td></tr></tbody></table>`)}
          </div>
          <div class="col-xl-7">
            ${card('Профбюро факультетів', `<div class="table-responsive"><table class="table table-sm corp-table small align-middle"><thead><tr><th>Код</th><th>Назва · склад за курсами</th><th class="text-end">Членів</th><th>Джерело</th>${can ? '<th></th>' : ''}</tr></thead><tbody>${mv.rows.map((r) => `<tr data-b="${r.bureau.id}"><td style="width:6.5rem">${can ? `<input class="form-control form-control-sm" data-k="code" value="${esc(r.bureau.code || '')}" style="text-align:left;min-width:0">` : esc(r.bureau.code)}</td><td>${can ? `<input class="form-control form-control-sm" data-k="name" value="${esc(r.bureau.name)}" style="text-align:left">` : esc(r.bureau.name)}<div class="muted mt-1">${courseStr(r.now.courses)}</div></td><td class="text-end">${r.now.active}</td><td>${esc({ registry: 'реєстр', manual: 'вручну' }[r.now.source] || '—')}</td>${can ? `<td><button class="btn btn-sm btn-outline-primary" data-bsave="${r.bureau.id}">Зберегти</button></td>` : ''}</tr>`).join('') || '<tr><td colspan="5" class="muted">Профбюро ще немає — імпортуйте реєстр або додайте вручну.</td></tr>'}</tbody></table></div>
              ${can ? '<div class="input-group input-group-sm"><input class="form-control" id="nb-code" placeholder="Код (напр. ФЕУП)" style="max-width:9rem"><input class="form-control" id="nb-name" placeholder="Назва факультету / профбюро"><button class="btn btn-outline-primary" id="nb-add">Додати профбюро</button></div>' : ''}`)}
          </div>
        </div>
        ${card('Рух членства за кварталами', `<div class="table-responsive"><table class="table table-sm corp-table small align-middle"><thead><tr><th>Профбюро</th>${mv.quarters.map((q) => `<th class="text-center">${esc(q.label)}${q.current ? ' <span class="muted">(поточний)</span>' : ''}</th>`).join('')}</tr></thead><tbody>
          ${mv.rows.map((r) => `<tr><td><b>${esc(r.bureau.code || r.bureau.name)}</b></td>${mv.quarters.map((q) => { const m = r.quarters[q.key]; return `<td class="text-center ${can ? 'clickable' : ''}" data-mv="${r.bureau.id}|${q.key}">${m.start_count == null ? '<span class="muted">—</span>' : `<div><b>${m.start_count}</b> <span class="muted">на початок</span></div><div class="text-nowrap"><span class="pos" title="Вступили">+${m.joined ?? 0}</span> · <span class="${m.left_voluntary ? 'neg' : 'muted'}" title="Вийшли за власним бажанням">−${m.left_voluntary ?? '?'} баж.</span> · <span class="muted" title="Вийшли у зв'язку із закінченням навчання">−${m.left_graduation ?? '?'} вип.</span>${m.left_other ? ` · <span class="muted" title="Інші причини">−${m.left_other} ін.</span>` : ''}</div>`}${m.source && m.source.includes('manual') ? '<div><span class="badge text-bg-light">вручну</span></div>' : ''}</td>`; }).join('')}</tr>`).join('')}
        </tbody></table></div><div class="small-note">+ — вступили; «баж.» — вийшли за власним бажанням; «вип.» — у зв'язку із закінченням навчання.</div>`)}
        <div class="row">
          <div class="col-xl-4">${card('Обов\'язкові посади профбюро', `<table class="table table-sm corp-table small align-middle"><thead><tr><th>Посада</th><th>Ключова</th>${can ? '<th></th>' : ''}</tr></thead><tbody>${d.positions.map((p) => `<tr data-p="${p.id}"><td>${can ? `<input class="form-control form-control-sm" data-k="title" value="${esc(p.title)}" style="text-align:left">` : esc(p.title)}${p.aliases ? `<div class="muted">у реєстрі: ${esc(p.aliases.split('|').filter(Boolean).join(', '))}</div>` : ''}</td><td class="text-center"><input type="checkbox" class="form-check-input" data-k="critical" ${p.critical ? 'checked' : ''} ${can ? '' : 'disabled'}></td>${can ? `<td class="text-nowrap"><button class="btn btn-sm btn-outline-primary" data-psave="${p.id}">✓</button> <button class="btn btn-sm btn-outline-danger" data-pdel="${p.id}">✕</button></td>` : ''}</tr>`).join('')}</tbody></table>${can ? '<div class="input-group input-group-sm"><input class="form-control" id="np-title" placeholder="Нова посада"><button class="btn btn-outline-primary" id="np-add">Додати</button></div>' : ''}`)}</div>
          <div class="col-xl-8">${card('Актив профбюро і кадровий резерв', `<div class="table-responsive"><table class="table table-sm corp-table small align-middle"><thead><tr><th>Профбюро</th><th>Посада</th><th>Виконавець</th><th>Курс</th><th>Резерв (наступник)</th><th>Джерело</th>${can ? '<th></th>' : ''}</tr></thead><tbody>${d.staff.map((s) => `<tr data-s="${s.id}"><td>${esc(d.bureaus.find((b) => b.id === s.bureau_id)?.code || '')}</td><td>${esc(s.position)}</td><td>${can ? `<input class="form-control form-control-sm" data-k="holder" value="${esc(s.holder || '')}" style="text-align:left">` : esc(s.holder || '')}</td><td>${can ? `<input class="form-control form-control-sm" data-k="course" value="${esc(s.course ?? '')}" style="width:3.5rem;min-width:0">` : esc(s.course ?? '')}</td><td>${can ? `<input class="form-control form-control-sm" data-k="reserve" value="${esc(s.reserve || '')}" style="text-align:left" placeholder="ПІБ резерву">` : esc(s.reserve || '—')}</td><td>${esc(s.source === 'registry' ? 'реєстр' : 'вручну')}</td>${can ? `<td class="text-nowrap"><button class="btn btn-sm btn-outline-primary" data-ssave="${s.id}">✓</button> <button class="btn btn-sm btn-outline-danger" data-sdel="${s.id}">✕</button></td>` : ''}</tr>`).join('') || '<tr><td colspan="7" class="muted">Виконавців ще не внесено.</td></tr>'}</tbody></table></div>
            ${can && d.bureaus.length ? `<div class="row g-1 mt-1"><div class="col-md-3">${sel('ns-b', d.bureaus.map((b) => [b.id, b.code || b.name]), '')}</div><div class="col-md-3">${sel('ns-p', d.positions.map((p) => [p.id, p.title]), '')}</div><div class="col-md-3"><input class="form-control form-control-sm" id="ns-h" placeholder="Виконавець"></div><div class="col-md-1"><input class="form-control form-control-sm" id="ns-c" placeholder="Курс"></div><div class="col-md-2"><button class="btn btn-sm btn-outline-primary w-100" id="ns-add">Додати</button></div></div>` : ''}
            `)}</div>
        </div>`;
      if (!can) return;
      $('#reg-go')?.addEventListener('click', (e) => act(e.currentTarget, async () => {
        const f = $('#reg-file').files[0]; if (!f) throw new Error('Оберіть файл реєстру');
        const fd = new FormData(); fd.append('file', f); fd.append('replace', $('#reg-replace').checked ? '1' : '0');
        const r = await api('risk/registry/import', { method: 'POST', form: fd });
        toast(`Імпортовано членів: ${r.members}, профбюро: ${r.bureaus}`);
        this.render().then(() => { const box = $('#reg-res'); if (box && r.warnings.length) box.innerHTML = `<div class="alert alert-warning small mt-2 mb-0">${r.warnings.map(esc).join('<br>')}</div>`; });
      }));
      $('#reg-list')?.addEventListener('click', () => { this.tab = 'members'; this.render(); });
      $('#reg-sync')?.addEventListener('click', (e) => act(e.currentTarget, () => api('link/sync', { method: 'POST' }), 'Реєстр синхронізовано з SPILKA').then(() => this.render()));
      $$('[data-bsave]').forEach((b) => b.addEventListener('click', () => { const tr = b.closest('tr'); act(b, () => api(`risk/bureaus/${b.dataset.bsave}`, { method: 'PATCH', body: Object.fromEntries($$('[data-k]', tr).map((i) => [i.dataset.k, i.value])) }), 'Збережено').then(() => this.render()); }));
      $('#nb-add')?.addEventListener('click', (e) => act(e.currentTarget, () => api('risk/bureaus', { method: 'POST', body: { code: $('#nb-code').value, name: $('#nb-name').value } }), 'Профбюро додано').then(() => this.render()));
      $$('[data-mv]').forEach((td) => td.addEventListener('click', () => {
        const [bid, qk] = td.dataset.mv.split('|'); const row = mv.rows.find((r) => String(r.bureau.id) === bid); const m = row.quarters[qk];
        const num = (k, l) => `<div class="col-6"><label class="form-label small mb-0">${l}</label><input class="form-control form-control-sm" name="${k}" inputmode="numeric" value="${esc(m[k] ?? '')}"></div>`;
        modal(`Рух членства · ${row.bureau.code || row.bureau.name} · ${mv.quarters.find((q) => q.key === qk).label}`, `<form class="row g-2" id="mvf">
          ${num('start_count', 'Членів на початок кварталу')}${num('joined', 'Вступили')}${num('left_voluntary', 'Вийшли за власним бажанням')}${num('left_graduation', 'Вийшли — закінчення навчання')}${num('left_other', 'Вийшли з інших причин')}
          <div class="col-12"><label class="form-label small mb-0">Розподіл за курсами на початок кварталу</label><div class="d-flex gap-1">${[1, 2, 3, 4, 5, 6].map((n) => `<input class="form-control form-control-sm" name="c${n}" placeholder="${n} к" title="${n} курс" value="${esc(m.courses?.[n] ?? m.courses?.[String(n)] ?? '')}">`).join('')}</div></div>
          <div class="col-12 small-note">Залиште поле порожнім, щоб брати значення з реєстру.</div></form>`, [{ label: 'Скасувати' }, {
          label: 'Зберегти', cls: 'btn-success', onClick: async (b) => {
            const fd = Object.fromEntries(new FormData(b.querySelector('#mvf')).entries()); const values = {}; const courses = {};
            for (const k of ['start_count', 'joined', 'left_voluntary', 'left_graduation', 'left_other']) values[k] = fd[k] === '' ? null : fd[k];
            for (let n = 1; n <= 6; n++) if (fd[`c${n}`] !== '') courses[n] = fd[`c${n}`];
            if (Object.keys(courses).length) values.courses = courses;
            await api('risk/moves', { method: 'PUT', body: { bureau_id: +bid, quarter: qk, values } }); toast('Рух членства збережено'); this.render();
          },
        }]);
      }));
      $$('[data-psave]').forEach((b) => b.addEventListener('click', () => { const tr = b.closest('tr'); act(b, () => api(`risk/positions/${b.dataset.psave}`, { method: 'PATCH', body: { title: $('[data-k=title]', tr).value, critical: $('[data-k=critical]', tr).checked } }), 'Збережено').then(() => this.render()); }));
      $$('[data-pdel]').forEach((b) => b.addEventListener('click', () => { if (confirm('Видалити посаду (і виконавців на ній)?')) act(b, () => api(`risk/positions/${b.dataset.pdel}`, { method: 'DELETE' }), 'Видалено').then(() => this.render()); }));
      $('#np-add')?.addEventListener('click', (e) => act(e.currentTarget, () => api('risk/positions', { method: 'POST', body: { title: $('#np-title').value } }), 'Посаду додано').then(() => this.render()));
      $$('[data-ssave]').forEach((b) => b.addEventListener('click', () => { const tr = b.closest('tr'); act(b, () => api(`risk/staff/${b.dataset.ssave}`, { method: 'PATCH', body: Object.fromEntries($$('[data-k]', tr).map((i) => [i.dataset.k, i.value])) }), 'Збережено').then(() => this.render()); }));
      $$('[data-sdel]').forEach((b) => b.addEventListener('click', () => act(b, () => api(`risk/staff/${b.dataset.sdel}`, { method: 'DELETE' }), 'Видалено').then(() => this.render())));
      $('#ns-add')?.addEventListener('click', (e) => act(e.currentTarget, () => api('risk/staff', { method: 'POST', body: { bureau_id: $('#ns-b').value, position_id: $('#ns-p').value, holder: $('#ns-h').value, course: $('#ns-c').value } }), 'Додано').then(() => this.render()));
    },

    // ---------------- Члени та внески (борг, справи про виключення, зв'язок із SPILKA)
    mf: { q: '', bureau: '', debt: '', method: '' }, mopen: new Set(),
    async members(t) {
      if (!this.can) { t.innerHTML = card('Члени та внески', ''); return; }
      const [d, x, ln] = await Promise.all([api('risk/dues'), api('risk/expel'), api('link/status')]);
      this.dd = d; this.xx = x;
      const T = d.totals; const pd = ln.spilka; const v = ln.vault; const rt = ln.strike || {};
      const held = x.cases.filter((c) => c.status === 'held').length;
      const ready = x.cases.filter((c) => c.status === 'ready').length;
      const asOf = d.as_of ? fmtD(d.as_of) : '—';
      t.innerHTML = `
        <div class="corp-kpis">
          <div class="corp-kpi"><div class="lbl">Членів (облік внесків)</div><div class="val">${T.members}</div><div class="sub">чинні члени з реєстру</div></div>
          <div class="corp-kpi"><div class="lbl">Боргу немає</div><div class="val pos">${T.none}</div><div class="sub">${esc(d.eval_label)} оплачено</div></div>
          <div class="corp-kpi"><div class="lbl">Борг 1–2 місяці</div><div class="val" style="color:var(--lvl-medium)">${T['1'] + T['2']}</div><div class="sub">1 міс. — ${T['1']} · 2 міс. — ${T['2']}</div></div>
          <div class="corp-kpi"><div class="lbl">Борг 3 місяці і більше</div><div class="val ${T['3+'] ? 'neg' : ''}">${T['3+']}</div><div class="sub">підстава для справи про виключення</div></div>
          <div class="corp-kpi"><div class="lbl">Сума боргу</div><div class="val">${uah(T.amount)}</div><div class="sub">внесок ${uah(d.fee)} / міс., облік з ${esc(mLabelGen(d.since))}</div></div>
        </div>
        ${d.stale ? `<div class="alert alert-warning small py-2">Банківські дані — станом на <b>${asOf}</b>: борг рахується за ${esc(d.eval_label)} включно. Підключіть monobank або імпортуйте свіжу виписку, щоб урахувати ${esc(d.eval_label)} і далі.</div>` : `<div class="small-note mb-2">Банківські дані станом на ${asOf}.</div>`}
        ${held ? `<div class="alert alert-danger small py-2 d-flex align-items-center gap-2"><div>Утримано справ про виключення: <b>${held}</b> — документи сформовано, але не надіслано (запобіжник від масового надсилання). Перевірте спосіб сплати боржників (зокрема відрахування зі стипендії).</div><button class="btn btn-sm btn-danger ms-auto" id="x-release">Надіслати утримані</button></div>` : ''}
        <div class="mb-3">
            <div class="corp-toolbar">
              <input class="form-control form-control-sm w-auto" id="mq" placeholder="Пошук: ПІБ, група…" value="${esc(this.mf.q)}" style="min-width:200px">
              ${sel('mbu', [['', 'Усі профбюро'], ...d.bureaus.map((b) => [b.id, b.code || b.name])], this.mf.bureau, 'style="width:auto"')}
              ${sel('mdb', [['', 'Будь-який борг'], ['none', 'Немає'], ['1', '1 місяць'], ['2', '2 місяці'], ['3+', '3 місяці і більше'], ['any', 'Є борг'], ['unrel', 'Спосіб сплати не визначено']], this.mf.debt, 'style="width:auto"')}
              ${sel('mme', [['', 'Будь-який спосіб'], ...Object.entries(d.methods).filter(([k]) => k !== 'auto'), ['unknown', 'Не визначено']], this.mf.method, 'style="width:auto"')}
              <span class="corp-spacer"></span><span class="small muted" id="mcount"></span>
            </div>
            <div class="card"><div class="card-body p-0"><div class="table-responsive"><table class="table table-sm corp-table align-middle mb-0" id="mt">
              <thead><tr><th>Член профспілки</th><th>Профбюро</th><th>Курс · група</th><th>Спосіб сплати</th><th>Сплачено до</th><th>Остання сплата</th><th>Борг</th><th class="text-end">Сума</th><th>Справа</th></tr></thead><tbody></tbody></table></div></div></div>
            
          </div>

        ${card('Справи про виключення за несплату внесків', `<div class="d-flex flex-wrap gap-2 align-items-center mb-2 small">
            <span class="muted">Остання перевірка: ${x.last_run ? `${dt(x.last_run.at)} · нових ${x.last_run.created}, закрито ${x.last_run.closed}` : '—'}</span>
            <button class="btn btn-sm btn-outline-primary ms-auto" id="x-run"><i class="bi bi-search"></i> Перевірити зараз</button></div>
          <div class="table-responsive"><table class="table table-sm corp-table small align-middle mb-0"><thead><tr><th>№</th><th>Член профспілки</th><th>Профбюро</th><th>Борг</th><th>Станом на</th><th>Стан</th><th>Документи</th><th>Склав текст</th><th></th></tr></thead><tbody>
          ${x.cases.map((c) => `<tr class="${c.open ? '' : 'muted'}"><td>${c.id}</td><td>${esc(c.full_name)}</td><td>${esc(c.bureau)}</td><td>${debtBadge({ key: c.debt_months >= 3 ? '3+' : String(c.debt_months), label: plural(c.debt_months), color: c.debt_months >= 3 ? 'red' : 'yellow' })} <span class="muted">${uah(c.debt_amount)}</span></td><td>${fmtD(c.as_of)}</td>
            <td>${esc(c.status_label)}${c.sent_at ? `<div class="muted">${dt(c.sent_at)}</div>` : ''}${c.note ? `<div class="muted">${esc(c.note)}</div>` : ''}</td>
            <td class="text-nowrap">${c.files.map((f) => `<a class="me-2" href="${fileUrl(`risk/expel/${c.id}/files/${f.idx}`)}" target="_blank" rel="noopener">${esc(f.fmt.toUpperCase())}</a>`).join('')}</td>
            <td class="muted">${esc(c.ai || '')}</td>
            <td class="text-nowrap">${c.open ? `${['held', 'ready'].includes(c.status) ? `<button class="btn btn-sm btn-outline-danger" data-x="send" data-id="${c.id}">Надіслати</button> ` : ''}<button class="btn btn-sm btn-outline-secondary" data-x="regen" data-id="${c.id}" title="Сформувати документи знову за поточними даними">↻</button> <button class="btn btn-sm btn-outline-secondary" data-x="excluded" data-id="${c.id}">Виключено</button> <button class="btn btn-sm btn-link" data-x="cancelled" data-id="${c.id}">Скасувати</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="9" class="muted">Справ немає.</td></tr>'}
          </tbody></table></div>
          `)}
        <div class="row">
          <div class="col-xl-7">${card(`Нерозпізнані платежі (${d.unmatched.length + d.ambiguous.length})`, `<div class="table-responsive" style="max-height:26rem;overflow:auto"><table class="table table-sm corp-table small align-middle mb-0"><thead><tr><th>Дата</th><th class="text-end">Сума</th><th>Платник · призначення</th><th>Чий внесок</th></tr></thead><tbody>
            ${[...d.ambiguous.map((p) => ({ ...p, amb: true })), ...d.unmatched].map((p) => `<tr><td class="text-nowrap">${fmtD(p.date)}</td><td class="money">${uah(p.amount)}</td><td>${esc(p.payer)}<div class="muted">${esc(p.purpose)}</div>${p.amb ? '<div class="small" style="color:var(--lvl-high)">кілька членів з таким ім\'ям</div>' : ''}</td>
              <td style="min-width:14rem"><select class="form-select form-select-sm" data-assign="${esc(p.ext_id)}"><option value="">— оберіть члена —</option>${p.candidates.map((c) => `<option value="${c.id}">★ ${esc(c.name)}</option>`).join('')}<option value="0">Не внесок члена (ігнорувати)</option>${d.members.map((m) => `<option value="${m.id}">${esc(m.full_name)} · ${esc(m.bureau || '')}</option>`).join('')}</select></td></tr>`).join('') || '<tr><td colspan="4" class="muted">Усі внески зіставлено з членами.</td></tr>'}
          </tbody></table></div>`)}</div>
          <div class="col-xl-5">${card('Параметри обліку внесків', `<form class="row g-2 small" id="dsf">
            <div class="col-6"><label class="form-label mb-0">Внесок на місяць, грн</label><input class="form-control form-control-sm" name="fee" value="${esc(d.settings.fee)}"></div>
            <div class="col-6"><label class="form-label mb-0">Новий розмір діє з (місяць)</label><input type="month" class="form-control form-control-sm" name="fee_from" title="Лише якщо змінюєте розмір внеску; порожньо — з поточного місяця. Попередні місяці рахуються за старим розміром."></div>
            ${(d.settings.fee_history || []).length ? `<div class="col-12 small muted">Історія розміру: ${d.settings.fee_history.map((h) => `${esc(h.prev)} → <b>${esc(h.fee)}</b> грн з ${esc(h.from)}`).join('; ')}</div>` : ''}
            <div class="col-6"><label class="form-label mb-0">Облік боргу з (місяць)</label><input type="month" class="form-control form-control-sm" name="since" value="${esc(d.settings.since)}"></div>
            <div class="col-6"><label class="form-label mb-0">Справа про виключення з, міс.</label><input class="form-control form-control-sm" name="expel_months" value="${esc(d.settings.expel_months)}"></div>
            <div class="col-6"><label class="form-label mb-0">Строк погашення в повідомленні, днів</label><input class="form-control form-control-sm" name="notice_days" value="${esc(d.settings.notice_days)}"></div>
            <div class="col-6"><label class="form-label mb-0">Утримувати, якщо нових справ більше за</label><input class="form-control form-control-sm" name="mass_limit" value="${esc(d.settings.mass_limit)}"></div>
            <div class="col-6 d-flex align-items-end"><div class="form-check"><input class="form-check-input" type="checkbox" name="auto_expel" id="dsf-auto" ${d.settings.auto_expel ? 'checked' : ''}><label class="form-check-label" for="dsf-auto">Надсилати документи автоматично</label></div></div>
            <div class="col-12"><label class="form-label mb-0">Підстава в Статуті (для документів)</label><input class="form-control form-control-sm" name="statute_basis" value="${esc(d.settings.statute_basis)}" placeholder="пунктів 18–19 Статуту Профспілки працівників освіти і науки України"></div>
            ${d.settings.statute_basis ? '' : '<div class="col-12"><div class="small" style="color:var(--lvl-high)">Пункт Статуту не вказано — у документах буде загальне посилання на Статут.</div></div>'}
            <div class="col-12"><label class="form-label mb-0">Імовірність виходу боржника (ризик-аналітика): 1 міс.; 2 міс.; 3+ міс., %</label><input class="form-control form-control-sm" name="debt_w" value="${d.settings.debt_w.map((w) => +(w * 100).toFixed(1)).join('; ')}"></div>
            <div class="col-12"><button class="btn btn-sm btn-success" type="submit">Зберегти</button></div></form>`)}</div>
        </div>
        <div class="row">
            <div class="col-lg-4">${card('Джерело реєстру', pd.active || pd.configured ? `<div class="small mb-1"><b>SPILKA</b>${pd.active ? '' : ' <span class="muted">(не підключено)</span>'}</div>
              <div class="small ${pd.ok === false ? 'neg' : 'muted'}">${pd.at ? `${pd.ok ? 'Синхронізовано' : 'Помилка'} ${dt(pd.at)}${pd.ok ? ` · отримано ${pd.received}, чинних ${pd.active}` : `: ${esc(pd.error || '')}`}` : 'Ще не синхронізовано'}</div>
              <button class="btn btn-sm btn-outline-primary w-100 mt-2" id="l-sync"><i class="bi bi-arrow-repeat"></i> Синхронізувати</button>
              <div class="small-note mt-1">${pd.active ? `Автоматично — кожні ${pd.every_minutes} хв.` : 'Не підключено.'}</div>`
              : `<div class="small mb-1"><b>Файл реєстру</b></div>`)}
            </div><div class="col-lg-4">${card('Захист даних', `<table class="table table-sm small mb-0"><tbody>
              <tr><td class="muted">ПІБ членів</td><td>${v.plaintext ? `<span class="neg">не зашифровано: ${v.plaintext}</span>` : 'зашифровано'}</td></tr>
            </tbody></table>`)}
            </div><div class="col-lg-4">${card('Сповіщення', `<table class="table table-sm small mb-0"><tbody>
              <tr><td class="muted">Пошта</td><td>${x.mail ? '<span class="pos">налаштовано</span>' : '<span class="muted">вимкнено</span>'}<div class="muted">${x.recipients.map(esc).join(', ')}</div></td></tr>
              <tr><td class="muted">Strike</td><td>${rt.strike_configured ? `<span class="pos">${esc(rt.room)}</span>` : '<span class="muted">не підключено</span>'}<div class="muted">у черзі: ${rt.pending}${rt.failed ? `, з помилкою: ${rt.failed}` : ''}</div>${rt.last_error ? `<div class="neg">${esc(rt.last_error)}</div>` : ''}</td></tr>
              <tr><td class="muted">Текст документів</td><td>${x.ai_local ? '<span class="pos">ШІ</span>' : '<span class="muted">шаблон</span>'}</td></tr>
            </tbody></table>${rt.strike_configured && (rt.pending || rt.failed) ? '<button class="btn btn-sm btn-outline-secondary w-100 mt-2" id="r-flush">Надіслати чергу в Strike</button>' : ''}`)}
            </div>
        </div>`;
      this.drawMembers();
      const on = (id, k, ev = 'change') => $(`#${id}`).addEventListener(ev, (e) => { this.mf[k] = e.target.value; this.drawMembers(); });
      on('mq', 'q', 'input'); on('mbu', 'bureau'); on('mdb', 'debt'); on('mme', 'method');
      $('#mt tbody').addEventListener('click', (e) => {
        if (e.target.closest('select,button,a')) return;
        const tr = e.target.closest('tr[data-m]'); if (!tr) return;
        const id = +tr.dataset.m; this.mopen.has(id) ? this.mopen.delete(id) : this.mopen.add(id); this.drawMembers();
      });
      $('#mt tbody').addEventListener('change', (e) => {
        const s = e.target.closest('[data-method]'); if (!s) return;
        act(null, () => api(`risk/dues/members/${s.dataset.method}/method`, { method: 'PUT', body: { method: s.value } }), 'Спосіб сплати збережено').then(() => this.render());
      });
      $$('[data-assign]').forEach((s) => s.addEventListener('change', () => { if (s.value === '') return; act(null, () => api('risk/dues/assign', { method: 'POST', body: { ext_id: s.dataset.assign, member_id: s.value === '0' ? null : +s.value } }), 'Платіж призначено').then(() => this.render()); }));
      $('#l-sync')?.addEventListener('click', (e) => act(e.currentTarget, () => api('link/sync', { method: 'POST' }), 'Реєстр синхронізовано з SPILKA').then(() => this.render()));
      $('#r-flush')?.addEventListener('click', (e) => act(e.currentTarget, () => api('link/strike/flush', { method: 'POST', body: { retry: true } }), 'Чергу надіслано').then(() => this.render()));
      $('#x-run').addEventListener('click', (e) => act(e.currentTarget, () => api('risk/expel/run', { method: 'POST' }), 'Перевірено').then(() => this.render()));
      $('#x-release')?.addEventListener('click', (e) => { if (confirm('Надіслати всі утримані справи на пошту й у Strike?')) act(e.currentTarget, () => api('risk/expel/release', { method: 'POST' }), 'Надіслано').then(() => this.render()); });
      $$('[data-x]').forEach((b) => b.addEventListener('click', () => {
        const id = b.dataset.id; const k = b.dataset.x;
        if (k === 'send') return act(b, () => api(`risk/expel/${id}/send`, { method: 'POST' }), 'Документи надіслано').then(() => this.render());
        if (k === 'regen') return act(b, () => api(`risk/expel/${id}/regenerate`, { method: 'POST' }), 'Документи сформовано знову').then(() => this.render());
        const note = prompt(k === 'excluded' ? 'Номер і дата постанови профкому (необов\'язково):' : 'Причина скасування (напр., поважна причина, помилка зіставлення):');
        if (note === null) return null;
        return act(b, () => api(`risk/expel/${id}/status`, { method: 'PUT', body: { status: k, note } }), 'Збережено').then(() => this.render());
      }));
      $('#dsf').addEventListener('submit', (e) => {
        e.preventDefault();
        const fd = new FormData(e.target); const body = Object.fromEntries(fd.entries());
        body.auto_expel = !!e.target.auto_expel.checked;
        if (!body.fee_from) delete body.fee_from;
        body.debt_w = String(body.debt_w || '').split(/[;\s]+/).filter(Boolean).map((x) => Number(x.replace(',', '.')) / 100);
        act(e.submitter, () => api('risk/dues/settings', { method: 'PUT', body }), 'Параметри збережено').then(() => this.render());
      });
    },
    drawMembers() {
      const d = this.dd; const f = this.mf; const tb = $('#mt tbody'); if (!tb) return;
      const rows = d.members.filter((m) => {
        if (f.bureau && String(m.bureau_id) !== f.bureau) return false;
        const k = m.category?.key;
        if (f.debt === 'any' && !(m.debt_months > 0)) return false;
        if (f.debt === 'unrel' && m.reliable !== false) return false;
        if (f.debt && !['any', 'unrel'].includes(f.debt) && k !== f.debt) return false;
        if (f.method && m.method !== f.method) return false;
        if (f.q) { const s = `${m.full_name} ${m.grp || ''} ${m.bureau || ''}`.toLowerCase(); if (!f.q.toLowerCase().split(/\s+/).every((w) => s.includes(w))) return false; }
        return true;
      });
      $('#mcount').textContent = `${rows.length} з ${d.members.length}`;
      const M = d.methods;
      tb.innerHTML = rows.map((m) => `<tr class="clickable" data-m="${m.id}">
          <td style="min-width:11rem"><b>${esc(m.full_name)}</b>${m.position ? `<div class="muted small">${esc(m.position)}</div>` : ''}</td><td>${esc(m.bureau || '')}</td>
          <td class="small">${m.course ? `${m.course} к` : ''}${m.grp ? ` · ${esc(m.grp)}` : ''}</td>
          <td><select class="form-select form-select-sm" data-method="${m.id}" style="min-width:8.5rem;max-width:11rem">${Object.entries(M).map(([k, l]) => `<option value="${k}" ${(m.method_set || 'auto') === k ? 'selected' : ''}>${esc(k === 'auto' ? `Авто: ${m.method_hint === 'stipend' ? 'через стипендію (SPILKA)' : m.method === 'individual' ? 'особисто' : 'не визначено'}` : l)}</option>`).join('')}</select></td>
          <td class="small text-nowrap">${m.paid_until ? esc(mLabel(m.paid_until)) : '—'}</td>
          <td class="small text-nowrap">${m.last_payment ? `${fmtD(m.last_payment.date)}<div class="muted">${uah(m.last_payment.amount)}</div>` : '—'}</td>
          <td>${debtBadge(m.category)}</td><td class="money">${m.debt_amount ? uah(m.debt_amount) : '—'}</td>
          <td class="small">${m.case ? `<span class="badge text-bg-danger" title="${esc(m.case.status_label)}">№ ${m.case.id}</span>` : ''}</td></tr>
        ${this.mopen.has(m.id) ? `<tr class="risk-detail"><td colspan="9"><div class="row small g-3"><div class="col-md-4"><div class="muted">Несплачені місяці</div>${m.debt_list?.length ? m.debt_list.map((k) => esc(mLabel(k))).join(', ') : 'немає'}<div class="muted mt-2">Облік з</div>${esc(mLabelGen(m.start || ''))}${m.joined_on ? ` (вступ ${fmtD(m.joined_on)})` : ''}${m.case ? `<div class="muted mt-2">Справа про виключення</div>№ ${m.case.id}: ${esc(m.case.status_label)}` : ''}</div>
          <div class="col-md-8"><div class="muted">Зараховані платежі</div>${m.payments?.length ? `<table class="table table-sm mb-0"><tbody>${m.payments.slice().reverse().map((p) => `<tr><td class="text-nowrap">${fmtD(p.date)}</td><td class="money">${uah(p.amount)}</td><td>${esc(p.payer)}<div class="muted">${esc(p.purpose)}</div></td><td class="muted">${esc({ payer: 'за платником', purpose: 'за призначенням', manual: 'вручну' }[p.match] || '')}</td></tr>`).join('')}</tbody></table>` : '<div>Платежів не знайдено.</div>'}</div></div></td></tr>` : ''}`).join('') || '<tr><td colspan="9" class="text-center muted p-3">Немає членів за фільтром</td></tr>';
    },

    // ---------------- Комплаєнс-календар
    cf: { group: '', show: 'window', bureau: '' },
    async compliance(t) {
      const r = await api('risk/compliance'); const can = r.can_edit; const today = new Date().toISOString().slice(0, 10);
      const ST = { filed: ['Подано', 'pos'], pending: ['Очікується', ''], na: ['Не застосовується', 'muted'], untracked: ['До початку обліку', 'muted'] };
      const ev = r.events;
      const overdue = ev.filter((e) => e.overdue).length; const soon = ev.filter((e) => e.status === 'pending' && e.days_left >= 0 && e.days_left <= 30).length;
      const late = ev.filter((e) => e.late && e.due > new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10)).length;
      t.innerHTML = `
        <div class="corp-kpis">
          <div class="corp-kpi"><div class="lbl">Прострочено</div><div class="val ${overdue ? 'neg' : ''}">${overdue}</div><div class="sub">не подано після строку</div></div>
          <div class="corp-kpi"><div class="lbl">Найближчі 30 днів</div><div class="val">${soon}</div><div class="sub">строків попереду</div></div>
          <div class="corp-kpi"><div class="lbl">Із запізненням за рік</div><div class="val ${late ? 'neg' : ''}">${late}</div><div class="sub">за податкову звітність — штраф за п. 120.1 ПКУ</div></div>
          <div class="corp-kpi"><div class="lbl">Облік строків ведеться з</div><div class="val" style="font-size:1.1rem">${fmtD(r.since)}</div><div class="sub">раніші строки — «до початку обліку»</div></div>
        </div>
        <div class="corp-toolbar">
          ${sel('cg', [['', 'Усі групи'], ...Object.entries(r.groups)], this.cf.group, 'style="width:auto"')}
          ${sel('cw', [['window', '−90 … +120 днів'], ['problems', 'Лише проблемні'], ['all', 'Усі (рік назад, пів року вперед)']], this.cf.show, 'style="width:auto"')}
          <span class="corp-spacer"></span>
          ${can ? `<label class="small muted">Облік з</label><input type="date" class="form-control form-control-sm w-auto" id="since" value="${esc(r.since)}"><button class="btn btn-sm btn-outline-secondary" id="since-save">Зберегти</button>` : ''}
        </div>
        <div class="card"><div class="card-body p-0"><div class="table-responsive"><table class="table table-sm corp-table align-middle mb-0"><thead><tr><th>Строк</th><th>Зобов'язання</th><th>Період</th><th>Профбюро</th><th>Відповідальний</th><th>Стан</th>${can ? '<th>Дії</th>' : ''}</tr></thead><tbody id="ct"></tbody></table></div></div></div>
        ${card('Зобов\'язання (довідник)', `<div class="table-responsive"><table class="table table-sm corp-table small align-middle"><thead><tr><th>Зобов'язання</th><th>Група</th><th>Періодичність</th><th>Вплив (1–5)</th><th>Штраф, грн</th><th>Активне</th>${can ? '<th></th>' : ''}</tr></thead><tbody>${r.items.map((i) => `<tr data-i="${i.id}"><td><b>${esc(i.title)}</b><div class="muted">${esc(i.basis || '')}</div>${i.condition ? `<div class="muted fst-italic">${esc(i.condition)}</div>` : ''}</td><td>${esc(i.group_label)}</td><td>${esc({ annual: 'щороку', quarterly: 'щокварталу', monthly: 'щомісяця', halfyear: 'щопівроку', once: 'разово' }[i.recurrence])}</td><td>${can ? `<input class="form-control form-control-sm" data-k="severity" value="${i.severity}" style="width:3.5rem;min-width:0">` : i.severity}</td><td>${can ? `<input class="form-control form-control-sm" data-k="fine" value="${esc(i.fine ?? '')}" style="width:6rem">` : esc(i.fine ?? '—')}</td><td class="text-center"><input type="checkbox" class="form-check-input" data-k="active" ${i.active ? 'checked' : ''} ${can ? '' : 'disabled'}></td>${can ? `<td class="text-nowrap"><button class="btn btn-sm btn-outline-primary" data-isave="${i.id}">✓</button>${i.builtin ? '' : ` <button class="btn btn-sm btn-outline-danger" data-idel="${i.id}">✕</button>`}</td>` : ''}</tr>`).join('')}</tbody></table></div>
          ${can ? `<hr><div class="small fw-semibold mb-1">Додати зобов'язання (інші закони, статут, внутрішні строки)</div><div class="row g-1">
            <div class="col-md-5"><input class="form-control form-control-sm" id="ni-title" placeholder="Назва зобов'язання"></div>
            <div class="col-md-4"><input class="form-control form-control-sm" id="ni-basis" placeholder="Підстава (закон, стаття, пункт статуту)"></div>
            <div class="col-md-3">${sel('ni-group', Object.entries(r.groups), 'standards')}</div>
            <div class="col-md-3">${sel('ni-rec', [['once', 'Разово (дата)'], ['annual', 'Щороку (дата)'], ['monthly', 'Щомісяця (днів після)'], ['quarterly', 'Щокварталу (днів після)']], 'once')}</div>
            <div class="col-md-3"><input type="date" class="form-control form-control-sm" id="ni-date" title="Дата для разового / щорічного"></div>
            <div class="col-md-2"><input class="form-control form-control-sm" id="ni-days" placeholder="Днів після" inputmode="numeric"></div>
            <div class="col-md-2"><input class="form-control form-control-sm" id="ni-resp" placeholder="Відповідальний"></div>
            <div class="col-md-1"><input class="form-control form-control-sm" id="ni-sev" placeholder="Вплив" value="3"></div>
            <div class="col-md-1"><button class="btn btn-sm btn-outline-primary w-100" id="ni-add">+</button></div></div>` : ''}`)}`;
      const draw = () => {
        const lo = new Date(Date.now() - 90 * 864e5).toISOString().slice(0, 10); const hi = new Date(Date.now() + 120 * 864e5).toISOString().slice(0, 10);
        const list = ev.filter((e) => (!this.cf.group || e.group_key === this.cf.group)
          && (this.cf.show === 'all' || (this.cf.show === 'problems' ? (e.overdue || e.late || (e.status === 'pending' && e.days_left <= 14)) : (e.due >= lo && e.due <= hi))));
        $('#ct').innerHTML = list.map((e) => {
          const [l, c] = ST[e.status] || [e.status, ''];
          const state = e.overdue ? '<span class="badge text-bg-danger">Прострочено</span>' : e.status === 'filed' ? `<span class="pos">Подано ${fmtD(e.filed_on)}</span>${e.late ? ' <span class="badge text-bg-warning">із запізненням</span>' : ''}` : `<span class="${c}">${l}</span>${e.status === 'pending' && e.days_left >= 0 ? ` <span class="muted small">через ${e.days_left} дн.</span>` : ''}`;
          return `<tr class="${e.overdue ? 'row-overdue' : ''}"><td class="text-nowrap ${e.due < today && e.status === 'pending' ? 'neg' : ''}">${fmtD(e.due)}</td><td>${esc(e.title)}<div class="small muted">${esc(e.authority)} · ${esc(e.group_label)}</div></td><td class="small">${esc(e.period_label)}</td><td class="small">${esc(e.bureau_name)}</td><td class="small">${esc(e.responsible || '')}</td><td class="small">${state}${e.auto_note ? `<div class="muted">${esc(e.auto_note)}</div>` : ''}${e.manual ? '' : '<div class="muted"><i class="bi bi-cpu"></i> авто</div>'}</td>
            ${can ? `<td class="text-nowrap"><button class="btn btn-sm btn-outline-success" data-ev="${e.id}" data-st="filed" title="Позначити поданим">Подано</button> <button class="btn btn-sm btn-outline-secondary" data-ev="${e.id}" data-st="na" title="Не застосовується">Н/З</button>${e.manual ? ` <button class="btn btn-sm btn-link" data-ev="${e.id}" data-st="auto" title="Повернути автоматичне визначення">↺</button>` : ''}</td>` : ''}</tr>`;
        }).join('') || `<tr><td colspan="${can ? 7 : 6}" class="text-center muted p-3">Немає строків за фільтром</td></tr>`;
      };
      draw();
      $('#cg').addEventListener('change', (e) => { this.cf.group = e.target.value; draw(); });
      $('#cw').addEventListener('change', (e) => { this.cf.show = e.target.value; draw(); });
      if (!can) return;
      $('#ct').addEventListener('click', (e) => {
        const b = e.target.closest('[data-ev]'); if (!b) return;
        if (b.dataset.st === 'filed') {
          modal('Позначити поданим', `<label class="form-label small mb-0">Дата подання</label><input type="date" class="form-control form-control-sm" id="fd-d" value="${today}"><div class="form-check mt-2"><input class="form-check-input" type="checkbox" id="fd-f"><label class="form-check-label small" for="fd-f">Застосовано штраф</label></div><label class="form-label small mb-0 mt-2">Примітка (номер квитанції тощо)</label><input class="form-control form-control-sm" id="fd-n">`, [{ label: 'Скасувати' }, { label: 'Зберегти', cls: 'btn-success', onClick: async (m) => { await api(`risk/compliance/events/${b.dataset.ev}`, { method: 'PATCH', body: { status: 'filed', filed_on: m.querySelector('#fd-d').value, fined: m.querySelector('#fd-f').checked, note: m.querySelector('#fd-n').value } }); toast('Позначено'); this.render(); } }]);
        } else act(b, () => api(`risk/compliance/events/${b.dataset.ev}`, { method: 'PATCH', body: { status: b.dataset.st } }), 'Збережено').then(() => this.render());
      });
      $('#since-save').addEventListener('click', (e) => act(e.currentTarget, () => api('risk/settings', { method: 'PUT', body: { compliance_since: $('#since').value } }), 'Дату початку обліку змінено').then(() => this.render()));
      $$('[data-isave]').forEach((b) => b.addEventListener('click', () => { const tr = b.closest('tr'); act(b, () => api(`risk/compliance/items/${b.dataset.isave}`, { method: 'PATCH', body: { severity: $('[data-k=severity]', tr).value, fine: $('[data-k=fine]', tr).value, active: $('[data-k=active]', tr).checked } }), 'Збережено').then(() => this.render()); }));
      $$('[data-idel]').forEach((b) => b.addEventListener('click', () => { if (confirm('Видалити зобов\'язання?')) act(b, () => api(`risk/compliance/items/${b.dataset.idel}`, { method: 'DELETE' }), 'Видалено').then(() => this.render()); }));
      $('#ni-add').addEventListener('click', (e) => act(e.currentTarget, () => {
        const rec = $('#ni-rec').value; const dte = $('#ni-date').value; const days = $('#ni-days').value;
        let rule;
        if (rec === 'once') { if (!dte) throw new Error('Вкажіть дату'); rule = { type: 'date', date: dte }; }
        else if (rec === 'annual') { if (!dte) throw new Error('Вкажіть дату (щороку)'); rule = { type: 'annual_md', month: +dte.slice(5, 7), day: +dte.slice(8, 10) }; }
        else rule = { type: rec === 'monthly' ? 'after_month' : 'after_quarter', days: +days || 0 };
        return api('risk/compliance/items', { method: 'POST', body: { title: $('#ni-title').value, basis: $('#ni-basis').value, group_key: $('#ni-group').value, recurrence: rec === 'annual' ? 'annual' : rec, rule, responsible: $('#ni-resp').value, severity: $('#ni-sev').value, authority: { tax: 'ДПС', standards: 'інше', internal: 'ППОС', bureau: 'Профбюро' }[$('#ni-group').value] } });
      }, 'Зобов\'язання додано').then(() => this.render()));
    },

    // ---------------- Методика
    method(t) {
      const d = this.data; const s = d.settings; const can = this.can;
      const arr = (k, pct = true) => (can ? `<input class="form-control form-control-sm" data-set="${k}" value="${s[k].map((x) => (pct ? +(x * 100).toFixed(2) : x)).join('; ')}">` : esc(s[k].map((x) => (pct ? `${+(x * 100).toFixed(2)} %` : x)).join(' · ')));
      t.innerHTML = `<div class="row"><div class="col-xl-7">
        ${card('Методика оцінювання ризиків', `<div class="small">
          <p>Ризик-аналітика ППОС ОНЕУ побудована за <b>ДСТУ ISO 31000:2018</b> «Менеджмент ризиків. Принципи та настанови» і моделлю трьох ліній: <b>профбюро факультетів</b> та їхній актив — перша лінія (носії ризиків, виконують заходи); <b>Головний бухгалтер</b> — друга лінія (методика, реєстр, моніторинг, комплаєнс); <b>ревізійна комісія</b> — третя лінія (незалежна перевірка).</p>
          <p><b>Оцінка:</b> ймовірність (1–5) × вплив (1–5) = бал 1–25. Рівні: ${d.levels.map((l) => `<span class="badge lvl-${l.key}">${esc(l.label)} ≤ ${l.max}</span>`).join(' ')}.</p>
          <ul class="ps-3">
            <li><b>Вихід за власним бажанням</b> — прогнозна квартальна частка виходів = 50 % останнього кварталу + 50 % середнього за три попередні; ймовірність визначається за межами шкали (параметри праворуч); вплив — річні внески тих, хто ймовірно вийде (очікувані виходи × внесок на члена за квартал × 4), відносно річних внесків ППОС.</li>
            <li><b>Закінчення навчання</b> — очікувані виходи = 4 курс × (1 − частка вступу до магістратури) + 6 курс × 100 %; вплив — як вище.</li>
            <li><b>Законодавство і документи</b> — комплаєнс-календар: прострочення → ймовірність 5; інакше — частка запізнень за рік (+1, якщо строк менш ніж за 14 днів); вплив — найбільший вплив зобов'язань під загрозою; фінансова оцінка — штрафи п. 120.1 ПКУ (${uah(s.fine_first)} / ${uah(s.fine_repeat)} повторно).</li>
            <li><b>Несплата членських внесків</b> — борг кожного члена за банківськими даними (вкладка «Члени та внески»); очікувані виходи й виключення = боржники 1 міс. × w₁ + 2 міс. × w₂ + 3 і більше міс. × w₃ (параметри — там само); ймовірність — за часткою серед членів профбюро; вплив — сума боргу + річні внески тих, хто ймовірно вийде.</li>
            <li><b>Дефіцит кадрів</b> — очікувані вакансії = вакантні посади + ймовірність виходу виконавців (6 курс — 100 %, 4 курс — за випуском, інші — за часткою виходів; резерв зменшує вдвічі); вплив — 5, якщо вакантна ключова посада, 4 — якщо вона під загрозою.</li>
          </ul>
          <p class="mb-0">Інші ризики (репутаційні, операційні, фінансові, правові поза календарем) вносить Головний бухгалтер у «Ризики → + Ризик».</p></div>`)}
      </div><div class="col-xl-5">
        ${card('Параметри (межі шкал)', `<table class="table table-sm small align-middle"><tbody>
          <tr><td>Частка виходів за квартал → ймовірність 1…5, %</td><td>${arr('p_rate')}</td></tr>
          <tr><td>Частка річних внесків під загрозою → вплив 1…5, %</td><td>${arr('impact_share')}</td></tr>
          <tr><td>Частка очікуваних вакансій → ймовірність 1…5, %</td><td>${arr('staff_share')}</td></tr>
          <tr><td>Частка порушень строків за рік → ймовірність 1…5, %</td><td>${arr('late_share')}</td></tr>
          <tr><td>Частка 4 курсу, що вступає до магістратури, %</td><td>${can ? `<input class="form-control form-control-sm" data-set="continue_to_master" data-pct="1" value="${+(s.continue_to_master * 100).toFixed(1)}">` : `${+(s.continue_to_master * 100).toFixed(1)} %`}</td></tr>
          <tr><td>Дата випуску (ММ-ДД)</td><td>${can ? `<input class="form-control form-control-sm" data-set="graduation_md" value="${esc(s.graduation_md)}">` : esc(s.graduation_md)}</td></tr>
          <tr><td>Штраф / повторний штраф, грн</td><td>${can ? `<div class="d-flex gap-1"><input class="form-control form-control-sm" data-set="fine_first" value="${s.fine_first}"><input class="form-control form-control-sm" data-set="fine_repeat" value="${s.fine_repeat}"></div>` : `${s.fine_first} / ${s.fine_repeat}`}</td></tr>
        </tbody></table>${can ? '<button class="btn btn-sm btn-success" id="set-save">Зберегти параметри</button>' : ''}
        <div class="small-note mt-2">Межі — через «;» у відсотках, наприклад: 1; 3; 6; 10 означає ≤1 % → 1, ≤3 % → 2, ≤6 % → 3, ≤10 % → 4, більше → 5.</div>`)}
        ${card('Шкали', `<table class="table table-sm small mb-0"><thead><tr><th>Бал</th><th>Ймовірність</th><th>Вплив</th></tr></thead><tbody>${[5, 4, 3, 2, 1].map((n) => `<tr><td>${n}</td><td>${P_LABELS[n]}</td><td>${I_LABELS[n]}</td></tr>`).join('')}</tbody></table>`)}
      </div></div>`;
      $('#set-save')?.addEventListener('click', (e) => act(e.currentTarget, () => {
        const body = {};
        $$('[data-set]', t).forEach((i) => {
          const k = i.dataset.set; const v = i.value.trim();
          if (Array.isArray(s[k])) body[k] = v.split(/[;\s]+/).filter(Boolean).map((x) => Number(x.replace(',', '.')) / 100);
          else if (i.dataset.pct) body[k] = Number(v.replace(',', '.')) / 100;
          else body[k] = v;
        });
        return api('risk/settings', { method: 'PUT', body });
      }, 'Параметри збережено, ризики перераховано').then(() => this.render()));
    },
  };

  // ------------------------------------------------------------------ сторінка: Матриця ризиків
  const Matrix = {
    mode: 'inherent', bureau: '', category: '', pick: null,
    async render() {
      root.innerHTML = '<div class="text-muted p-3"><span class="spinner-border spinner-border-sm"></span></div>';
      let d;
      try { d = await api('risk'); } catch (e) { root.innerHTML = `<div class="alert alert-danger">${esc(e.message)}</div>`; return; }
      this.d = d;
      root.innerHTML = `
        <div class="corp-toolbar">
          <div class="btn-group btn-group-sm" role="group"><button class="btn ${this.mode === 'inherent' ? 'btn-primary' : 'btn-outline-primary'}" data-mode="inherent">Поточний ризик</button><button class="btn ${this.mode === 'residual' ? 'btn-primary' : 'btn-outline-primary'}" data-mode="residual">Після заходів</button></div>
          ${sel('mb', [['', 'Усі носії'], ['ppos', 'ППОС ОНЕУ (загалом)'], ...d.bureaus.map((b) => [b.id, b.code ? `${b.code} — ${b.name}` : b.name])], this.bureau, 'style="width:auto;max-width:15rem"')}
          ${sel('mc', [['', 'Усі категорії'], ...Object.entries(d.categories)], this.category, 'style="width:auto;max-width:15rem"')}
          <span class="corp-spacer"></span><a class="btn btn-sm btn-outline-secondary" href="${CFG.base}/corp/risks"><i class="bi bi-list-ul"></i> Реєстр</a>
        </div>
        <div class="row"><div class="col-xl-8"><div class="card"><div class="card-body"><div id="mx"></div></div></div></div>
        <div class="col-xl-4"><div id="mside"></div></div></div>`;
      $$('[data-mode]').forEach((b) => b.addEventListener('click', () => { this.mode = b.dataset.mode; this.render(); }));
      $('#mb').addEventListener('change', (e) => { this.bureau = e.target.value; this.draw(); });
      $('#mc').addEventListener('change', (e) => { this.category = e.target.value; this.draw(); });
      this.draw();
    },
    items() {
      return this.d.risks.filter((r) => r.status !== 'closed'
        && (!this.category || r.category === this.category)
        && (!this.bureau || (this.bureau === 'ppos' ? !r.bureau_id : String(r.bureau_id) === this.bureau)));
    },
    draw() {
      const d = this.d; const res = this.mode === 'residual';
      const list = this.items();
      const pi = (r) => (res ? [r.residual_p, r.residual_i] : [r.probability, r.impact]);
      const placed = list.filter((r) => { const [p, i] = pi(r); return p && i; });
      const unplaced = list.filter((r) => { const [p, i] = pi(r); return !(p && i); });
      let html = '<div class="risk-matrix"><div class="rm-ylabel">Ймовірність</div><div class="rm-grid">';
      for (let p = 5; p >= 1; p--) {
        html += `<div class="rm-axis rm-y">${p}<span>${P_LABELS[p]}</span></div>`;
        for (let i = 1; i <= 5; i++) {
          const lv = lvlOf(p * i, d.levels); const here = placed.filter((r) => { const [rp, ri] = pi(r); return rp === p && ri === i; });
          html += `<div class="rm-cell lvl-bg-${lv.key}" title="${p} × ${i} = ${p * i} · ${esc(lv.label)}"><span class="rm-score">${p * i}</span>${here.map((r) => `<button class="rm-chip ${this.pick === r.id ? 'active' : ''}" data-pick="${r.id}" title="${esc(r.title)}">${esc(r.code)}</button>`).join('')}</div>`;
        }
      }
      html += '<div></div>' + [1, 2, 3, 4, 5].map((i) => `<div class="rm-axis rm-x">${i}<span>${I_LABELS[i]}</span></div>`).join('');
      html += '</div><div class="rm-xlabel">Вплив</div></div>';
      html += `<div class="d-flex gap-2 flex-wrap mt-2 small">${d.levels.map((l) => `<span class="badge lvl-${l.key}">${esc(l.label)}: ${placed.filter((r) => lvlOf(pi(r)[0] * pi(r)[1], d.levels).key === l.key).length}</span>`).join('')}${unplaced.length ? `<span class="muted">${res ? 'без оцінки після заходів' : 'без даних'}: ${unplaced.map((r) => esc(r.code)).join(', ')}</span>` : ''}</div>`;
      $('#mx').innerHTML = html;
      $$('[data-pick]').forEach((b) => b.addEventListener('click', () => { this.pick = +b.dataset.pick; this.draw(); }));
      const r = d.risks.find((x) => x.id === this.pick);
      const top = [...placed].sort((a, b) => pi(b)[0] * pi(b)[1] - pi(a)[0] * pi(a)[1]).slice(0, 6);
      $('#mside').innerHTML = (r ? card(`${esc(r.code)} · ${esc(r.category_label)}`, `<div class="fw-semibold mb-1">${esc(r.title)}</div><div class="small mb-2">${esc(r.description || '')}</div>
          <table class="table table-sm small mb-2"><tbody><tr><td class="muted">Носій ризику</td><td>${esc(r.bureau_name)}<div class="muted">${esc(r.owner || '')}</div></td></tr>
          <tr><td class="muted">Поточна оцінка</td><td>${r.probability ?? '—'} × ${r.impact ?? '—'} ${lvlBadge(r.level, r.score)}</td></tr>
          <tr><td class="muted">Після заходів</td><td>${r.residual_score ? `${r.residual_p} × ${r.residual_i} ${lvlBadge(r.residual_level, r.residual_score)}` : '—'}</td></tr>
          <tr><td class="muted">Фінансова оцінка</td><td>${r.financial ? uah(r.financial) : '—'}</td></tr>
          <tr><td class="muted">Заходи</td><td>${esc(r.measures || '—')}${r.due ? `<div class="muted">до ${fmtD(r.due)}</div>` : ''}</td></tr></tbody></table>`) : '')
        + card('Найвищі ризики', `<ol class="small ps-3 mb-0">${top.map((x) => `<li class="mb-1"><a href="#" data-pick2="${x.id}">${esc(x.code)}</a> ${esc(x.title)} ${lvlBadge(lvlOf(pi(x)[0] * pi(x)[1], d.levels), pi(x)[0] * pi(x)[1])}</li>`).join('') || '<li class="muted">—</li>'}</ol>`)
        + card('Носії ризику', `<table class="table table-sm corp-table small mb-0"><thead><tr><th>Профбюро</th><th class="text-center">Ризиків</th><th class="text-center" title="Поточна оцінка (до заходів)">Макс. бал</th><th class="text-end">Оцінка, грн</th></tr></thead><tbody>${d.per_bureau.map((b) => `<tr><td>${esc(b.code || b.name)}</td><td class="text-center">${b.count}</td><td class="text-center">${b.max_score ? lvlBadge(lvlOf(b.max_score, d.levels), b.max_score) : '—'}</td><td class="money">${b.financial ? uah(b.financial) : '—'}</td></tr>`).join('')}</tbody></table>`);
      $$('[data-pick2]').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); this.pick = +a.dataset.pick2; this.draw(); }));
    },
  };

  const PAGES = { dashboards: Dash, analytics: Analytics, inventory: Inventory, reporting: Reports, settings: Settings, risks: Risks, matrix: Matrix };
  const page = PAGES[CFG.page];
  // шрифти ППОС (Cuprum) мають бути завантажені до першого малювання графіків на canvas — чекаємо не довше 1,5 с
  const fontsReady = document.fonts && document.fonts.load
    ? Promise.race([Promise.all(['400 1em Cuprum', '600 1em Cuprum'].map((f) => document.fonts.load(f))), new Promise((r) => { setTimeout(r, 1500); })]).catch(() => null)
    : Promise.resolve();
  if (page) fontsReady.then(() => page.render()).catch((e) => { root.innerHTML = `<div class="alert alert-danger"><b>Помилка:</b> ${esc(e.message)}</div>`; });
})();
