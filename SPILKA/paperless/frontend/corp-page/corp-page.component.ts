/*
 * SPILKA · ППОС ОНЕУ — сторінки «Бланки», «Журнали», «Інструкція», «Основні документи», «ШІ-діловод»,
 * «Реєстр членів», «Права доступу», «Налаштування ППОС».
 * Компонент лише монтує інтерфейс зі static/corp/corp.js (window.PposCorp) у межах
 * стандартного каркаса Paperless-ngx (бічне меню, пошук, сповіщення).
 */
import {
  Component,
  ElementRef,
  OnDestroy,
  OnInit,
  inject,
  signal,
  viewChild,
} from '@angular/core'
import { ActivatedRoute, Router } from '@angular/router'
import { Subscription, combineLatest } from 'rxjs'
import { PageHeaderComponent } from '../common/page-header/page-header.component'

interface CorpPage {
  title: string
  sub: string
}

const PAGES: Record<string, CorpPage> = {
  blanky: {
    title: 'Бланки',
    sub: 'Автозаповнення, додатки, підписання й архів документів ППОС ОНЕУ',
  },
  zhurnaly: {
    title: 'Журнали',
    sub: 'Журнали реєстрації вхідних, вихідних і внутрішніх документів — веде ШІ-діловод, редагує профком',
  },
  instruktsiia: {
    title: 'Інструкція',
    sub: 'Інструкція з діловодства ППОС ОНЕУ — чинна редакція',
  },
  osnovni: {
    title: 'Основні документи',
    sub: 'Статут, Положення, Інструкція з діловодства — чинні редакції та ті, що втратили чинність',
  },
  pomichnyk: {
    title: 'ШІ-діловод',
    sub: 'Діловодство з ШІ: довідка за Інструкцією, бланки для подій, рішення й відомості про ППОС ОНЕУ',
  },
  reiestr: {
    title: 'Реєстр членів',
    sub: 'Члени Профспілки (дані зашифровано), заяви з архіву, імпорт архіву — Голова і профком',
  },
  prava: {
    title: 'Права доступу',
    sub: 'Динамічні права в SPILKA, VNESOK, Strike, вікі й Телеграм-боті: передати або надати іншій особі',
  },
  nalashtuvannia: {
    title: 'Налаштування ППОС',
    sub: 'Посадові особи, підрозділи, пошта, номенклатура — керує Голова',
  },
}

declare global {
  interface Window {
    PposCorp?: {
      mount: (el: HTMLElement, page: string, params: Record<string, string>) => Promise<void>
      unmount: () => void
    }
  }
}

@Component({
  selector: 'pngx-corp-page',
  template: `<pngx-page-header [title]="title()" [subTitle]="sub()"></pngx-page-header>
    <div #host class="corp-host"></div>`,
  imports: [PageHeaderComponent],
})
export class CorpPageComponent implements OnInit, OnDestroy {
  private readonly route = inject(ActivatedRoute)
  private readonly router = inject(Router)
  private readonly host = viewChild<ElementRef<HTMLElement>>('host')
  readonly title = signal('')
  readonly sub = signal('')
  private sub$: Subscription
  private seq = 0
  private readonly navListener = (e: Event) => {
    const path = (e as CustomEvent<string>).detail
    if (typeof path === 'string') {
      e.preventDefault()
      this.router.navigateByUrl('/' + path.replace(/^\/+/, ''))
    }
  }

  ngOnInit(): void {
    document.addEventListener('ppos-corp-navigate', this.navListener)
    this.sub$ = combineLatest([
      this.route.paramMap,
      this.route.queryParamMap,
    ]).subscribe(([p, q]) => {
      const page = p.get('page') || 'blanky'
      const meta = PAGES[page] || { title: 'SPILKA', sub: '' }
      this.title.set(meta.title)
      this.sub.set(meta.sub)
      const params: Record<string, string> = {}
      q.keys.forEach((k) => (params[k] = q.get(k)))
      this.mount(page, params)
    })
  }

  private mount(page: string, params: Record<string, string>) {
    const my = ++this.seq
    const tryMount = (attempt: number) => {
      if (my !== this.seq) return
      const el = this.host()?.nativeElement
      if (window.PposCorp && el) {
        window.PposCorp.mount(el, page, params)
      } else if (attempt < 100) {
        setTimeout(() => tryMount(attempt + 1), 100)
      } else if (el) {
        el.innerHTML =
          '<div class="alert alert-danger">Не завантажився інтерфейс SPILKA (static/corp/corp.js). Оновіть сторінку або перевірте збірку.</div>'
      }
    }
    setTimeout(() => tryMount(0))
  }

  ngOnDestroy(): void {
    this.sub$?.unsubscribe()
    document.removeEventListener('ppos-corp-navigate', this.navListener)
    this.seq++
    window.PposCorp?.unmount()
  }
}
