"""Локальний перегляд інтерфейсу без Firefly III (для розробки і перевірки).

Запуск:  CORP_DATA_DIR=/tmp/corp FIREFLY_INTERNAL_URL=fake CORP_ENGINE_SECRET=dev \
         python -m tools.dev_preview --static ../firefly/overlay/public --assets /path/to/bootstrap
Відкрийте http://127.0.0.1:8099/corp/dashboards

З --layout firefly сторінка повторює розмітку лейауту Firefly III v3 (AdminLTE 4); у --assets тоді
має лежати скомпільований app.css Firefly (resources/assets/v3/sass/app.scss) з теками fonts/ і files/.
Параметр ?fonts=0 вимикає шрифти й оформлення VNESOK (для порівняння зі стандартним виглядом), ?theme=dark — темна тема.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from corp import api as engine_api
from corp import config

PAGE = """<!doctype html><html lang="uk" data-bs-theme="light"><head><meta charset="utf-8"><base href="/">
<title>{title} · Firefly III</title><meta name="csrf-token" content="dev">
<link rel="stylesheet" href="assets/bootstrap.min.css"><link rel="stylesheet" href="assets/bootstrap-icons.min.css">
<style>body{{background:var(--bs-tertiary-bg)}} .app{{display:flex;min-height:100vh}} aside{{width:230px;background:var(--bs-secondary-bg);padding:1rem;font-size:.9rem}}
aside a{{display:block;padding:.3rem .5rem;color:var(--bs-body-color);text-decoration:none;border-radius:.3rem}} aside a.active{{background:var(--bs-primary);color:#fff}} main{{flex:1;padding:1rem 1.5rem;min-width:0}}</style></head>
<body><div class="app"><aside><div class="fw-bold mb-3">Firefly III</div>
<div class="text-uppercase small text-muted mt-3 mb-1">Аналітика</div>
<a href="corp/dashboards" class="{a_dashboards}"><i class="bi bi-graph-up-arrow"></i> Дашборди</a><a href="corp/analytics" class="{a_analytics}"><i class="bi bi-robot"></i> ШІ-аналітика</a>
<div class="text-uppercase small text-muted mt-3 mb-1">Облік</div><a href="corp/inventory" class="{a_inventory}"><i class="bi bi-box-seam"></i> Інвентар</a>
<a href="corp/reporting" class="{a_reporting}"><i class="bi bi-file-earmark-text"></i> Звітність</a>
<div class="text-uppercase small text-muted mt-3 mb-1">Ризик-аналітика</div><a href="corp/risks" class="{a_risks}"><i class="bi bi-shield-exclamation"></i> Реєстр</a><a href="corp/matrix" class="{a_matrix}"><i class="bi bi-grid-3x3-gap"></i> Матриця</a>
<div class="text-uppercase small text-muted mt-3 mb-1">Інше</div><a href="corp/settings" class="{a_settings}"><i class="bi bi-sliders"></i> Налаштування ППОС</a><a><i class="bi bi-person text-danger"></i> Вийти</a></aside>
<main><h3 class="mb-3"><i class="bi {icon}"></i> {title} <small class="text-muted fs-6">{sub}</small></h3>
<link rel="stylesheet" href="corp/corp.css"><div id="corp-app" data-page="{page}" data-api="/corp/api" data-base="/" data-role="{role}" data-user="{email}" data-csrf="dev"></div></main></div>
<script src="corp/lib/chart.umd.min.js"></script><script src="corp/corp.js"></script></body></html>"""

NAV = (("Аналітика", (("dashboards", "bi-graph-up-arrow", "Дашборди"), ("analytics", "bi-robot", "ШІ-аналітика"))),
       ("Ризик-аналітика", (("risks", "bi-shield-exclamation", "Реєстр"), ("matrix", "bi-grid-3x3-gap", "Матриця"))),
       ("Облік", (("inventory", "bi-box-seam", "Інвентар"), ("reporting", "bi-file-earmark-text", "Звітність"))),
       ("Інше", (("settings", "bi-sliders", "Налаштування ППОС"), ("", "bi-person text-danger", "Вийти"))))

PAGE_FF = """<!doctype html><html lang="uk" data-bs-theme="{theme}"><head><meta charset="utf-8"><base href="/">
<title>{title} · VNESOK</title><meta name="csrf-token" content="dev">
<link rel="stylesheet" href="assets/app.css">{fonts}</head>
<body class="layout-fixed sidebar-mini sidebar-expand-lg sidebar-without-hover bg-body-tertiary"><div class="app-wrapper compact-mode">
<nav class="app-header navbar navbar-expand bg-body"><div class="container-fluid"><ul class="navbar-nav"><li class="nav-item"><a class="nav-link" href="#"><i class="bi bi-list"></i></a></li></ul>
<ul class="navbar-nav ms-auto"><li class="nav-item"><a class="nav-link" href="#"><i class="bi bi-circle-half"></i></a></li><li class="nav-item"><a class="nav-link" href="#" title="{email}"><i class="bi bi-person"></i></a></li></ul></div></nav>
<aside class="app-sidebar bg-body-secondary shadow"><div class="sidebar-brand"><a href="corp/dashboards" class="brand-link"><img src="corp/theme/vnesok-logo-on-light.png" alt="VNESOK" class="brand-image vnesok-logo vnesok-logo--on-light"><img src="corp/theme/vnesok-logo-on-dark.png" alt="VNESOK" class="brand-image vnesok-logo vnesok-logo--on-dark"><span class="brand-text">VNESOK</span></a></div>
<div class="sidebar-wrapper"><nav class="mt-2"><ul class="nav sidebar-menu flex-column" role="navigation">
<li class="nav-item search-xl"><form class="pb-2"><div class="input-group mb-2"><input type="text" class="form-control" placeholder="Пошук…"><button type="button" class="btn btn-outline-secondary"><span class="bi bi-search"></span></button></div></form></li>
{nav}</ul></nav></div></aside>
<main class="app-main"><div class="app-content-header"><div class="container-fluid"><div class="row"><div class="col-sm-6"><h3 class="mb-0"><em class="bi {icon}"></em> {title} <small class="text-xs text-muted">{sub}</small></h3></div>
<div class="col-sm-6"><ol class="breadcrumb float-sm-end"><li class="breadcrumb-item"><a href="corp/dashboards">VNESOK</a></li><li class="breadcrumb-item">{section}</li><li class="breadcrumb-item active">{title}</li></ol></div></div></div></div>
<div class="app-content"><div class="container-fluid"><link rel="stylesheet" href="corp/corp.css"><div id="corp-app" data-page="{page}" data-api="/corp/api" data-base="/" data-role="{role}" data-user="{email}" data-csrf="dev"></div></div></div></main>
<footer class="app-footer"><div class="float-end d-none d-sm-inline">v6.7.9</div><span>Firefly III &copy; James Cole, AGPL-3.0-or-later.</span></footer></div>
<script src="corp/lib/chart.umd.min.js"></script><script src="corp/corp.js"></script></body></html>"""

FONTS_LINK = """<link rel="preload" href="corp/fonts/Cuprum-VF.woff2" as="font" type="font/woff2" crossorigin><link rel="stylesheet" href="corp/fonts/ppos-fonts.css"><link rel="stylesheet" href="corp/theme/vnesok.css">"""

PAGES = {"dashboards": ("Дашборди", "bi-graph-up-arrow", "Потік доходів і витрат ППОС ОНЕУ"),
         "analytics": ("ШІ-аналітика", "bi-robot", "Фінансовий стан, формули та висновки"),
         "inventory": ("Інвентар", "bi-box-seam", "Журнал обліку інвентаря"),
         "reporting": ("Звітність", "bi-file-earmark-text", "Звіт, Кошторис, квартальні документи, підписання, архів"),
         "risks": ("Реєстр ризиків", "bi-shield-exclamation", "Носії ризиків, комплаєнс-календар, методика"),
         "matrix": ("Матриця ризиків", "bi-grid-3x3-gap", "Ймовірність × вплив"),
         "settings": ("Налаштування ППОС", "bi-sliders", "Банки, правила категорій, підключення")}


def _nav(page: str) -> str:
    out = []
    for header, items in NAV:
        out.append(f'<li class="nav-header text-uppercase">{header}</li>')
        for key, icon, label in items:
            active = " active" if key == page else ""
            out.append(f'<li class="nav-item"><a href="corp/{key or page}" class="nav-link{active}"><em class="nav-icon bi {icon}"></em><p>{label}</p></a></li>')
    return "\n".join(out)


def build(static_dir: Path, assets_dir: Path, email: str, layout: str = "simple") -> FastAPI:
    dev = FastAPI()
    transport = httpx.ASGITransport(app=engine_api.app)

    @dev.get("/corp/{page}")
    def page(page: str, fonts: int = 1, theme: str = "light"):
        if page not in PAGES:
            from fastapi.responses import FileResponse
            return FileResponse(static_dir / "corp" / page)
        title, icon, sub = PAGES[page]
        role = "director" if email == config.settings.director_email else "viewer"
        if layout == "firefly":
            section = next(h for h, items in NAV if any(k == page for k, _, _ in items))
            return HTMLResponse(PAGE_FF.format(title=title, icon=icon, sub=sub, page=page, role=role, email=email, section=section,
                                               nav=_nav(page), fonts=FONTS_LINK if fonts else "",
                                               theme="dark" if theme == "dark" else "light"))
        act = {f"a_{k}": ("active" if k == page else "") for k in PAGES}
        return HTMLResponse(PAGE.format(title=title, icon=icon, sub=sub, page=page, role=role, email=email, **act))

    @dev.api_route("/corp/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request):
        headers = {"X-Corp-Secret": config.settings.engine_secret, "X-Corp-User-Email": email}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        async with httpx.AsyncClient(transport=transport, base_url="http://engine", timeout=300) as c:
            r = await c.request(request.method, f"/api/{path}", params=request.query_params, content=await request.body(), headers=headers)
        return Response(r.content, r.status_code, media_type=r.headers.get("content-type"),
                        headers={k: v for k, v in r.headers.items() if k.lower() == "content-disposition"})

    dev.mount("/corp", StaticFiles(directory=static_dir / "corp"), name="corp-static")
    dev.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    return dev


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", required=True)
    ap.add_argument("--assets", required=True)
    ap.add_argument("--email", default="comitee@pposoneu.org")
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--layout", choices=("simple", "firefly"), default="simple")
    a = ap.parse_args()
    engine_api._on_startup()
    uvicorn.run(build(Path(a.static), Path(a.assets), a.email, a.layout), host="127.0.0.1", port=a.port, log_level="warning")
