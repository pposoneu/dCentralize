(function(){
'use strict';
const W = window.W, ATT = window.ATT || {};
const L = W.live || {};
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => Array.from(r.querySelectorAll(s));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const byId = {}; W.notes.forEach(n => byId[n.id] = n);
const TYPE_LABEL = {'огляд':'Огляд','орган':'Орган','комісія':'Комісія','документ':'Документ','склад':'Склад','фінанси':'Фінанси'};
const store = {
  get(k){ try { return localStorage.getItem(k); } catch(e){ return null; } },
  set(k,v){ try { localStorage.setItem(k,v); } catch(e){} }
};
const isDoc = n => n.type === 'документ';
// емблема з варіантом для темної теми: _sd / _md (колір, контрастний до темного тла); решта – як є
const themed = (k, s) => ((k || '').startsWith('ico_') && currentTheme() === 'dark' && W.img[k + s + 'd']) || W.img[k + s];
const imgS = n => themed(n.img, '_s');
const imgM = n => themed(n.img, '_m');
const isIco = k => /^ico_/.test(k || '');   // іконка сторінки (Матеріали/Іконки), а не логотип
const ICO_INV = new Set(W.ico_inv || []);       // темні іконки: у темній темі світлішають
const ICO_EMB = new Set(W.ico_emb || []);       // емблеми зі своїм колом (профбюро): без підкладки й ободка
const ICO_FIT = W.ico_fit || {};                // кольорові іконки, що кутами сягають ободка вузла графа – менше
const icoCls = k => 'ico' + (ICO_INV.has(k) ? ' inv' : '') + (ICO_EMB.has(k) ? ' emb' : '');
const EMB_TO_DARK = {}, EMB_TO_LIGHT = {};   // світлий ↔ темний варіант емблеми (data:-адреси)
ICO_EMB.forEach(k => ['_s', '_m'].forEach(s => { const l = W.img[k + s], d = W.img[k + s + 'd']; if (l && d) { EMB_TO_DARK[l] = d; EMB_TO_LIGHT[d] = l; } }));
// після зміни теми й після кожного малювання сторінки – емблеми у варіанті поточної теми
function syncEmblems(){
  const map = currentTheme() === 'dark' ? EMB_TO_DARK : EMB_TO_LIGHT;
  document.querySelectorAll('img.emb').forEach(im => { const t = map[im.getAttribute('src')]; if (t) im.setAttribute('src', t); });
}
const nf = new Intl.NumberFormat('uk-UA', {maximumFractionDigits: 0});
const uah = v => (v === null || v === undefined) ? '—' : nf.format(Math.round(v)) + ' ₴';
const pct = v => (v === null || v === undefined || !isFinite(v)) ? '—' : Math.round(v) + ' %';
const dmy = s => { if (!s) return ''; const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})/); return m ? `${m[3]}.${m[2]}.${m[1]}` : String(s); };
const MONTHS = ['січ','лют','бер','кві','тра','чер','лип','сер','вер','жов','лис','гру'];
const ICON = {
  people: '<svg viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9" r="2.4"/><path d="M15.6 13.4c2.3-.3 4.3 1.2 4.9 4.1"/></svg>',
  chev: '<svg viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg>',
  tg: '<svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="15" fill="currentColor"/><path d="M7.9 15.5 21.7 10c.7-.3 1.3.2 1.1 1.2l-2.3 11c-.2.8-.7 1-1.3.6l-3.6-2.7-1.7 1.7c-.2.2-.4.3-.8.3l.3-3.7 6.7-6.1c.3-.3-.1-.4-.4-.2l-8.3 5.2-3.6-1.1c-.8-.2-.8-.8.1-1.1Z" fill="var(--foot-bg)"/></svg>',
  ig: '<svg viewBox="0 0 32 32" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4"><rect x="4.2" y="4.2" width="23.6" height="23.6" rx="7"/><circle cx="16" cy="16" r="5.6"/><circle cx="22.9" cy="9.1" r="1.4" fill="currentColor" stroke="none"/></svg>',
};

/* ---------- backlinks ---------- */
const back = {}; W.notes.forEach(n => back[n.id] = {});
W.notes.forEach(n => n.links.forEach(([t, c]) => { if (t !== n.id && back[t]) back[t][n.id] = (back[t][n.id] || 0) + c; }));

/* ---------- theme ---------- */
const root = document.documentElement;
function currentTheme(){
  const t = root.getAttribute('data-theme');
  if (t) return t;
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
(function initTheme(){ const t = store.get('ppos-theme'); if (t === 'light' || t === 'dark') root.setAttribute('data-theme', t); })();
function toggleTheme(){
  const t = currentTheme() === 'dark' ? 'light' : 'dark';
  root.setAttribute('data-theme', t); store.set('ppos-theme', t);
  const m = $('meta[name=theme-color]'); if (m) m.content = '#AD78E0';
  syncEmblems();
  Graphs.forEach(g => g.draw());
}

/* ---------- toast ---------- */
let toastT;
function toast(msg){ const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('show'), 2400); }

/* ---------- tree ---------- */
function miniImg(n){ return isIco(n.img) ? `<img class="mini ${icoCls(n.img)}" src="${imgS(n)}" alt="">` : `<img class="mini${isDoc(n)?' doc':''}" style="--ring:${n.color}" src="${imgS(n)}" alt="">`; }
function buildTree(){
  const closed = JSON.parse(store.get('ppos-closed2') || '[]');
  $('#tree').innerHTML = W.folders.map(([name, ids]) => `
    <div class="folder${closed.includes(name)?' closed':''}" data-f="${esc(name)}">
      <div class="fh" role="button" tabindex="0"><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>${esc(name)}</div>
      <div class="items">${ids.map(id => { const n = byId[id]; return `
        <a class="item" href="#/${encodeURIComponent(id)}" data-id="${esc(id)}">${miniImg(n)}<span class="nm">${esc(n.title)}</span>${n.short?`<span class="ab">${esc(n.short)}</span>`:''}</a>`; }).join('')}
      </div>
    </div>`).join('');
  $$('#tree .fh').forEach(h => {
    const tog = () => {
      const f = h.parentElement; f.classList.toggle('closed');
      store.set('ppos-closed2', JSON.stringify($$('#tree .folder.closed').map(x => x.dataset.f)));
    };
    h.addEventListener('click', tog);
    h.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); tog(); } });
  });
  $$('#tree .item').forEach(a => a.addEventListener('click', () => closeDrawers()));
}

/* ---------- routing ---------- */
const folderNames = W.folders.map(f => f[0]);
function parseHash(){
  const h = location.hash.replace(/^#\/?/, '');
  if (!h) return {id: W.home, anchor: ''};
  const i = h.indexOf('/');
  const id = decodeURIComponent(i < 0 ? h : h.slice(0, i));
  const anchor = i < 0 ? '' : decodeURIComponent(h.slice(i + 1));
  if (id[0] === '@' && folderNames.includes(id.slice(1))) return {id, anchor: ''};
  return {id: byId[id] ? id : W.home, anchor};
}
let current = null, currentAnchor = '';
function route(){
  const {id, anchor} = parseHash();
  hidePop(true);
  if (current !== id) { if (id[0] === '@') renderFolder(id.slice(1)); else renderNote(id, anchor); current = id; currentAnchor = anchor; $('#view').scrollTop = 0; }
  else if (anchor !== currentAnchor) { currentAnchor = anchor; if (anchor.startsWith('p=') || currentAnchor.startsWith('p=')) $$('.fin[data-live]').forEach(f => Finance.render(f, anchor.startsWith('p=') ? anchor.slice(2) : null)); }
  if (anchor && !anchor.startsWith('p=')) scrollToAnchor(anchor);
}

/* ---------- note rendering ---------- */
const DECO = `<svg class="deco" viewBox="0 0 200 200" aria-hidden="true"><defs><pattern id="stripes" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate(-45)"><rect width="3.2" height="9" fill="#AD78E0"/></pattern></defs><circle cx="128" cy="70" r="62" fill="url(#stripes)"/><circle cx="150" cy="150" r="46" fill="#EE8207" opacity=".85"/><path d="M20 160 C60 120 70 190 110 150 S150 90 190 120" fill="none" stroke="#AD78E0" stroke-width="2"/></svg>`;
const KICKER = folder => `<div class="kicker"><span>Профспілка студентів ОНЕУ</span><span class="k2">${esc(folder)}</span></div>`;

function nextTiles(activeFolder){
  return `<section class="next"><h2>Куди далі</h2><nav class="tiles">${W.sections.map(([label, folder]) =>
    `<a href="#/@${encodeURIComponent(folder)}" class="${folder === activeFolder ? 'cur' : ''}" title="${esc(W.section_info[folder] || '')}">${esc(label)}</a>`).join('')}</nav></section>`;
}

function renderNote(id, anchor){
  const n = byId[id];
  const home = n.id === W.home;
  document.title = (home ? 'Профспілка студентів ОНЕУ' : n.title) + ' · Вікі ППОС ОНЕУ';
  const wide = innerWidth > 820;
  const props = n.props.length ? `<details class="props-wrap"${wide ? ' open' : ''}><summary>Властивості сторінки</summary><div class="props">${n.props.map(([k, v]) => `<div class="row"><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`).join('')}</div></details>` : '';
  const overview = n.type === 'огляд';
  const head = home ? '' : `
    <div class="page-head${overview ? ' center' : ''}" style="--ring:${n.color}">
      ${overview ? '' : `<img class="logo${isIco(n.img) ? ' ' + icoCls(n.img) : isDoc(n) ? ' doc' : ''}" src="${imgM(n)}" alt="${isIco(n.img) ? 'Іконка' : 'Логотип'}: ${esc(n.title)}">`}
      <div><h1>${esc(n.title)}${n.id === 'Що таке профспілка' ? '?' : ''}</h1>${n.short?`<div class="ab">${esc(n.short)}</div>`:''}</div>
    </div>`;
  $('#article').innerHTML = `
    ${KICKER(home ? 'ППОС ОНЕУ' : n.folder)}
    ${home || overview ? '' : DECO}
    ${head}
    ${home ? heroHTML() : ''}
    ${home || overview ? '' : props}
    <div class="note${isDoc(n) && n.html.includes('class="bid"') ? ' doc' : ''}${home?' home':''}" style="--ring:${n.color}">${n.html}</div>
    ${nextTiles(home ? '' : n.folder)}
    <div class="inline-back"><div class="panel-h" style="padding-left:0">Зворотні посилання</div><div class="backs" style="padding:0">${backsHTML(n)}</div></div>`;
  enhance($('#article .note'), n, anchor);
  const chain = []; let p = n.parent; while (p && byId[p] && chain.length < 8) { chain.unshift(byId[p]); p = byId[p].parent; }
  $('#crumb').innerHTML = chain.map(c => `<a href="#/${encodeURIComponent(c.id)}" style="color:inherit;opacity:.75">${esc(c.short || c.title)}</a><span>›</span>`).join('') + `<b>${esc(home ? 'Головна' : n.title + (n.id === 'Що таке профспілка' ? '?' : ''))}</b>`;
  $$('#tree .item').forEach(a => a.classList.toggle('active', a.dataset.id === id));
  const act = $(`#tree .item[data-id="${CSS.escape(id)}"]`);
  if (act) { act.closest('.folder').classList.remove('closed'); act.scrollIntoView({block:'nearest'}); }
  $('#outline').innerHTML = n.outline.length ? n.outline.map(([l, hid, t]) => `<a class="l${l}" href="#/${encodeURIComponent(n.id)}/${encodeURIComponent(hid)}">${esc(t)}</a>`).join('') : '<div class="muted-s">Немає заголовків</div>';
  $('#backs').innerHTML = backsHTML(n);
  localGraph.focus(id);
  if (globalGraph.isOpen) globalGraph.setFocus(id);
}

function heroHTML(){
  return `<div class="home-hero">
    <img class="t-light brand-logo" src="${W.img.ns_dark}" alt="Логотип ППОС ОНЕУ"><img class="t-dark brand-logo" src="${W.img.ns_light}" alt="Логотип ППОС ОНЕУ">
    <p class="hero-title">Профспілка студентів ОНЕУ</p>
    <p class="hero-slogan">Самоврядна. Добровільна. Незалежна</p>
  </div>`;
}

function renderFolder(folder){
  const f = W.folders.find(x => x[0] === folder); if (!f) return;
  document.title = folder + ' · Вікі ППОС ОНЕУ';
  const first = t => { const s = (t || '').split(/(?<=[.!?])\s/)[0]; return s.length > 170 ? s.slice(0, 167) + '…' : s; };
  $('#article').innerHTML = `${KICKER(folder)}
    <div class="page-head center"><div><h1>${esc(folder)}</h1></div></div>
    <p style="text-align:center;color:var(--muted);margin:-4px 0 18px">${esc(W.section_info[folder] || '')}</p>
    <div class="folder-cards">${f[1].map(id => { const n = byId[id]; return `<a href="#/${encodeURIComponent(id)}">${isIco(n.img) ? `<img class="${icoCls(n.img)}" src="${imgS(n)}" alt="">` : `<img class="${isDoc(n) ? 'doc' : ''}" src="${imgS(n)}" alt="" style="box-shadow:0 0 0 2px ${n.color}">`}<span><b>${esc(n.title)}</b><small>${esc(first(n.text))}</small></span></a>`; }).join('')}</div>
    ${nextTiles(folder)}`;
  $('#crumb').innerHTML = `<span style="opacity:.75">Розділ</span><span>›</span><b>${esc(folder)}</b>`;
  $$('#tree .item').forEach(a => a.classList.remove('active'));
  $('#outline').innerHTML = '<div class="muted-s">Сторінка розділу</div>'; $('#backs').innerHTML = '';
}

function backsHTML(n){
  const b = Object.entries(back[n.id]).sort((a, b) => b[1] - a[1]);
  if (!b.length) return '<div class="muted-s">Згадок немає</div>';
  return b.map(([sid, c]) => { const s = byId[sid]; return `<a href="#/${encodeURIComponent(sid)}">${miniImg(s)}<span>${esc(s.title)}</span><span class="n">${c}</span></a>`; }).join('');
}

function enhance(root, n, anchor){
  // «Куди далі» з нотаток прибираємо — під кожною сторінкою є плитки розділів
  $$('h2', root).forEach(h => { if (/^Куди далі/.test(h.textContent.trim())) { let el = h.nextElementSibling; while (el && !/^H[12]$/.test(el.tagName)) { const nx = el.nextElementSibling; el.remove(); el = nx; } h.remove(); } });
  $$('.slot[data-slot=nav]', root).forEach(s => s.remove());
  $$('.hero', root).forEach(s => s.remove());
  // tables scroll wrapper
  $$('table', root).forEach(t => { if (!t.parentElement.classList.contains('table-wrap')) { const w = document.createElement('div'); w.className = 'table-wrap'; t.replaceWith(w); w.appendChild(t); } });
  // group role cards
  let group = null;
  Array.from(root.children).forEach(el => {
    if (el.matches('.callout[data-callout=role]')) {
      if (!group) { group = document.createElement('div'); group.className = 'roles'; el.before(group); }
      group.appendChild(el);
    } else group = null;
  });
  // Новини: «Важливе» — бузкові кнопки, підзаголовки між лініями (макет)
  if (n.id === 'Новини') $$('h2', root).forEach(h => {
    h.className = 'sub-h';
    const ul = h.nextElementSibling;
    if (/Важливе/.test(h.textContent) && ul && ul.tagName === 'UL') {
      const box = document.createElement('div'); box.className = 'important';
      box.innerHTML = $$('li', ul).map(li => { const a = $('a', li); return a ? `<a class="news-bar" href="${esc(a.getAttribute('href'))}"><span>${esc(a.textContent)}</span>${ICON.chev}</a>` : ''; }).join('');
      ul.replaceWith(box);
    }
  });
  // вступ оглядових сторінок — більшим шрифтом (макет «Що таке профспілка»)
  if (n.type === 'огляд' && n.id !== W.home) { for (const el of Array.from(root.children)) { if (el.tagName !== 'P') break; el.classList.add('lead'); } }
  // живі блоки
  $$('.slot', root).forEach(s => {
    let args = {}; try { args = JSON.parse(s.dataset.args || '{}'); } catch(e){}
    const fn = SLOTS[s.dataset.slot];
    if (fn) { const out = fn(args, s, anchor); if (typeof out === 'string') s.outerHTML = out; } else s.remove();
  });
  // org chart / calculator slots
  const oc = $('.orgchart-slot', root); if (oc) buildOrg(oc);
  const cs = $('.calc-slot', root); if (cs) buildCalc(cs);
  $$('a.attachment', root).forEach(a => a.addEventListener('click', e => { e.preventDefault(); download(a.dataset.att, a.dataset.path); }));
  $$('.fin[data-live]', root).forEach(f => Finance.render(f, anchor && anchor.startsWith('p=') ? anchor.slice(2) : null));
  $$('[data-count]', root).forEach(countUp);
}

function scrollToAnchor(anchor){
  if (!anchor) return;
  let el = null;
  if (anchor[0] === '^') {
    const b = document.getElementById('b-' + anchor.slice(1));
    if (b) el = b.closest('p,li,tr,blockquote,.callout') || b;
  } else el = document.getElementById(anchor);
  if (!el) return;
  requestAnimationFrame(() => {
    el.scrollIntoView({block: anchor[0] === '^' ? 'center' : 'start', behavior: 'smooth'});
    el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
  });
}

/* ---------- живі дані (live.json, оновлює wiki-sync) ---------- */
function countUp(el){
  const to = +el.dataset.count; if (!to || matchMedia('(prefers-reduced-motion: reduce)').matches) { el.textContent = nf.format(to); return; }
  const t0 = performance.now(), dur = 900;
  const step = t => { const k = Math.min(1, (t - t0) / dur); el.textContent = nf.format(Math.round(to * (1 - Math.pow(1 - k, 3)))); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
function membersBadge(small){
  const m = L.members || {};
  if (m.count) {
    return `<span class="members-badge live" title="станом на ${esc(dmy(m.as_of))}"><span class="ic">${ICON.people}</span><span><b data-count="${m.count}">${nf.format(m.count)}</b> членів Профспілки${small ? '' : `<small>станом на ${esc(dmy(m.as_of))}</small>`}</span></span>`;
  }
  return `<span class="members-badge empty"><span class="ic">${ICON.people}</span><span><b>—</b> членів Профспілки</span></span>`;
}
function newsCard(nw, big){
  if (!nw) return '';
  const date = dmy((nw.date || '').slice(0, 10));
  const ph = nw.img ? `<div class="ph" style="background-image:url('${esc(nw.img)}')"><span class="date">${esc(date)}</span></div>`
                    : (big ? `<div class="ph empty"><span class="date">${esc(date)}</span></div>` : '');
  if (!ph) return `<a class="news-bar" href="${esc(nw.link)}" target="_blank" rel="noopener" title="${esc(date)}"><span>${esc(nw.title)}</span>${ICON.chev}</a>`;
  return `<a class="news-card" href="${esc(nw.link)}" target="_blank" rel="noopener">${ph}<div class="news-bar"><span>${esc(nw.title)}</span>${ICON.chev}</div></a>`;
}
function initials(p){ return (p.display || p.name || '?').split(' ').map(x => x[0]).slice(0, 2).join(''); }
function termHTML(p){
  const t = p.term || {};
  if (t.from || t.to) return `<b>${t.from ? 'з ' + esc(dmy(t.from)) : ''}${t.to ? ' до ' + esc(dmy(t.to)) : ''}</b>${t.source ? `<br>${esc(t.source)}` : ''}`;
  return 'строк повноважень – уточнюється за протоколом';
}
function personCard(p, lead){
  const fac = [p.faculty, p.group].filter(Boolean).join(', ');
  return `<div class="person${lead ? ' lead' : ''}">
    <div class="ph${p.img ? '' : ' none'}">${p.img ? `<img src="${esc(p.img)}" alt="${esc(p.display)}" loading="lazy" referrerpolicy="no-referrer">` : esc(initials(p))}</div>
    <div class="bd"><div class="nm">${esc(p.display)}</div><div class="pos">${esc(p.position)}</div>
      <div class="meta">${fac ? esc(fac) : 'факультет і група – з Реєстру членів'}</div>
      <div class="term">${termHTML(p)}</div></div></div>`;
}
const FAC = {feup: 'ФЕУП', fme: 'ФМЕ', fmoit: 'ФМОІТ', ffbs: 'ФФБС'};
const docsByKey = () => { const o = {}; (L.documents || []).forEach(d => o[d.key] = d); return o; };

const SLOTS = {
  members: () => `<div class="badge-wrap">${membersBadge(false)}</div>`,
  'news-latest': () => {
    const n0 = (L.news || [])[0];
    if (!n0) return `<a class="news-card" href="${esc(W.site.telegram)}" target="_blank" rel="noopener"><div class="ph empty"></div><div class="news-bar"><span>Новини – у Telegram-каналі ППОС ОНЕУ</span>${ICON.chev}</div></a>`;
    return newsCard(n0, true);
  },
  'news-feed': (a) => {
    const list = (L.news || []).slice(0, +(a.limit || 12));
    if (!list.length) return `<p>Дописів поки немає – дивіться <a class="external" href="${esc(W.site.telegram)}" target="_blank" rel="noopener">t.me/pposoneu</a>.</p>`;
    return `<div class="news-list">${list.map((x, i) => newsCard(x, i === 0)).join('')}</div>
      <p style="text-align:center"><a class="external" href="${esc(W.site.telegram)}" target="_blank" rel="noopener">Усі дописи в Telegram</a> · <a class="external" href="${esc(W.site.instagram)}" target="_blank" rel="noopener">Instagram</a></p>`;
  },
  director: () => {
    const o = L.org || {}; const d = (L.people || []).find(p => (p.units || []).includes('director')) || {};
    const raw = o.director || d.display || '';
    const name = raw ? raw.split(' ').map(w => w[0] + w.slice(1).toLowerCase()).join(' ') : '—';
    return `<div class="director">${d.img ? `<img src="${esc(d.img)}" alt="${esc(name)}" referrerpolicy="no-referrer">` : ''}<div>
      <div class="nm">${esc(name)}</div><div class="rl">Голова ППОС ОНЕУ${o.director_since ? ' з ' + esc(o.director_since) : ''}</div>
      <div class="src">За даними Єдиного державного реєстру (код ${esc(o.edrpou || '35991611')})${o.director_raw ? `: ${esc(o.director_raw)}, ${esc((o.director_role || 'керівник').toLowerCase())}` : ''}.<br>${esc(o.source || '')}${o.checked_at ? ' · перевірено ' + esc(dmy(o.checked_at)) : ''}</div></div></div>`;
  },
  people: (a) => {
    const unit = a.unit || 'pk';
    let ppl = (L.people || []).filter(p => (p.units || []).includes(unit));
    const staff = (L.staff || []).filter(s => FAC[unit] && ((s.code || '') + (s.bureau || '')).includes(FAC[unit]));
    if (!ppl.length && !staff.length) return `<div class="fin-empty">Посаду не заповнено.</div>`;
    const lead = unit === 'pk' ? ppl.findIndex(p => (p.units || []).includes('director')) : -1;
    if (lead > 0) ppl = [ppl[lead], ...ppl.filter((_, i) => i !== lead)];
    const anyFac = ppl.some(p => p.faculty || p.group), anyTerm = ppl.some(p => p.term && (p.term.from || p.term.to));
    return `<div class="people${anyFac ? '' : ' nofac'}${anyTerm ? '' : ' noterm'}">${ppl.map((p, i) => personCard(p, unit === 'pk' && i === 0 && lead >= 0)).join('')}</div>
      ${staff.length ? `<div class="staff-list">${staff.map(s => `<div><small>${esc(s.position)}</small>${esc(s.holder || 'вакансія')}</div>`).join('')}</div>` : ''}`;
  },
  maindocs: () => {
    const docs = L.documents;
    if (!docs) {
      const ids = (W.folders.find(f => f[0] === 'Документи') || [0, []])[1].filter(id => !['Основні документи', 'Бланки ППОС ОНЕУ'].includes(id));
      return `<div class="mdocs">${ids.map(id => { const n = byId[id]; const ap = (n.props.find(p => p[0] === 'Затверджено') || [])[1] || ''; const pr = (n.props.find(p => p[0] === 'Протокол') || [])[1] || '';
        const ok = ap && !/empty/.test(ap);
        return `<a class="mdoc" href="#/${encodeURIComponent(id)}"><img${isIco(n.img) ? ` class="${icoCls(n.img)}"` : ''} src="${imgS(n)}" alt=""><span class="t">${esc(n.title)}</span><span class="st ${ok ? 'ok' : 'none'}">${ok ? 'затверджено' : 'реквізити не заповнено'}</span><span class="d">${ok ? `від ${ap.replace(/<[^>]+>/g, '')} ${pr.replace(/<[^>]+>/g, '')}` : ''}</span></a>`; }).join('')}</div>`;
    }
    return `<div class="mdocs">${docs.map(d => { const n = d.note && byId[d.note]; const c = d.current; const h = d.history || [];
      const st = c ? '<span class="st ok">✓ чинна</span>' : (h.length ? '<span class="st warn">втратила чинність</span>' : '<span class="st none">не затверджено</span>');
      const desc = c ? `${esc(c.approved_by || '')}${c.effective_from || c.approved_on ? ' · діє з ' + esc(dmy(c.effective_from || c.approved_on)) : ''}${h.length ? ` · попередніх редакцій: ${h.length}` : ''}` : (h.length ? `з ${esc(dmy(h[0].obsolete_on))}: ${esc(h[0].obsolete_reason || '')}` : 'чинної редакції немає');
      const ik = n ? n.img : d.ico, img = ik ? themed(ik, '_s') : W.img.ppos_s;
      return `<${n ? `a href="#/${encodeURIComponent(n.id)}"` : 'div'} class="mdoc"><img${isIco(ik) ? ` class="${icoCls(ik)}"` : ''} src="${img}" alt=""><span class="t">${esc(d.short)}</span>${st}<span class="d">${desc}</span></${n ? 'a' : 'div'}>`; }).join('')}</div>
      `;
  },
  'doc-status': (a) => {
    if (!L.documents) return '';
    const d = docsByKey()[a.key];
    const c = d && d.current, h = (d && d.history) || [];
    if (!d || (!c && !h.length)) return `<div class="callout none" data-callout="docstatus"><div class="ct"><span>Чинної редакції немає</span></div><div class="cc"><p>Нижче – текст проєкту.</p></div></div>`;
    if (!c) return `<div class="callout obsolete" data-callout="docstatus"><div class="ct"><span>Втратив чинність</span></div><div class="cc"><p>З ${esc(dmy(h[0].obsolete_on))}: ${esc(h[0].obsolete_reason || '')}.</p></div></div>`;
    const file = c.att ? ` · <a class="attachment" href="#" data-att="${esc(c.att)}">файл чинної редакції</a>` : '';
    return `<div class="callout" data-callout="docstatus"><div class="ct"><span>✓ Чинна редакція</span></div><div class="cc"><p>Затверджено: <b>${esc(c.approved_by || '')}</b>${c.effective_from || c.approved_on ? `, діє з ${esc(dmy(c.effective_from || c.approved_on))}` : ''}${file}.</p>${d.text_outdated ? '<p>⚠ Текст нижче – за попередньою редакцією; чинний текст – у файлі.</p>' : ''}${h.length ? `<p style="font-size:14px;color:var(--muted)">Попередні редакції: ${h.slice(0, 4).map(x => `${esc(x.approved_by || x.title || '')} – втратила чинність ${esc(dmy(x.obsolete_on))}`).join('; ')}.</p>` : ''}</div></div>`;
  },
  finance: () => '<div class="fin" data-live="1"></div>',
  'finance-monthly': () => {
    const M = L.finance_monthly || [];
    if (!M.length) return `<div class="fin-empty">Даних поки немає.</div>`;
    return `<div class="fin-months">${M.map(m => `<section class="fm"><h3>${esc(cap(m.label || m.month))} <span class="fm-t">${uah(m.total)}</span></h3>
      ${m.text ? `<div class="fm-x">${String(m.text).split(/\n+/).filter(Boolean).map(l => `<p>${esc(l)}</p>`).join('')}</div>`
        : (m.categories || []).length ? `<ul class="fm-c">${m.categories.map(c => `<li><span>${esc(c.name)}</span><b>${uah(c.amount)}</b></li>`).join('')}</ul>`
        : '<div class="muted-s">Витрат за статтями не було.</div>'}</section>`).join('')}</div>`;
  },
  'finance-archive': () => {
    const F = L.finance;
    if (!F || !F.periods || !F.periods.length) return `<div class="fin-empty">Даних поки немає.</div>`;
    const past = F.periods.filter(p => p.period !== F.current);
    if (!past.length) return `<div class="fin-empty">Завершених звітних періодів ще немає.</div>`;
    return `<div class="arch">${past.map(p => { const e = p.expense || {}; const r = e.plan ? e.fact / e.plan * 100 : null;
      return `<a href="#/${encodeURIComponent('Фінанси Профспілки')}/p=${encodeURIComponent(p.period)}"><span class="t">${esc(cap(p.semester))} ${esc(p.period.slice(-4))}<small>${esc(p.label)}</small></span>
        <span class="n">${kostStatus(p, true)}</span>
        <span class="n" style="text-align:left;grid-column:1/-1">Витрати <b>${uah(e.fact)}</b> з ${uah(e.plan)} за кошторисом${r !== null ? ` · <b>${pct(r)}</b>` : ''} · надходження ${uah((p.income || {}).fact)}</span>
        ${e.plan ? `<span class="meter"><i class="${r > 100 ? 'over' : ''}" style="width:${Math.min(100, r)}%"></i></span>` : ''}</a>`; }).join('')}</div>`;
  },
};
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : '';
function kostStatus(p, short){
  const k = p.kosht;
  if (!k) return `<span class="st none">${short ? 'без кошторису' : 'Кошторису на цей період немає'}</span>`;
  return k.approved ? `<span class="st ok">✓ ${short ? 'кошторис затверджено' : 'Кошторис затверджено'}</span>` : `<span class="st warn">${short ? 'кошторис-проєкт' : 'Кошторис – проєкт, не затверджено'}</span>`;
}

/* ---------- фінанси: факт за статтями проти кошторису ---------- */
const Finance = {
  render(el, key){
    const F = L.finance;
    if (!F || !F.periods || !F.periods.length) {
      el.innerHTML = `<div class="fin-empty">Даних поки немає.</div>`;
      return;
    }
    const p = F.periods.find(x => x.period === key) || F.periods.find(x => x.period === F.current) || F.periods[0];
    const exp = p.expense || {}, inc = p.income || {};
    const rate = exp.plan ? exp.fact / exp.plan * 100 : null;
    const rows = (p.rows || []).filter(r => r.side === 'expense').sort((a, b) => (b.fact || 0) - (a.fact || 0) || (b.plan || 0) - (a.plan || 0));
    const scale = Math.max(1, ...rows.map(r => Math.max(r.fact || 0, r.plan || 0)));
    const incRows = (p.rows || []).filter(r => r.side === 'income');
    const months = monthsOf(p);
    const mmax = Math.max(1, ...months.map(m => (p.monthly_expense || {})[m] || 0));
    el.innerHTML = `
      <div class="fin-periods">${F.periods.map(x => `<button data-p="${esc(x.period)}" class="${x.period === p.period ? 'on' : ''}">${esc(cap(x.semester))} ${esc(x.period.slice(-4))}${x.period === F.current ? '<small>поточний</small>' : ''}</button>`).join('')}</div>
      <div class="fin-head"><b style="color:var(--text)">${esc(p.label)}</b><span>${esc(dmy(p.start))} – ${esc(dmy(p.end))}</span>${kostStatus(p)}${p.status === 'current' ? `<span>дані на ${esc(dmy(p.as_of))}</span>` : ''}</div>
      <div class="kpis">
        <div class="kpi big"><div class="l">Витрати: факт / кошторис</div><div class="v">${uah(exp.fact)}</div>
          <div class="s">з <b>${uah(exp.plan)}</b> за кошторисом${rate !== null ? ` · виконання <b>${pct(rate)}</b>` : ''}</div>
          ${exp.plan ? `<div class="meter"><i class="${rate > 100 ? 'over' : ''}" style="width:${Math.min(100, rate)}%"></i></div>` : ''}</div>
        <div class="kpi"><div class="l">Надходження</div><div class="v">${uah(inc.fact)}</div><div class="s">${inc.plan ? `план ${uah(inc.plan)}` : 'внески та інше'}</div></div>
        <div class="kpi"><div class="l">На членів</div><div class="v">${p.program_share !== null && p.program_share !== undefined ? pct(p.program_share) : '—'}</div><div class="s">статутна діяльність у витратах</div></div>
      </div>
      <h3>Витрати за статтями</h3>
      <div class="cats">${rows.length ? rows.map(r => {
        const w = (r.fact || 0) / scale * 100, pl = r.plan ? r.plan / scale * 100 : null;
        return `<div class="cat${r.over ? ' over' : ''}"><div class="t">${r.code ? `<small>${esc(r.code)}</small>` : ''}${esc(r.title)}${r.program ? '<span class="pr">для членів</span>' : ''}</div>
          <div class="n"><b>${uah(r.fact)}</b><small>${r.plan !== null && r.plan !== undefined ? `кошторис ${uah(r.plan)} · ${pct(r.pct)}` : 'поза кошторисом'}</small></div>
          <div class="bar"><i class="${r.over ? 'over' : ''}" style="width:${w}%"></i>${pl !== null ? `<span class="plan" style="left:calc(${pl}% - 1px)" title="кошторис"></span>` : ''}</div></div>`; }).join('') : '<p class="fin-src">Витрат за статтями немає.</p>'}</div>
      ${months.length ? `<h3>Витрати за місяцями</h3><div class="months">${months.map(m => { const v = (p.monthly_expense || {})[m] || 0; return `<div class="m" title="${esc(MONTHS[+m.slice(5) - 1])} ${m.slice(0, 4)}: ${uah(v)}"><span>${v ? nf.format(Math.round(v / 1000)) + 'к' : ''}</span><i style="height:${v / mmax * 100}%"></i></div>`; }).join('')}</div>
        <div class="months-l">${months.map(m => `<span>${MONTHS[+m.slice(5) - 1]}</span>`).join('')}</div>` : ''}
      ${incRows.length ? `<details><summary style="cursor:pointer;color:var(--muted)">Надходження за статтями</summary><div class="cats" style="margin-top:6px">${incRows.map(r => `<div class="cat"><div class="t">${r.code ? `<small>${esc(r.code)}</small>` : ''}${esc(r.title)}</div><div class="n"><b>${uah(r.fact)}</b>${r.plan ? `<small>план ${uah(r.plan)}</small>` : ''}</div></div>`).join('')}</div></details>` : ''}
      <p class="fin-src">Залишок коштів: ${uah(p.opening)} на ${esc(dmy(p.start))} → ${uah(p.closing)}${p.status === 'current' ? ' зараз' : ' на кінець періоду'}.</p>`;
    $$('.fin-periods button', el).forEach(b => b.addEventListener('click', () => {
      const k = b.dataset.p; const n = byId['Фінанси Профспілки'];
      if (current === 'Фінанси Профспілки' && n) history.replaceState(null, '', '#/' + encodeURIComponent(n.id) + '/p=' + encodeURIComponent(k));
      currentAnchor = 'p=' + k; Finance.render(el, k);
    }));
  },
};
function monthsOf(p){
  const out = []; if (!p.start) return out;
  let y = +p.start.slice(0, 4), m = +p.start.slice(5, 7);
  const ey = +p.end.slice(0, 4), em = +p.end.slice(5, 7);
  const lim = p.status === 'current' && p.as_of ? p.as_of.slice(0, 7) : null;
  while (y < ey || (y === ey && m <= em)) { const k = `${y}-${String(m).padStart(2, '0')}`; if (lim && k > lim) break; out.push(k); m++; if (m > 12) { m = 1; y++; } }
  return out;
}

/* ---------- підвал ---------- */
function buildFooter(){
  $('#site-foot').innerHTML = `<div class="in"><div class="cp">${esc(W.site.copyright)}<small>Вікі ППОС ОНЕУ</small></div>
    <a class="soc" href="${esc(W.site.telegram)}" target="_blank" rel="noopener" title="Telegram: t.me/pposoneu" aria-label="Telegram">${ICON.tg}</a>
    <a class="soc" href="${esc(W.site.instagram)}" target="_blank" rel="noopener" title="Instagram: @ppos.oneu" aria-label="Instagram">${ICON.ig}</a></div>`;
  $('#side-badge').innerHTML = membersBadge(true);
}

/* ---------- org chart ---------- */
function buildOrg(slot){
  const O = W.org;
  const box = b => {
    const n = b.note ? byId[b.note] : null;
    const ik = b.img || (n ? n.img : ''), img = ik ? themed(ik, '_s') : '';
    const ring = n ? n.color : (b.color || 'var(--lilac)');
    const inner = `${img ? `<img${isIco(ik) ? ` class="${icoCls(ik)}"` : ''} src="${img}" alt="">` : ''}<span>${esc(b.title)}${b.sub ? `<small>${esc(b.sub)}</small>` : ''}</span>`;
    return n ? `<a class="box${b.cls ? ' ' + b.cls : ''}" data-k="${b.k}" href="#/${encodeURIComponent(n.id)}" style="--ring:${ring}">${inner}</a>`
             : `<div class="box ${b.cls || 'plain'}" data-k="${b.k}" style="--ring:${ring}">${inner}</div>`;
  };
  const wrap = document.createElement('div'); wrap.className = 'org';
  wrap.innerHTML = `<svg class="wires"></svg>` + O.tiers.map((t, i) => `<div class="tier" style="--lvl:${i}"><span class="tier-label">${esc(t.label)}</span>${t.boxes.map(box).join('')}</div>`).join('') +
    `<div class="legend"><span><i></i>обирає / створює</span><span><i class="d"></i>контролює</span></div>`;
  slot.replaceWith(wrap);
  const draw = () => {
    const W0 = wrap.clientWidth, narrow = W0 < 600; wrap.classList.toggle('narrow', narrow);
    const maxN = Math.max(...O.tiers.map(t => t.boxes.filter(b => !(b.cls || '').includes('wide')).length));
    wrap.style.setProperty('--bw', Math.max(86, Math.min(120, Math.floor((W0 - 20 - (maxN - 1) * 9) / maxN))) + 'px');
    const svg = $('svg.wires', wrap); svg.innerHTML = ''; if (narrow) return;
    const R = wrap.getBoundingClientRect();
    const rect = k => { const e = $(`[data-k="${k}"]`, wrap); if (!e) return null; const r = e.getBoundingClientRect(); return {x: r.left - R.left, y: r.top - R.top, w: r.width, h: r.height}; };
    const css = getComputedStyle(document.documentElement);
    const lil = css.getPropertyValue('--lilac').trim() || '#AD78E0', org = css.getPropertyValue('--orange').trim() || '#EE8207';
    let paths = '';
    const byParent = {};
    O.edges.forEach(([a, b, kind]) => { if (kind === 'ctrl') return; (byParent[a] = byParent[a] || []).push(b); });
    Object.entries(byParent).forEach(([a, kids]) => {
      const p = rect(a); if (!p) return;
      const ks = kids.map(rect).filter(Boolean); if (!ks.length) return;
      const x1 = p.x + p.w / 2, y1 = p.y + p.h;
      const topMin = Math.min(...ks.map(k => k.y));
      const ym = y1 + (topMin - y1) / 2;
      paths += `<path d="M${x1} ${y1}V${ym}" />`;
      const xs = ks.map(k => k.x + k.w / 2);
      paths += `<path d="M${Math.min(x1, ...xs)} ${ym}H${Math.max(x1, ...xs)}" />`;
      ks.forEach(k => { paths += `<path d="M${k.x + k.w / 2} ${ym}V${k.y}" />`; });
    });
    let ctrl = '', lbl = '';
    O.edges.filter(e => e[2] === 'ctrl').forEach(([a, b]) => {
      const p = rect(a), q = rect(b); if (!p || !q) return;
      const x1 = p.x + p.w / 2, x2 = q.x + q.w / 2, y1 = p.y + p.h, y2 = q.y + q.h, cy = Math.max(y1, y2) + 4;
      ctrl += `<path d="M${x1 - 10} ${y1}Q${(x1 + x2) / 2} ${cy + 8} ${x2 + 10} ${y2}" /><path d="M${x2 + 6} ${y2 + 9}L${x2 + 10} ${y2}L${x2 + 18} ${y2 + 5}" />`;
      lbl += `<text x="${(x1 + x2) / 2}" y="${cy + 3}" text-anchor="middle" font-size="10.5" fill="${org}" stroke="none" style="font-family:Cuprum,sans-serif;letter-spacing:.06em">контроль</text>`;
    });
    svg.innerHTML = `<g fill="none" stroke="${lil}" stroke-width="1.6" opacity=".8">${paths}</g><g fill="none" stroke="${org}" stroke-width="1.8" stroke-dasharray="5 4">${ctrl}</g>${lbl}`;
  };
  draw();
  if (window.ResizeObserver) new ResizeObserver(draw).observe(wrap);
  document.fonts && document.fonts.ready.then(draw);
}

/* ---------- legitimacy calculator ---------- */
function buildCalc(slot){
  const d = document.createElement('div'); d.className = 'calc';
  d.innerHTML = `<h4>Калькулятор циклу повноважень</h4>
    <p class="hint">Вкажіть дату останньої звітно-виборної конференції. Вікі розрахує, до коли діють повноваження обраних нею органів (до 5 років, п. 2.7.3) і що треба встигнути цього року. Дата зберігається лише у вашому браузері.</p>
    <label>Звітно-виборна конференція відбулася <input type="date" id="cdate"></label>
    <div class="bar" id="cbar"></div><div class="grid" id="cgrid"></div>`;
  slot.replaceWith(d);
  const inp = $('#cdate', d);
  inp.value = store.get('ppos-elect') || '';
  const f = x => x.toLocaleDateString('uk-UA', {day:'2-digit', month:'2-digit', year:'numeric'});
  const today = new Date(); today.setHours(0,0,0,0);
  const update = () => {
    store.set('ppos-elect', inp.value);
    const bar = $('#cbar', d), grid = $('#cgrid', d);
    const qEnd = new Date(today.getFullYear(), Math.floor(today.getMonth() / 3) * 3 + 3, 0);
    const yEnd = new Date(today.getFullYear(), 11, 31);
    const common = `
      <div class="cell"><div class="l">Засідання профкому в цьому кварталі</div><div class="v">до ${f(qEnd)}</div><div class="s">не рідше разу на квартал · п. 2.12</div></div>
      <div class="cell"><div class="l">Профспілкові збори (конференція) у ${today.getFullYear()} р.</div><div class="v">≥ 2 рази до ${f(yEnd)}</div><div class="s">п. 2.1 · звітні збори щороку (п. 46 Статуту)</div></div>`;
    if (!inp.value) { bar.style.display = 'none'; grid.innerHTML = common; return; }
    const s = new Date(inp.value + 'T00:00:00'); const e = new Date(s); e.setFullYear(s.getFullYear() + 5);
    const total = e - s, done = Math.min(Math.max(today - s, 0), total), left = Math.round((e - today) / 864e5);
    bar.style.display = '';
    let ticks = ''; for (let i = 0; i <= 5; i++) { const t = new Date(s); t.setFullYear(s.getFullYear() + i); ticks += `<div class="tick" style="left:${i * 20}%"><span>${t.getFullYear()}</span></div>`; }
    bar.innerHTML = `<div class="fill" style="width:${done / total * 100}%"></div>${ticks}${today >= s && today <= e ? `<div class="now" style="left:${done / total * 100}%">сьогодні</div>` : ''}`;
    const expired = left < 0;
    grid.innerHTML = `
      <div class="cell"><div class="l">Профком, голова, заступники, ревізійна комісія</div><div class="v${expired ? ' warn' : ''}">до ${f(e)}</div><div class="s">п. 2.7.3 · п. 93 Статуту</div></div>
      <div class="cell"><div class="l">${expired ? 'Строк повноважень' : 'Залишилось'}</div><div class="v${expired || left < 180 ? ' warn' : ''}">${expired ? 'сплив ' + Math.abs(left) + ' дн. тому' : left + ' дн.'}</div><div class="s">${expired ? 'потрібна звітно-виборна конференція' : 'до звітно-виборної конференції'}</div></div>
      <div class="cell"><div class="l">Постійні комісії (КМЗ, КЗПС та ін.)</div><div class="v">до ${f(e)}</div><div class="s">строк профкому · п. 3.5 КМЗ, п. 3.7 КЗПС</div></div>
      <div class="cell"><div class="l">Профбюро та профгрупорги, обрані тоді ж</div><div class="v">до ${f(e)}</div><div class="s">до 5 років · пп. 2.7.1–2.7.2</div></div>` + common;
  };
  inp.addEventListener('input', update); update();
}

/* ---------- attachments ---------- */
function download(name, path){
  const meta = W.att[name], b64 = ATT[name];
  if (!meta || !b64) { toast('Файл недоступний'); return; }
  const bin = atob(b64), arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  const url = URL.createObjectURL(new Blob([arr], {type: meta.mime}));
  const a = document.createElement('a'); a.href = url; a.download = meta.download || name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  toast('Завантаження: ' + (meta.download || name));
}

/* ---------- hover preview ---------- */
const tplCache = {};
function noteFrag(id){ if (!tplCache[id]) { const t = document.createElement('template'); t.innerHTML = byId[id].html; tplCache[id] = t.content; } return tplCache[id]; }
function previewHTML(id, anchor){
  const frag = noteFrag(id); let parts = [];
  if (anchor && anchor[0] === '^') {
    const b = frag.getElementById ? frag.getElementById('b-' + anchor.slice(1)) : frag.querySelector('#b-' + CSS.escape(anchor.slice(1)));
    if (b) { const blk = b.closest('p,li,tr,blockquote,.callout') || b.parentElement; if (blk.tagName === 'TR') { parts.push('<table>' + blk.outerHTML + '</table>'); } else parts.push(blk.outerHTML); }
  } else if (anchor) {
    const h = frag.querySelector('#' + CSS.escape(anchor));
    if (h) { let el = h, k = 0; while (el && k < 5) { if (k && /^H[12]$/.test(el.tagName)) break; parts.push(el.outerHTML); el = el.nextElementSibling; k++; } }
  }
  if (!parts.length) { let k = 0; for (const el of frag.children) { if (k >= 4) break; if (el.matches('.north-star, .slot, .hero')) continue; parts.push(el.outerHTML); k++; } }
  return parts.join('');
}
const pop = () => $('#pop');
let popT = null, popHideT = null, popFor = null, popScroll = 0;
function showPop(a){
  const id = a.dataset.note; if (!byId[id]) return;
  const anchor = a.dataset.anchor || '';
  const n = byId[id], p = pop();
  const label = anchor ? (anchor[0] === '^' ? 'п. ' + anchor.slice(2).replace(/-/g, '.').replace(/b+$/, '') : '§') : '';
  p.innerHTML = `<div class="ph">${miniImg(n)}<span>${esc(n.title)}</span>${label ? `<small>${esc(label)}</small>` : ''}</div><div class="note">${previewHTML(id, anchor)}</div>`;
  p.style.setProperty('--ring', n.color);
  p.classList.add('show');
  const r = a.getBoundingClientRect(), pw = p.offsetWidth, ph = p.offsetHeight;
  let x = Math.min(Math.max(8, r.left), innerWidth - pw - 8);
  let y = r.bottom + 8; if (y + ph > innerHeight - 8) y = Math.max(8, r.top - ph - 8);
  p.style.left = x + 'px'; p.style.top = y + 'px';
  popFor = a; popScroll = $('#view').scrollTop;
}
function hidePop(now){ clearTimeout(popT); clearTimeout(popHideT); if (now) { pop().classList.remove('show'); popFor = null; } else popHideT = setTimeout(() => { pop().classList.remove('show'); popFor = null; }, 220); }
function initPop(){
  if (matchMedia('(hover: none)').matches) return;
  document.addEventListener('mouseover', e => {
    const a = e.target.closest('a.internal');
    if (a && !a.closest('.hero-cards, .tiles, .folder-cards, .mdocs, .arch') && a.dataset.note) {
      clearTimeout(popHideT); if (popFor === a) return;
      clearTimeout(popT); popT = setTimeout(() => showPop(a), 320);
    } else if (e.target.closest('#pop')) { clearTimeout(popHideT); }
  });
  document.addEventListener('mouseout', e => {
    const a = e.target.closest('a.internal, #pop');
    if (a && !(e.relatedTarget && (a.contains(e.relatedTarget) || (e.relatedTarget.closest && e.relatedTarget.closest('#pop'))))) { clearTimeout(popT); hidePop(false); }
  });
  $('#view').addEventListener('scroll', () => { if (popFor && Math.abs($('#view').scrollTop - popScroll) > 60) hidePop(true); }, {passive: true});
}

/* ---------- graph ---------- */
const Graphs = [];
const IMGS = {};
function nodeImage(n){
  if (!IMGS[n.img]) { const im = new Image(); im.onload = () => Graphs.forEach(g => g.draw()); im.src = isIco(n.img) ? imgM(n) : imgS(n); IMGS[n.img] = im; }
  return IMGS[n.img];
}
function embImage(n){   // емблема для графа – окремо для світлої й темної теми
  const k = n.img + (currentTheme() === 'dark' ? ':d' : ':l');
  if (!IMGS[k]) { const im = new Image(); im.onload = () => Graphs.forEach(g => g.draw()); im.src = imgM(n); IMGS[k] = im; }
  return IMGS[k];
}
const TINT = {};
function tintedIcon(key, im, dark){
  const k = key + (dark ? ':d' : ':l');
  if (TINT[k]) return TINT[k];
  if (!(im.complete && im.naturalWidth)) return null;
  const c = document.createElement('canvas'); c.width = c.height = 160;
  const x = c.getContext('2d'); x.drawImage(im, 0, 0, 160, 160);
  x.globalCompositeOperation = 'source-in'; x.fillStyle = dark ? '#E0CCFF' : '#342067'; x.fillRect(0, 0, 160, 160);
  return (TINT[k] = c);
}
const KIDS = {}; W.notes.forEach(n => { if (n.parent) (KIDS[n.parent] = KIDS[n.parent] || []).push(n.id); });
function radialSeed(){
  const pos = {}, leaves = id => (KIDS[id] || []).length ? KIDS[id].reduce((s, c) => s + leaves(c), 0) : 1;
  const place = (id, depth, a0, a1) => {
    const a = (a0 + a1) / 2, R = depth * 135;
    pos[id] = {x: Math.cos(a) * R, y: Math.sin(a) * R};
    let cur = a0; const tot = leaves(id);
    (KIDS[id] || []).forEach(c => { const span = (a1 - a0) * leaves(c) / tot; place(c, depth + 1, cur, cur + span); cur += span; });
  };
  place(W.home, 0, -Math.PI / 2, Math.PI * 1.5);
  return pos;
}
class Graph {
  constructor(canvas, opts){
    this.c = canvas; this.ctx = canvas.getContext('2d'); this.o = opts; this.nodes = []; this.edges = []; this.k = 1; this.tx = 0; this.ty = 0;
    this.hover = null; this.focusId = null; this.alpha = 0; this.raf = null; this.pointers = new Map(); this.showDocs = true; this.labels = true; this.showRefs = true;
    Graphs.push(this); this.bind();
    if (window.ResizeObserver) new ResizeObserver(() => { this.resize(); this.draw(); }).observe(canvas);
  }
  resize(){ const r = this.c.getBoundingClientRect(); this.w = r.width; this.h = r.height; this.dpr = window.devicePixelRatio || 1; this.c.width = Math.max(1, r.width * this.dpr); this.c.height = Math.max(1, r.height * this.dpr); }
  setData(ids, focus){
    const old = {}; this.nodes.forEach(n => old[n.id] = n);
    const set = new Set(ids);
    const deg = {};
    W.edges.forEach(([a, b]) => { if (set.has(a) && set.has(b)) { deg[a] = (deg[a] || 0) + 1; deg[b] = (deg[b] || 0) + 1; } });
    const N = ids.length, seed = this.o.local ? null : radialSeed();
    this.nodes = ids.map((id, i) => {
      const src = byId[id], o = old[id];
      const ring = {'огляд': 0, 'орган': 1, 'комісія': 2, 'документ': 3}[src.type] ?? 2;
      const ang = (i / N) * Math.PI * 2 + ring * .7;
      const R = this.o.local ? (id === focus ? 0 : 110) : (src.id === W.home ? 0 : 70 + ring * 120);
      let r = this.o.local ? (id === focus ? 26 : 17) : 15 + 3.2 * Math.sqrt(deg[id] || 0);
      if (!this.o.local && src.id === W.home) r *= 1.25;
      const sx = seed && seed[id] ? seed[id].x : Math.cos(ang) * R + (i % 3) * 3, sy = seed && seed[id] ? seed[id].y : Math.sin(ang) * R + (i % 5) * 3;
      const lw = Math.max(r * 2, (src.short || src.title).length * 6.6);
      return { id, src, r, lw, deg: deg[id] || 0, x: o ? o.x : sx, y: o ? o.y : sy, vx: 0, vy: 0, img: nodeImage(src) };
    });
    const idx = {}; this.nodes.forEach((n, i) => idx[n.id] = i);
    this.edges = W.edges.filter(([a, b]) => idx[a] != null && idx[b] != null).map(([a, b, w, kind]) => {
      const A = this.nodes[idx[a]], B = this.nodes[idx[b]];
      const child = kind === 'tree' ? (byId[a].parent === b ? A : B) : null;
      return {a: A, b: B, w, kind, child};
    });
    this.adj = {}; this.edges.forEach(e => { (this.adj[e.a.id] = this.adj[e.a.id] || new Set()).add(e.b.id); (this.adj[e.b.id] = this.adj[e.b.id] || new Set()).add(e.a.id); });
    this.focusId = focus;
    this.treeNb = new Set(this.edges.filter(e => e.kind === 'tree' && (e.a.id === focus || e.b.id === focus)).map(e => e.a.id === focus ? e.b.id : e.a.id));
    this.resize();
    this.alpha = 1; for (let i = 0; i < 260; i++) this.tick();
    this.fit(); this.alpha = 0.25; this.loop();
  }
  tick(){
    const ns = this.nodes, a = this.alpha;
    for (let i = 0; i < ns.length; i++) for (let j = i + 1; j < ns.length; j++) {
      const p = ns[i], q = ns[j]; let dx = q.x - p.x, dy = q.y - p.y; let d2 = dx * dx + dy * dy; if (d2 < 1) { dx = Math.random() - .5; dy = Math.random() - .5; d2 = 1; }
      const d = Math.sqrt(d2), f = (this.o.local ? 3400 : 16000) * a / d2;
      const fx = dx / d * f, fy = dy / d * f; p.vx -= fx; p.vy -= fy; q.vx += fx; q.vy += fy;
      const min = p.r + q.r + (this.o.local ? 34 : 70);
      if (d < min) { const push = (min - d) / d * .5; p.vx -= dx * push * .5; p.vy -= dy * push * .5; q.vx += dx * push * .5; q.vy += dy * push * .5; }
      if (!this.o.local) {
        const lw = (p.lw + q.lw) / 2 + 12;
        if (Math.abs(dy) < 34 && Math.abs(dx) < lw) { const s = (lw - Math.abs(dx)) * .08 * (dx < 0 ? -1 : 1); p.vx -= s; q.vx += s; }
      }
    }
    this.edges.forEach(e => {
      const tree = e.kind === 'tree';
      const L = this.o.local ? (tree ? 100 : 115) : (tree ? 150 : 300), K = this.o.local ? (tree ? .06 : .03) : (tree ? .07 : .002);
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, d = Math.sqrt(dx * dx + dy * dy) || 1; const f = (d - L) * K * a; const fx = dx / d * f, fy = dy / d * f; e.a.vx += fx; e.a.vy += fy; e.b.vx -= fx; e.b.vy -= fy; });
    ns.forEach(n => {
      const g = this.o.local && n.id === this.focusId ? .2 : (this.o.local ? .02 : .012);
      n.vx -= n.x * g * a; n.vy -= n.y * g * a;
      if (n.fx != null) { n.x = n.fx; n.y = n.fy; n.vx = n.vy = 0; return; }
      n.vx *= .58; n.vy *= .58; n.x += n.vx; n.y += n.vy;
    });
    this.alpha *= .985;
  }
  loop(){
    if (this.raf) return;
    const step = () => {
      if (this.alpha > .004) { this.tick(); this.draw(); this.raf = requestAnimationFrame(step); }
      else { this.raf = null; this.draw(); }
    };
    this.raf = requestAnimationFrame(step);
  }
  reheat(a = .3){ this.alpha = Math.max(this.alpha, a); this.loop(); }
  visible(n){ return this.showDocs || !isDoc(n.src) || n.id === this.focusId; }
  fit(){
    const vs = this.nodes.filter(n => this.visible(n)); if (!vs.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    vs.forEach(n => { x0 = Math.min(x0, n.x - n.r); y0 = Math.min(y0, n.y - n.r); x1 = Math.max(x1, n.x + n.r); y1 = Math.max(y1, n.y + n.r + 18); });
    const pad = this.o.local ? 26 : 70, top = this.o.local ? 0 : 50;
    const k = Math.min((this.w - pad * 2) / (x1 - x0 || 1), (this.h - pad * 2 - top) / (y1 - y0 || 1));
    this.k = Math.max(.25, Math.min(this.o.local ? 1.15 : 1.6, k));
    this.tx = -(x0 + x1) / 2 * this.k; this.ty = -(y0 + y1) / 2 * this.k + top / 2;
  }
  toWorld(sx, sy){ return {x: (sx - this.w / 2 - this.tx) / this.k, y: (sy - this.h / 2 - this.ty) / this.k}; }
  pick(sx, sy){ const p = this.toWorld(sx, sy); let best = null; this.nodes.forEach(n => { if (!this.visible(n)) return; const d = Math.hypot(n.x - p.x, n.y - p.y); if (d < n.r + 4 / this.k && (!best || d < best.d)) best = {n, d}; }); return best && best.n; }
  draw(){
    const ctx = this.ctx; if (!this.w) this.resize(); if (!this.w || !this.h) return;
    const css = getComputedStyle(document.documentElement);
    const C = k => css.getPropertyValue(k).trim();
    const edgeC = C('--graph-edge'), labelC = C('--graph-label'), halo = C('--graph-halo'), orange = '#EE8207';
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0); ctx.clearRect(0, 0, this.w, this.h);
    ctx.translate(this.w / 2 + this.tx, this.h / 2 + this.ty); ctx.scale(this.k, this.k);
    const hot = this.hover ? this.hover.id : null;
    const near = hot ? this.adj[hot] || new Set() : null;
    const dim = n => hot && n.id !== hot && !near.has(n.id);
    // edges
    const order = this.edges.slice().sort((x, y) => (x.kind === 'tree') - (y.kind === 'tree'));
    order.forEach(e => {
      if (!this.visible(e.a) || !this.visible(e.b)) return;
      const tree = e.kind === 'tree';
      if (!tree && !this.showRefs) return;
      const on = hot && (e.a.id === hot || e.b.id === hot);
      ctx.globalAlpha = hot && !on ? .1 : (tree ? .9 : .7);
      ctx.strokeStyle = on ? orange : tree ? e.child.src.color : edgeC;
      ctx.lineWidth = (on ? 2.4 : tree ? 2.6 : .9 + Math.min(e.w, 8) * .08) / Math.sqrt(this.k);
      if (tree && !on) { ctx.save(); ctx.globalAlpha *= .35; ctx.lineWidth *= 3; ctx.strokeStyle = e.child.src.color; ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke(); ctx.restore(); }
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
    });
    ctx.globalAlpha = 1;
    // nodes
    this.nodes.forEach(n => {
      if (!this.visible(n)) return;
      ctx.globalAlpha = dim(n) ? .22 : 1;
      const r = n.r * (n.id === hot ? 1.12 : 1), ico = isIco(n.src.img), doc = !ico && isDoc(n.src);
      if (ICO_EMB.has(n.src.img)) {   // емблема: коло зображення = коло вузла; виділення – світінням, без ободка
        const im = embImage(n.src);
        if (im.complete && im.naturalWidth) {
          const sel = n.id === hot || n.id === this.focusId;
          if (sel) { ctx.save(); ctx.shadowColor = n.id === hot ? 'rgba(238,130,7,.85)' : 'rgba(173,120,224,.8)'; ctx.shadowBlur = 18; }
          ctx.drawImage(im, n.x - r, n.y - r, r * 2, r * 2);
          if (sel) ctx.restore();
        }
        return;
      }
      const shape = () => { ctx.beginPath(); if (doc) { const s = r * .9; if (ctx.roundRect) ctx.roundRect(n.x - s, n.y - s, s * 2, s * 2, s * .32); else ctx.rect(n.x - s, n.y - s, s * 2, s * 2); } else ctx.arc(n.x, n.y, r, 0, Math.PI * 2); };
      if (n.id === hot || n.id === this.focusId) { ctx.save(); ctx.shadowColor = n.id === hot ? 'rgba(238,130,7,.7)' : 'rgba(173,120,224,.6)'; ctx.shadowBlur = 18; shape(); ctx.fillStyle = '#342067'; ctx.fill(); ctx.restore(); }
      if (ico) {
        const dark = currentTheme() === 'dark', inv = ICO_INV.has(n.src.img), sel = n.id === hot || n.id === this.focusId;
        shape(); ctx.fillStyle = dark ? '#3A2573' : '#FFFFFF'; ctx.fill();
        if (inv) { const tc = tintedIcon(n.src.img, n.img, dark); if (tc) ctx.drawImage(tc, n.x - r, n.y - r, r * 2, r * 2); }
        else if (n.img.complete && n.img.naturalWidth) {   // кольорова іконка без власного кола – вписуємо в коло
          const w = n.img.naturalWidth, h = n.img.naturalHeight, q = r * Math.min(1.45, 1.68 / (ICO_FIT[n.src.img] || 1)) / Math.max(w, h);
          ctx.drawImage(n.img, n.x - w * q / 2, n.y - h * q / 2, w * q, h * q);
        }
        if (sel || !inv) { shape(); ctx.lineWidth = (n.id === this.focusId ? 3.4 : 2.2) / Math.sqrt(this.k); ctx.strokeStyle = sel ? orange : n.src.color; ctx.stroke(); }
        return;
      }
      ctx.save(); shape(); ctx.clip();
      ctx.fillStyle = '#342067'; ctx.fillRect(n.x - r, n.y - r, r * 2, r * 2);
      if (n.img.complete && n.img.naturalWidth) { const s = doc ? r * .9 : r; ctx.drawImage(n.img, n.x - s, n.y - s, s * 2, s * 2); }
      ctx.restore();
      shape(); ctx.lineWidth = (n.id === this.focusId ? 3.4 : 2.2) / Math.sqrt(this.k); ctx.strokeStyle = n.id === hot || n.id === this.focusId ? orange : n.src.color; ctx.stroke();
    });
    // labels
    const showAll = this.o.local || this.k > .55;
    this.nodes.forEach(n => {
      if (!this.visible(n)) return;
      if (!(this.labels && showAll) && n.id !== hot && !(near && near.has(n.id))) return;
      if (this.o.local && n.id !== hot && n.id !== this.focusId && !this.treeNb.has(n.id) && !(near && near.has(n.id))) return;
      ctx.globalAlpha = dim(n) ? .25 : 1;
      const fs = (this.o.local ? 11.5 : 13) / Math.min(1, Math.max(.75, this.k));
      ctx.font = `${n.id === hot ? 700 : 400} ${fs}px Cuprum, "Arial Narrow", sans-serif`;
      ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      const txt = n.id === hot ? n.src.title : (n.src.short || n.src.title);
      const max = this.o.local && n.id !== hot ? 20 : 40;
      const label = txt.length > max ? txt.slice(0, max - 1) + '…' : txt;
      ctx.lineWidth = 3.5; ctx.strokeStyle = halo; ctx.lineJoin = 'round';
      ctx.strokeText(label, n.x, n.y + n.r + 5); ctx.fillStyle = n.id === hot ? orange : labelC; ctx.fillText(label, n.x, n.y + n.r + 5);
    });
    ctx.globalAlpha = 1;
  }
  bind(){
    const c = this.c; let down = null, moved = false, pinch = null;
    const pos = e => { const r = c.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; };
    c.addEventListener('pointerdown', e => {
      c.setPointerCapture(e.pointerId); this.pointers.set(e.pointerId, pos(e));
      if (this.pointers.size === 2) { const [p, q] = [...this.pointers.values()]; pinch = {d: Math.hypot(p.x - q.x, p.y - q.y), k: this.k}; down = null; return; }
      const p = pos(e), n = this.pick(p.x, p.y); moved = false;
      down = {p, n, tx: this.tx, ty: this.ty};
      if (n) { n.fx = n.x; n.fy = n.y; }
      c.classList.add('drag');
    });
    c.addEventListener('pointermove', e => {
      const p = pos(e);
      if (this.pointers.has(e.pointerId)) this.pointers.set(e.pointerId, p);
      if (pinch && this.pointers.size === 2) { const [a, b] = [...this.pointers.values()]; const d = Math.hypot(a.x - b.x, a.y - b.y); this.zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, pinch.k * d / pinch.d / this.k); return; }
      if (down) {
        const dx = p.x - down.p.x, dy = p.y - down.p.y; if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
        if (down.n) { const w = this.toWorld(p.x, p.y); down.n.fx = w.x; down.n.fy = w.y; if (moved) this.reheat(.25); this.draw(); }
        else { this.tx = down.tx + dx; this.ty = down.ty + dy; this.draw(); }
        return;
      }
      const n = this.pick(p.x, p.y);
      if (n !== this.hover) { this.hover = n; c.style.cursor = n ? 'pointer' : ''; this.draw(); }
    });
    const up = e => {
      this.pointers.delete(e.pointerId); if (this.pointers.size < 2) pinch = null;
      c.classList.remove('drag');
      if (!down) return;
      if (down.n) { down.n.fx = down.n.fy = null; if (!moved) this.o.onOpen(down.n.id); }
      down = null;
    };
    c.addEventListener('pointerup', up); c.addEventListener('pointercancel', up);
    c.addEventListener('pointerleave', () => { if (!down && this.hover) { this.hover = null; this.draw(); } });
    c.addEventListener('wheel', e => { e.preventDefault(); const p = pos(e); this.zoomAt(p.x, p.y, Math.exp(-e.deltaY * .0015)); }, {passive: false});
  }
  zoomAt(sx, sy, f){
    const k2 = Math.max(.2, Math.min(4, this.k * f)); f = k2 / this.k;
    const cx = sx - this.w / 2, cy = sy - this.h / 2;
    this.tx = cx - (cx - this.tx) * f; this.ty = cy - (cy - this.ty) * f; this.k = k2; this.draw();
  }
}

const localGraph = {
  g: null,
  focus(id){
    if (!this.g) this.g = new Graph($('#lg'), {local: true, onOpen: nid => { location.hash = '#/' + encodeURIComponent(nid); }});
    const mine = W.edges.filter(e => e[0] === id || e[1] === id).map(e => ({o: e[0] === id ? e[1] : e[0], w: e[2], tree: e[3] === 'tree'}));
    const tree = mine.filter(x => x.tree).map(x => x.o);
    const refs = mine.filter(x => !x.tree).sort((a, b) => b.w - a.w).slice(0, Math.max(0, 9 - tree.length)).map(x => x.o);
    const ids = [id, ...new Set([...tree, ...refs])];
    this.g.setData(ids, id);
  }
};
const globalGraph = {
  g: null, isOpen: false,
  open(){
    const m = $('#graph'); m.classList.add('open'); this.isOpen = true; hidePop(true); closeDrawers();
    if (!this.g) {
      this.g = new Graph($('#gg'), {local: false, onOpen: nid => { this.close(); location.hash = '#/' + encodeURIComponent(nid); }});
      this.g.showDocs = store.get('ppos-gdocs') !== '0'; $('#gdocs').checked = this.g.showDocs;
      this.g.setData(W.notes.map(n => n.id), current);
    } else { this.g.resize(); this.setFocus(current); this.g.draw(); }
    $('#btn-graph').classList.add('on');
  },
  close(){ $('#graph').classList.remove('open'); this.isOpen = false; $('#btn-graph').classList.remove('on'); },
  setFocus(id){ if (this.g) { this.g.focusId = id; this.g.draw(); } }
};

/* ---------- search ---------- */
const norm = s => s.toLowerCase().replace(/[’']/g, "'").replace(/ё/g, 'е');
let sel = 0;
function search(q){
  const box = $('#results'), tree = $('#tree');
  q = norm(q.trim());
  if (!q) { box.hidden = true; tree.hidden = false; return; }
  box.hidden = false; tree.hidden = true;
  const res = [];
  W.notes.forEach(n => {
    const t = norm(n.title + ' ' + (n.short || '') + ' ' + n.aliases.join(' '));
    const body = norm(n.text);
    let score = 0, i = body.indexOf(q), cnt = 0;
    if (t.includes(q)) score += 100;
    if (i >= 0) { let j = i; while (j >= 0 && cnt < 50) { cnt++; j = body.indexOf(q, j + q.length); } score += Math.min(cnt, 30); }
    if (!score) return;
    let snip = '';
    if (i >= 0) { const s = Math.max(0, i - 60); const raw = n.text.slice(s, i + q.length + 90); const k = i - s; snip = (s ? '…' : '') + esc(raw.slice(0, k)) + '<mark>' + esc(raw.slice(k, k + q.length)) + '</mark>' + esc(raw.slice(k + q.length)) + '…'; }
    res.push({n, score, snip, cnt});
  });
  res.sort((a, b) => b.score - a.score);
  sel = 0;
  box.innerHTML = res.length ? res.map((r, i) => `<div class="r${i ? '' : ' sel'}" data-id="${esc(r.n.id)}"><div class="t">${miniImg(r.n)}<span>${esc(r.n.title)}</span>${r.cnt ? `<span class="ab" style="margin-left:auto;color:var(--faint);font-size:12px">${r.cnt}</span>` : ''}</div>${r.snip ? `<div class="s">${r.snip}</div>` : ''}</div>`).join('') : '<div class="none">Нічого не знайдено</div>';
  $$('.r', box).forEach(r => r.addEventListener('click', () => openFromSearch(r.dataset.id)));
}
function openFromSearch(id){
  const q = $('#q').value.trim();
  location.hash = '#/' + encodeURIComponent(id);
  closeDrawers();
  setTimeout(() => highlightText(q), 60);
}
function highlightText(q){
  if (!q) return; const nq = norm(q);
  const walker = document.createTreeWalker($('#article .note'), NodeFilter.SHOW_TEXT);
  let node; while ((node = walker.nextNode())) { const i = norm(node.nodeValue).indexOf(nq); if (i >= 0) { const el = node.parentElement.closest('p,li,td,h2,h3,.callout') || node.parentElement; el.scrollIntoView({block: 'center', behavior: 'smooth'}); el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash'); break; } }
}

/* ---------- drawers & keys ---------- */
function closeDrawers(){ $('#app').classList.remove('show-left', 'show-right'); }
/* ---------- редактор сторінок (sync/editor.py у wiki-sync; лише на сайті, не у файлі HTML) ---------- */
const Editor = {
  on: false, me: null,
  api(path, opt = {}) {
    const o = { credentials: 'same-origin', ...opt, headers: { 'Accept': 'application/json', ...(opt.body ? { 'Content-Type': 'application/json' } : {}), ...(opt.method && opt.method !== 'GET' ? { 'X-PPOS-Edit': '1' } : {}) } };
    return fetch('edit/api/' + path, o).then(async r => { const d = await r.json().catch(() => ({})); if (!r.ok) { const e = new Error(d.detail || ('HTTP ' + r.status)); e.status = r.status; throw e; } return d; });
  },
  async probe() {
    if (!/^https?:$/.test(location.protocol)) return;
    try { await this.api('ping'); this.on = true; } catch (e) { return; }
    try { this.me = await this.api('me'); } catch (e) { this.me = null; }
    this.button();
  },
  button() {
    let b = $('#edit-fab');
    if (!b) { b = document.createElement('button'); b.id = 'edit-fab'; b.type = 'button'; b.addEventListener('click', () => this.open()); document.body.appendChild(b); }
    const id = parseHash().id;
    b.hidden = !this.on || !id || id[0] === '@' || !byId[id];
    b.innerHTML = '✎ Редагувати' + (this.me ? '' : ' <span>· вхід</span>');
    b.title = this.me ? `Редагувати сторінку (${this.me.name || this.me.email})` : 'Редагування — для власників права в SPILKA (голова КМК та ін.)';
  },
  dialog(html) {
    let d = $('#ed-dlg'); if (d) d.remove();
    d = document.createElement('dialog'); d.id = 'ed-dlg'; d.className = 'ed-dlg'; d.innerHTML = html; document.body.appendChild(d);
    d.addEventListener('close', () => d.remove()); d.showModal(); return d;
  },
  login() {
    return new Promise(resolve => {
      const d = this.dialog(`<form method="dialog" class="ed-box"><h2>Вхід для редагування</h2>
        <p class="muted">Логін — ваш e-mail, як у SPILKA; пароль задає Голова й надсилає бот Strike.</p>
        <label>E-mail<input id="ed-email" type="email" autocomplete="username" required></label>
        <label>Пароль<input id="ed-pw" type="password" autocomplete="current-password" required></label>
        <div class="ed-err" id="ed-err"></div>
        <div class="ed-act"><button value="cancel" formnovalidate>Скасувати</button><button id="ed-go" class="pri" value="ok">Увійти</button></div></form>`);
      $('#ed-go', d).addEventListener('click', async e => {
        e.preventDefault();
        try { this.me = await this.api('login', { method: 'POST', body: JSON.stringify({ email: $('#ed-email', d).value, password: $('#ed-pw', d).value }) }); d.close(); this.button(); resolve(true); }
        catch (err) { $('#ed-err', d).textContent = err.message; }
      });
      d.addEventListener('close', () => resolve(!!this.me));
    });
  },
  async open() {
    const id = parseHash().id;
    if (!this.me && !(await this.login())) return;
    let note;
    try { note = await this.api('note?id=' + encodeURIComponent(id)); }
    catch (e) { if (e.status === 401) { this.me = null; this.button(); return this.open(); } alert(e.message); return; }
    const d = this.dialog(`<form method="dialog" class="ed-box wide"><h2>✎ ${esc(note.id)}</h2>
      <p class="muted">Розмітка Obsidian (Markdown). ${note.blocks.length ? 'Рядки між <code>%% ppos:… %%</code> і <code>%% /ppos:… %%</code> — живі дані, оновлюються автоматично: не змінюйте й не видаляйте їх. ' : ''}Властивості сторінки й файли змінює адміністратор вікі. Попередня версія зберігається.</p>
      <textarea id="ed-body" spellcheck="true"></textarea>
      <div class="ed-err" id="ed-err"></div>
      <div class="ed-act"><span class="muted">${esc(this.me.name || this.me.email)} · <a href="#" id="ed-out">вийти</a></span><span class="sp"></span><button value="cancel" formnovalidate>Скасувати</button><button id="ed-save" class="pri" value="ok">Зберегти</button></div></form>`);
    const ta = $('#ed-body', d); ta.value = note.body;
    $('#ed-out', d).addEventListener('click', async e => { e.preventDefault(); await this.api('logout', { method: 'POST' }).catch(() => {}); this.me = null; d.close(); this.button(); });
    $('#ed-save', d).addEventListener('click', async e => {
      e.preventDefault(); const btn = e.currentTarget; btn.disabled = true; btn.textContent = 'Збереження…';
      try {
        const r = await this.api('note', { method: 'PUT', body: JSON.stringify({ id: note.id, body: ta.value, sha: note.sha }) });
        d.close();
        if (r.changed) this.waitRebuild(); else this.toast('Змін немає');
      } catch (err) { $('#ed-err', d).textContent = err.message; btn.disabled = false; btn.textContent = 'Зберегти'; if (err.status === 401) { this.me = null; this.button(); } }
    });
  },
  toast(msg) { let t = $('#ed-toast'); if (!t) { t = document.createElement('div'); t.id = 'ed-toast'; document.body.appendChild(t); } t.textContent = msg; t.hidden = false; clearTimeout(this._t); this._t = setTimeout(() => { t.hidden = true; }, 6000); },
  async waitRebuild() {
    this.toast('Збережено. Вікі перезбирається — сторінка оновиться сама (до хвилини).');
    const tag = async () => { try { const r = await fetch('index.html', { method: 'HEAD', cache: 'no-store' }); return r.headers.get('etag') || r.headers.get('last-modified'); } catch (e) { return null; } };
    const was = await tag();
    for (let i = 0; i < 40; i++) { await new Promise(r => setTimeout(r, 3000)); const now = await tag(); if (now && now !== was) { location.reload(); return; } }
    this.toast('Збережено. Оновіть сторінку трохи згодом.');
  },
};

function init(){
  $('#brand-dark').src = W.img.long_light; $('#brand-light').src = W.img.long_dark;
  window.addEventListener('resize', () => { const d = $('details.props-wrap'); if (d && innerWidth > 820) d.open = true; });
  $('#gbrand-dark').src = W.img.long_light; $('#gbrand-light').src = W.img.long_dark;
  buildTree();
  buildFooter();
  $$('#side-badge [data-count]').forEach(countUp);
  $('#q').addEventListener('input', e => search(e.target.value));
  $('#q').addEventListener('keydown', e => {
    const rs = $$('#results .r'); if (!rs.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); rs[sel].classList.remove('sel'); sel = (sel + (e.key === 'ArrowDown' ? 1 : rs.length - 1)) % rs.length; rs[sel].classList.add('sel'); rs[sel].scrollIntoView({block: 'nearest'}); }
    if (e.key === 'Enter') { e.preventDefault(); openFromSearch(rs[sel].dataset.id); }
    if (e.key === 'Escape') { e.target.value = ''; search(''); }
  });
  $$('[data-act]').forEach(b => b.addEventListener('click', () => {
    const a = b.dataset.act;
    if (a === 'home') location.hash = '#/' + encodeURIComponent(W.home);
    if (a === 'graph') globalGraph.isOpen ? globalGraph.close() : globalGraph.open();
    if (a === 'theme') toggleTheme();
    if (a === 'search') { $('#app').classList.add('show-left'); setTimeout(() => $('#q').focus(), 50); }
    if (a === 'left') $('#app').classList.toggle('show-left');
    if (a === 'right') $('#app').classList.toggle('show-right');
    if (a === 'back') history.back();
    if (a === 'fwd') history.forward();
    if (a === 'gclose') globalGraph.close();
    if (a === 'gfit') { globalGraph.g.fit(); globalGraph.g.draw(); }
    if (a === 'lfit') { localGraph.g.fit(); localGraph.g.draw(); }
    if (a === 'lopen') globalGraph.open();
  }));
  $('#scrim').addEventListener('click', closeDrawers);
  $('#gdocs').addEventListener('change', e => { const g = globalGraph.g; g.showDocs = e.target.checked; store.set('ppos-gdocs', g.showDocs ? '1' : '0'); g.fit(); g.reheat(.2); g.draw(); });
  $('#grefs').addEventListener('change', e => { globalGraph.g.showRefs = e.target.checked; globalGraph.g.draw(); });
  $('#glabels').addEventListener('change', e => { globalGraph.g.labels = e.target.checked; globalGraph.g.draw(); });
  document.addEventListener('keydown', e => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && (e.key === 'k' || e.key === 'K' || e.key === 'л' || e.key === 'Л')) { e.preventDefault(); $('#app').classList.add('show-left'); $('#q').focus(); $('#q').select(); }
    if (mod && (e.key === 'g' || e.key === 'G' || e.key === 'п' || e.key === 'П')) { e.preventDefault(); globalGraph.isOpen ? globalGraph.close() : globalGraph.open(); }
    if (e.key === 'Escape') { if (globalGraph.isOpen) globalGraph.close(); hidePop(true); closeDrawers(); }
  });
  matchMedia('(prefers-color-scheme: dark)').addEventListener && matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { syncEmblems(); Graphs.forEach(g => g.draw()); });
  initPop();
  if (Object.keys(EMB_TO_DARK).length) new MutationObserver(syncEmblems).observe(document.body, {childList: true, subtree: true});
  window.addEventListener('hashchange', route);
  window.addEventListener('hashchange', () => Editor.on && Editor.button());
  route();
  Editor.probe();
  document.fonts && document.fonts.ready.then(() => Graphs.forEach(g => g.draw()));
}
init();
})();
