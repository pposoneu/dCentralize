#!/usr/bin/env node
/*
 * SPILKA · ППОС ОНЕУ — накладання змін на фронтенд Paperless-ngx (src-ui) перед `ng build`.
 *   node apply-overlay.mjs /шлях/до/paperless-ngx/src-ui
 * Кожна заміна перевіряється: якщо розмітку оригіналу змінено в новій версії Paperless-ngx,
 * збірка зупиняється з повідомленням «[corp-overlay] ПОМИЛКА», а не тихо пропускає крок.
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const UI = path.resolve(process.argv[2] || 'src-ui')
const P = (...p) => path.join(UI, ...p)

function fail(msg) {
  console.error(`[corp-overlay] ПОМИЛКА: ${msg}`)
  process.exit(1)
}
function edit(file, fn) {
  const f = P(file)
  if (!fs.existsSync(f)) fail(`немає файлу ${file}`)
  const before = fs.readFileSync(f, 'utf8')
  const after = fn(before)
  if (after === before && !before.includes('SPILKA')) fail(`файл ${file} не змінено`)
  fs.writeFileSync(f, after)
  console.log(`[corp-overlay] ${file}: OK`)
}
function replaceOnce(src, find, repl, what) {
  if (src.includes('SPILKA-overlay:' + what)) return src // уже застосовано
  const idx = typeof find === 'string' ? src.indexOf(find) : src.search(find)
  if (idx < 0) fail(`не знайдено місце для «${what}»`)
  return typeof find === 'string'
    ? src.slice(0, idx) + repl + src.slice(idx + find.length)
    : src.replace(find, repl)
}

// 1. Компонент сторінок SPILKA
const compDir = P('src/app/components/corp-page')
fs.mkdirSync(compDir, { recursive: true })
fs.copyFileSync(path.join(HERE, 'corp-page/corp-page.component.ts'), path.join(compDir, 'corp-page.component.ts'))
console.log('[corp-overlay] corp-page.component.ts: скопійовано')

// 2. Маршрут /corp/:page
edit('src/app/app-routing.module.ts', (s) => {
  if (!s.includes('CorpPageComponent')) {
    s = replaceOnce(s, "import { DashboardComponent }",
      "import { CorpPageComponent } from './components/corp-page/corp-page.component'\nimport { DashboardComponent }", 'import')
  }
  if (!s.includes("path: 'corp/:page'")) {
    const re = /children: \[(\s*)\{(\s*)path: 'dashboard'/
    if (!re.test(s)) fail('не знайдено дочірні маршрути каркаса (dashboard)')
    s = s.replace(re, (m, a, b) =>
      `children: [${a}// SPILKA-overlay:route${a}{${b}path: 'corp/:page',${b}component: CorpPageComponent,${b}data: { componentName: 'CorpPageComponent' },${a}},${a}{${b}path: 'dashboard'`)
  }
  return s
})

// 3. Іконки бічного меню
edit('src/app/components/common/bootstrap-icon/icons.ts', (s) => {
  const need = { journalText: 'journal-text', book: 'book', buildingGear: 'building-gear', pen: 'pen', patchCheck: 'patch-check', robot: 'robot', personVcard: 'person-vcard', fileEarmarkText: 'file-earmark-text', key: 'key' }
  for (const [key, file] of Object.entries(need)) {
    if (new RegExp(`^import ${key} from`, 'm').test(s)) continue
    s = `import ${key} from 'bootstrap-icons/icons/${file}.svg'\n` + s
    s = s.replace(/export const icons: Record<string, string> = \{\n/, (m) => `${m}  ${key},\n`)
  }
  if (!s.includes('SPILKA-overlay:icons')) s = '// SPILKA-overlay:icons\n' + s
  return s
})

// 4. Бічне меню: розділ «Діловодство», пункт «Налаштування ППОС», логотип SPILKA
edit('src/app/components/app-frame/app-frame.component.html', (s) => {
  // 4a. Логотип і назва
  s = s.replace(/<a class="navbar-brand d-flex align-items-center me-0 ps-md-3 py-0"[\s\S]*?<\/a>/, (m) => {
    if (m.includes('corp-brand')) return m
    return `<a class="navbar-brand corp-brand d-flex align-items-center me-0 ps-md-3 py-0"
    [ngClass]="{ 'slim': slimSidebarEnabled, '' : !slimSidebarEnabled }"
    routerLink="/dashboard"
    tourAnchor="tour.intro"><!-- SPILKA-overlay:brand -->
      <img class="corp-logo" src="static/corp/theme/spilka-logo.png" alt="" />
      <span class="brand-text" [class.d-md-none]="slimSidebarEnabled">SPILKA</span>
    </a>`
  })
  if (!s.includes('SPILKA-overlay:brand')) fail('не знайдено логотип у app-frame.component.html')

  // 4b. Бічне меню (порядок — рішення Голови від 03.12.2026):
  //     Головна · Основні документи · Документи · Реєстр членів
  //     Діловодство: Бланки · Журнали · ШІ-діловод · Інструкція з діловодства
  //     Основні документи: посилання на чинні редакції (динамічно)
  const li = (link, label, icon, guard = '') => `
            <li class="nav-item app-link"${guard}>
              <a class="nav-link" routerLink="${link}" routerLinkActive="active" (click)="closeMenu()"
                ngbPopover="${label}" [disablePopover]="!slimSidebarPopoversEnabled" placement="end"
                container="body" triggers="mouseenter:mouseleave" popoverClass="popover-slim">
                <pngx-bs-icon class="me-2" name="${icon}"></pngx-bs-icon><span class="nav-link-label">${label}</span>
              </a>
            </li>`
  // «Реєстр членів» і «Журнали» — Голові й профкому (гості не мають права додавати документи в архів)
  const STAFF = ' *pngxIfPermissions="{ action: PermissionAction.Add, type: PermissionType.Document }"'
  const navItems = `
        <!-- SPILKA-overlay:nav -->
        <div class="nav-group corp-nav mt-3 mb-1" *pngxIfPermissions="{ action: PermissionAction.View, type: PermissionType.Document }">
          <h6 class="sidebar-heading px-3 text-muted"><span>Діловодство</span></h6>
          <ul class="nav flex-column mb-2">${li('corp/blanky', 'Бланки', 'journal-text')}${li('corp/zhurnaly', 'Журнали', 'journals', STAFF)}${li('corp/pomichnyk', 'ШІ-діловод', 'robot')}${li('corp/instruktsiia', 'Інструкція з діловодства', 'book')}
          </ul>
        </div>
`
  const navItems2 = `
        <!-- SPILKA-overlay:maindocs -->
        <div class="nav-group corp-nav mt-3 mb-1" *pngxIfPermissions="{ action: PermissionAction.View, type: PermissionType.Document }">
          <h6 class="sidebar-heading px-3 text-muted"><span>Основні документи</span></h6>
          <ul class="nav flex-column mb-2">
            @for (d of corpMainDocs(); track d.id) {
            <li class="nav-item app-link">
              <a class="nav-link" [href]="'corp/api/maindocs/' + d.id + '/file?original=false&inline=true'" target="_blank" rel="noopener" (click)="closeMenu()"
                [ngbPopover]="d.short" [disablePopover]="!slimSidebarPopoversEnabled" placement="end"
                container="body" triggers="mouseenter:mouseleave" popoverClass="popover-slim">
                <pngx-bs-icon class="me-2" name="file-earmark-text"></pngx-bs-icon><span class="nav-link-label">{{ d.short }}</span>
              </a>
            </li>
            }
          </ul>
        </div>
`
  if (!s.includes('SPILKA-overlay:nav')) {
    // верхній список: «Основні документи» (реєстр редакцій) — під «Головною», «Реєстр членів» — під «Документами»
    const dash = s.indexOf('routerLink="dashboard" routerLinkActive="active"')
    const dashEnd = dash < 0 ? -1 : s.indexOf('</li>', dash)
    if (dashEnd < 0) fail('не знайдено пункт «Dashboard» у бічному меню')
    s = s.slice(0, dashEnd + 5) + `<!-- SPILKA-overlay:top -->${li('corp/osnovni', 'Основні документи', 'patch-check', ' *pngxIfPermissions="{ action: PermissionAction.View, type: PermissionType.Document }"')}` + s.slice(dashEnd + 5)
    const docIdx = s.indexOf('routerLink="documents" routerLinkActive="active"')
    if (docIdx < 0) fail('не знайдено пункт «Documents» у бічному меню')
    const docEnd = s.indexOf('</li>', docIdx)
    s = s.slice(0, docEnd + 5) + li('corp/reiestr', 'Реєстр членів', 'person-vcard', STAFF) + s.slice(docEnd + 5)
    const ulEnd = s.indexOf('</ul>', docEnd)
    if (ulEnd < 0) fail('не знайдено кінець списку «Documents»')
    s = s.slice(0, ulEnd + 5) + '\n' + navItems + navItems2 + s.slice(ulEnd + 5)
  }

  // 4c. «Адміністрування»: Налаштування ППОС (лише Голова) · Права доступу (усім: власник права може передати його)
  //     · Користувачі та групи · Налаштування інтерфейсу (колишні «Налаштування» Paperless-ngx) · Атрибути (з розділу
  //     «Керування», який прибрано: збережені подання, посилання для поширення, процеси, пошта, кошик) · Завдання · Логи
  if (!s.includes('SPILKA-overlay:admin')) {
    const take = (re, what) => {
      const m = s.match(re)
      if (!m) fail(`не знайдено ${what}`)
      s = s.replace(re, '')
      return m[0].trim()
    }
    let settingsLi = take(/\s*<li class="nav-item app-link" \*pngxIfPermissions="\{ action: PermissionAction\.Change, type: PermissionType\.UISettings \}"\s*tourAnchor="tour\.settings">[\s\S]*?<\/li>/, 'пункт «Settings»')
    const before = settingsLi
    settingsLi = settingsLi.replace('ngbPopover="Settings" i18n-ngbPopover', 'ngbPopover="Налаштування інтерфейсу"')
      .replace('<ng-container i18n>Settings</ng-container>', 'Налаштування інтерфейсу')
    if (settingsLi === before || settingsLi.includes('i18n>Settings')) fail('не вдалося перейменувати «Settings»')
    const usersLi = take(/\s*<li class="nav-item app-link" \*pngxIfPermissions="\{ action: PermissionAction\.View, type: PermissionType\.User \}">[\s\S]*?<\/li>/, 'пункт «Users & Groups»')
    // «Керування» прибирається, «Атрибути» з нього переходять сюди
    const man = s.indexOf('<span i18n>Manage</span>')
    if (man < 0) fail('не знайдено розділ «Manage»')
    const groupStart = s.lastIndexOf('<div class="nav-group', man)
    const groupEnd = s.indexOf('<div class="nav-group mt-auto mb-1">', man)
    const attrStart = s.indexOf('@if (canManageAttributes) {', man)
    const attrEnd = s.indexOf('<li class="nav-item app-link position-relative"', attrStart)
    if (groupStart < 0 || groupEnd < 0 || attrStart < 0 || attrEnd < 0 || attrEnd > groupEnd) fail('не вдалося розібрати розділ «Manage»')
    const attrs = s.slice(attrStart, attrEnd).trim()
    s = s.slice(0, groupStart) + '<!-- SPILKA-overlay:manage -->\n        ' + s.slice(groupEnd)
    const adm = s.indexOf('<span i18n>Administration</span>')
    if (adm < 0) fail('не знайдено розділ «Administration»')
    const ul = s.indexOf('<ul class="nav flex-column mb-2">', adm)
    if (ul < 0) fail('не знайдено список «Administration»')
    const at = ul + '<ul class="nav flex-column mb-2">'.length
    s = s.slice(0, at) + `
            <!-- SPILKA-overlay:admin -->
            @if (permissionsService.isSuperUser()) {${li('corp/nalashtuvannia', 'Налаштування ППОС', 'building-gear')}
            }${li('corp/prava', 'Права доступу', 'key')}
            ${usersLi}
            ${settingsLi}
            ${attrs}` + s.slice(at)
  }
  return s
})

// 4e. Бічне меню: список чинних основних документів (розділ «Основні документи»)
edit('src/app/components/app-frame/app-frame.component.ts', (s) => {
  if (s.includes('corpMainDocs')) return s
  s = replaceOnce(s, 'readonly HideableSidebarItemID = HideableSidebarItemID',
    "readonly HideableSidebarItemID = HideableSidebarItemID\n  readonly corpMainDocs = signal<{ id: number; kind: string; short: string }[]>([])", 'corpMainDocs')
  s = replaceOnce(s, '  ngOnInit(): void {\n',
    "  ngOnInit(): void {\n    fetch(new URL('corp/api/maindocs/links', document.baseURI).toString(), { credentials: 'same-origin' })\n      .then((r) => (r.ok ? r.json() : []))\n      .then((d) => this.corpMainDocs.set(Array.isArray(d) ? d : []))\n      .catch(() => this.corpMainDocs.set([]))\n", 'ngOnInit')
  return s
})
edit('src/app/app.component.ts', (s) =>
  s.replace(/\n      \{\n        anchorId: 'tour\.(mail|workflows)',[\s\S]*?\n      \},/g, ''))

// 4f. «Налаштування» Paperless-ngx — лише те, що діє в SPILKA (03.12.2026):
//     без тура Paperless, кнопки Django Admin, перевірки оновлень на GitHub (версії закріплені), налаштувань збережених
//     подань (розділ прибрано з меню) і вкладки «Дозволи за замовчуванням» (доступ до документів веде SPILKA — corp/access.py,
//     ручні дозволи тут розходилися б із рівнями доступу)
edit('src/app/components/admin/settings/settings.component.html', (s) => {
  if (s.includes('SPILKA-overlay:settings')) return s
  const cut = (re, what) => { if (!re.test(s)) fail(`«Налаштування»: не знайдено ${what}`); s = s.replace(re, '') }
  cut(/\s*<button class="btn btn-sm btn-outline-primary" \(click\)="tourService\.start\(\)">[\s\S]*?<\/button>/, 'кнопку тура')
  cut(/\s*@if \(permissionsService\.isAdmin\(\)\) \{\s*<a class="btn btn-sm btn-primary" href="admin\/"[\s\S]*?<\/a>\s*\}/, 'Django Admin')
  cut(/\s*<h5 class="mt-3 mt-md-0" id="update-checking" i18n>Update checking<\/h5>[\s\S]*?(?=\s*<h5 class="mt-3" i18n>Saved Views<\/h5>)/, 'перевірку оновлень')
  cut(/\s*<h5 class="mt-3" i18n>Saved Views<\/h5>\s*<div class="row">[\s\S]*?<\/div>\s*<\/div>/, 'збережені подання')
  cut(/\s*<li \[ngbNavItem\]="SettingsNavIDs\.Permissions">[\s\S]*?<\/li>(?=\s*<li \[ngbNavItem\]="SettingsNavIDs\.Notifications">)/, 'вкладку дозволів')
  if (!/title="Settings"\s*i18n-title/.test(s)) fail('«Налаштування»: не знайдено заголовок сторінки')
  s = s.replace(/title="Settings"\s*i18n-title/, 'title="Налаштування інтерфейсу"')
  return '<!-- SPILKA-overlay:settings -->\n' + s
})

// 4g. Бічне меню й меню користувача: без «Configuration» (налаштування OCR тощо задає .env SPILKA), без посилань на
//     документацію Paperless-ngx і перевірки оновлень; номер версії веде на вихідний код запущеної версії (/source/, AGPL)
edit('src/app/components/app-frame/app-frame.component.html', (s) => {
  if (s.includes('SPILKA-overlay:frame-clean')) return s
  const cut = (re, what, repl = '') => { if (!re.test(s)) fail(`меню: не знайдено ${what}`); s = s.replace(re, repl) }
  cut(/\s*<li class="nav-item app-link" \*pngxIfPermissions="\{ action: PermissionAction\.Change, type: PermissionType\.AppConfig \}">[\s\S]*?<\/li>/, 'Configuration')
  cut(/\s*<div class="dropdown-divider"><\/div>\s*<a ngbDropdownItem class="nav-link" target="_blank" rel="noopener noreferrer"\s*href="https:\/\/docs\.paperless-ngx\.com">[\s\S]*?<\/a>/, 'Documentation у меню користувача')
  // пункт «Documentation» лишається прихованим (на нього спирається тур Paperless-ngx)
  cut(/<li class="nav-item mt-2 position-relative" \[class\.d-none\]="settingsService\.sidebarItemIsHidden\(HideableSidebarItemID\.Documentation\) && !settingsService\.organizingSidebarItems\(\)" tourAnchor="tour\.outro">/,
    'Documentation', '<li class="nav-item mt-2 position-relative d-none" tourAnchor="tour.outro">')
  cut(/href="https:\/\/github\.com\/paperless-ngx\/paperless-ngx" ngbPopover="GitHub" i18n-ngbPopover/, 'посилання на GitHub',
    'href="source/" ngbPopover="Вихідний код (AGPL)"')
  cut(/\s*@if \(!settingsService\.updateCheckingIsSet \|\| appRemoteVersion\(\)\) \{\s*<div class="version-check[\s\S]*?\n {16}\}\n/, 'перевірку оновлень', '\n')
  return s.replace('<!-- SPILKA-overlay:brand -->', '<!-- SPILKA-overlay:brand --><!-- SPILKA-overlay:frame-clean -->')
})

// 5. Назва застосунку за замовчуванням
for (const env of ['src/environments/environment.prod.ts', 'src/environments/environment.ts']) {
  edit(env, (s) => s.replace(/export const DEFAULT_APP_TITLE = '[^']*'/, "export const DEFAULT_APP_TITLE = 'SPILKA'"))
  if (!fs.readFileSync(P(env), 'utf8').includes("DEFAULT_APP_TITLE = 'SPILKA'")) fail(`назву не змінено в ${env}`)
}

// 6. Іконки застосунку (PWA) і маніфест
for (const f of ['apple-touch-icon.png', 'icon-192.png', 'icon-512.png', 'icon-512-maskable.png']) {
  fs.copyFileSync(path.join(HERE, 'icons', f), P('src', f))
}
edit('src/manifest.webmanifest', (s) => {
  const m = JSON.parse(s)
  m.name = 'SPILKA · ППОС ОНЕУ'
  m.short_name = 'SPILKA'
  m.description = 'Діловодство Первинної профспілкової організації студентів ОНЕУ'
  return JSON.stringify(m, null, 2) + '\n'
})

// 7. Український переклад: рядки, яких бракує в офіційному перекладі Paperless-ngx (позначені needs-translation)
{
  const xlf = P('src/locale/messages.uk_UA.xlf')
  if (!fs.existsSync(xlf)) fail('немає src/locale/messages.uk_UA.xlf')
  let s = fs.readFileSync(xlf, 'utf8')
  const rows = fs.readFileSync(path.join(HERE, 'i18n/messages_uk_UA.tsv'), 'utf8').split('\n').filter(Boolean)
  let done = 0, skipped = 0
  for (const row of rows) {
    const tab = row.indexOf('\t')
    const id = row.slice(0, tab)
    const text = row.slice(tab + 1)
    const re = new RegExp(`(<trans-unit id="${id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}"[^>]*>\\s*<source>)([\\s\\S]*?)(</source>)([\\s\\S]*?)(</trans-unit>)`)
    const m = s.match(re)
    if (!m) { skipped++; continue } // рядок прибрано в новій версії Paperless-ngx
    const tags = m[2].match(/<x [^>]*\/>/g) || []
    let bad = false
    const target = text.replace(/⟦(\d+)⟧/g, (_, n) => { if (!tags[+n]) bad = true; return tags[+n] || '' })
    if (bad) { skipped++; continue } // змінилися заповнювачі — залишаємо офіційний текст
    let rest = m[4]
    const t = `<target state="translated">${target}</target>`
    rest = /<target[^>]*>[\s\S]*?<\/target>/.test(rest) ? rest.replace(/<target[^>]*>[\s\S]*?<\/target>/, () => t) : `\n        ${t}` + rest
    s = s.replace(re, () => m[1] + m[2] + m[3] + rest + m[5])
    done++
  }
  fs.writeFileSync(xlf, s)
  const left = (s.match(/state="needs-translation"/g) || []).length
  console.log(`[corp-overlay] messages.uk_UA.xlf: перекладено ${done}, пропущено ${skipped}, без перекладу лишилось ${left}`)
}

console.log('[corp-overlay] фронтенд підготовлено')
