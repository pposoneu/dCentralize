<?php

/*
 * Встановлення оверлею ППОС ОНЕУ в образ Firefly III (виконується під час docker build).
 * Ідемпотентно: повторний запуск нічого не дублює. Якщо структура Firefly III змінилася
 * і місце вставки не знайдено — збірка образу зупиняється з помилкою.
 */

declare(strict_types=1);

$root = $argv[1] ?? '/var/www/html';

function fail(string $msg): never
{
    fwrite(STDERR, "[corp-overlay] ПОМИЛКА: {$msg}\n");
    exit(1);
}

function patch(string $file, string $marker, callable $fn): void
{
    if (!is_file($file)) {
        fail("файл не знайдено: {$file}");
    }
    $src = (string) file_get_contents($file);
    if (str_contains($src, $marker)) {
        echo "[corp-overlay] вже застосовано: {$file}\n";

        return;
    }
    $new = $fn($src);
    if ($new === $src) {
        fail("не вдалося змінити {$file}");
    }
    file_put_contents($file, $new);
    echo "[corp-overlay] змінено: {$file}\n";
}

// 1) Реєстрація сервіс-провайдера (явне підключення файлів — незалежно від автозавантажувача Composer)
patch("{$root}/bootstrap/providers.php", 'CorpServiceProvider', static function (string $src): string {
    $require = "require_once __DIR__.'/../app/Corp/CorpServiceProvider.php';\n"
             . "require_once __DIR__.'/../app/Corp/Http/CorpController.php';\n";
    $src = preg_replace('/^(declare\(strict_types=1\);\s*)$/m', "$1\n" . $require, $src, 1, $n);
    if (1 !== $n) {
        fail('у bootstrap/providers.php немає declare(strict_types=1)');
    }
    $pos = strrpos($src, '];');
    if (false === $pos) {
        fail('у bootstrap/providers.php не знайдено кінець масиву провайдерів');
    }

    return substr($src, 0, $pos) . "    \\FireflyIII\\Corp\\CorpServiceProvider::class,\n" . substr($src, $pos);
});

// 2) Бічне меню ППОС ОНЕУ:
//    АНАЛІТИКА (Дашборди, ШІ-аналітика) → РИЗИК-АНАЛІТИКА (Реєстр, Матриця)
//    → ОБЛІК (Інвентар, Звітність) → ІНШЕ (Налаштування ППОС, Вийти).
//    Розділи «Фінансовий контроль» і «Організація», пункти «Транзакції» й «Автоматизація» та стандартні пункти
//    «Іншого» прибрано з меню (самі сторінки Firefly III лишаються доступними за прямими адресами).
function corp_item(string $route, string $icon, string $label): string
{
    return <<<BLADE
    <li class="nav-item">
        <a href="{{ route('{$route}') }}" class="nav-link {{ \FireflyIII\Support\Blade\Navigation::menuItemActive('{$route}') }}">
            <em class="nav-icon bi {$icon}"></em>
            <p>{$label}</p>
        </a>
    </li>

BLADE;
}

patch("{$root}/resources/views/components/layout/sidebar.blade.php", 'corp-overlay', static function (string $src): string {
    $header = static fn (string $key): string => "<li class=\"nav-header text-uppercase\">{{ __('firefly.{$key}') }}</li>";
    $lineStart = static function (string $needle) use ($src): int {
        $pos = strpos($src, $needle);
        if (false === $pos) {
            fail("у sidebar.blade.php не знайдено: {$needle}");
        }

        return (int) strrpos(substr($src, 0, $pos), "\n") + 1;
    };

    // пункт «Головна» прибирається повністю
    $home = strpos($src, "route('index')");
    if (false === $home) {
        fail("у sidebar.blade.php не знайдено пункт route('index')");
    }
    $homeStart = strrpos(substr($src, 0, $home), '<li');
    if (false === $homeStart) {
        fail('у sidebar.blade.php не знайдено початок пункту «Головна»');
    }
    $homeStart = (int) strrpos(substr($src, 0, $homeStart), "\n") + 1;
    $homeEnd = strpos($src, '</li>', $home);
    $homeEnd = false === $homeEnd ? false : strpos($src, "\n", $homeEnd);
    if (false === $homeEnd) {
        fail('у sidebar.blade.php не знайдено кінець пункту «Головна»');
    }
    $homeEnd++;

    $financial    = $lineStart($header('financial_control'));
    $accounting   = $lineStart($header('accounting'));
    $organization = $lineStart($header('organization'));
    $others       = $lineStart($header('others'));
    $logout       = $lineStart("@if('web' === \$authGuard)");
    $order        = [$homeEnd, $financial, $accounting, $organization, $others, $logout];
    $sorted       = $order;
    sort($sorted);
    if ($order !== $sorted) {
        fail('порядок розділів у sidebar.blade.php не відповідає очікуваному (Firefly III оновлено?)');
    }

    $analytics = "    {{-- corp-overlay: меню ППОС ОНЕУ --}}\n"
               . "    <li class=\"nav-header text-uppercase\">Аналітика</li>\n"
               . corp_item('corp.dashboards', 'bi-graph-up-arrow', 'Дашборди')
               . corp_item('corp.analytics', 'bi-robot', 'ШІ-аналітика')
               . "    <li class=\"nav-header text-uppercase\">Ризик-аналітика</li>\n"
               . corp_item('corp.risks', 'bi-shield-exclamation', 'Реєстр')
               . corp_item('corp.matrix', 'bi-grid-3x3-gap', 'Матриця');
    $accountingBlock = '    ' . $header('accounting') . "\n"
                     . corp_item('corp.inventory', 'bi-box-seam', 'Інвентар')
                     . corp_item('corp.reporting', 'bi-file-earmark-text', 'Звітність');
    $other     = '    ' . $header('others') . "\n"
               . corp_item('corp.settings', 'bi-sliders', 'Налаштування ППОС');

    return substr($src, 0, $homeStart) . $analytics . $accountingBlock . $other . substr($src, $logout);
});

// 2a) Сторінки «Головна» немає: після входу й за адресою «/» — «Дашборди»
patch("{$root}/app/Http/Controllers/HomeController.php", 'corp-overlay', static function (string $src): string {
    $find = "        // ignore v2.\n        return \$this->indexV1(\$repository);";
    if (!str_contains($src, $find)) {
        fail('у HomeController.php не знайдено перехід на головну сторінку (Firefly III оновлено?)');
    }

    return str_replace($find, "        // corp-overlay: «Головна» прибрано\n        return redirect(route('corp.dashboards'));", $src);
});

// 3) Оформлення VNESOK — у всіх лейаутах v3 (робочі сторінки, вхід, службові):
//    шрифти ППОС ОНЕУ (Cuprum + Le Murmure), прямі кути, темніший фон.
$ver = static function (string $file): string {
    if (!is_file($file)) {
        fail("не знайдено {$file}");
    }

    return substr(md5((string) file_get_contents($file)), 0, 10);
};
$fontsVer  = $ver("{$root}/public/corp/fonts/ppos-fonts.css");
$themeVer  = $ver("{$root}/public/corp/theme/vnesok.css");
$fontsLink = "\n    {{-- ppos-fonts: шрифти ППОС ОНЕУ й оформлення VNESOK --}}\n"
           . "    <link rel=\"preload\" href=\"{{ asset('corp/fonts/Cuprum-VF.woff2') }}\" as=\"font\" type=\"font/woff2\" crossorigin>\n"
           . "    <link rel=\"stylesheet\" href=\"{{ asset('corp/fonts/ppos-fonts.css') }}?v={$fontsVer}\">\n"
           . "    <link rel=\"stylesheet\" href=\"{{ asset('corp/theme/vnesok.css') }}?v={$themeVer}\">\n";
foreach (['session' => true, 'auth' => true, 'blank' => false, 'flush' => false] as $layout => $required) {
    $file = "{$root}/resources/views/layout/v3/{$layout}.blade.php";
    if (!$required && !is_file($file)) {
        echo "[corp-overlay] пропущено (немає файлу): {$file}\n";
        continue;
    }
    patch($file, 'ppos-fonts', static function (string $src) use ($fontsLink, $file): string {
        $vite = "@vite(['sass/app.scss'])";
        $pos  = strpos($src, $vite);
        if (false === $pos) {
            fail("у {$file} не знайдено {$vite}");
        }
        $pos += strlen($vite);

        return substr($src, 0, $pos) . $fontsLink . substr($src, $pos);
    });
}

// 4) Логотип і назва VNESOK у лівому верхньому куті (замість «Firefly III» і логотипа Firefly).
patch("{$root}/resources/views/layout/v3/session.blade.php", 'vnesok-logo', static function (string $src) use ($ver, $root): string {
    $vLight = $ver("{$root}/public/corp/theme/vnesok-logo-on-light.png");
    $vDark  = $ver("{$root}/public/corp/theme/vnesok-logo-on-dark.png");
    $img    = '#<img\s+src="\./images/logo-session\.png"[^>]*>#';
    if (1 !== preg_match_all($img, $src)) {
        fail('у session.blade.php не знайдено логотип Firefly III (images/logo-session.png)');
    }
    // темний логотип — для світлої теми, світлий — для темної (перемикає vnesok.css за data-bs-theme)
    $pair = '<img src="{{ asset(\'corp/theme/vnesok-logo-on-light.png\') }}?v=' . $vLight . '" alt="VNESOK" class="brand-image vnesok-logo vnesok-logo--on-light">'
          . '<img src="{{ asset(\'corp/theme/vnesok-logo-on-dark.png\') }}?v=' . $vDark . '" alt="VNESOK" class="brand-image vnesok-logo vnesok-logo--on-dark">';
    $src  = (string) preg_replace($img, $pair, $src);
    $text = '<span class="brand-text fw-light">Firefly III</span>';
    if (1 !== substr_count($src, $text)) {
        fail('у session.blade.php не знайдено назву «Firefly III» у лівому верхньому куті');
    }

    return str_replace($text, '<span class="brand-text">VNESOK</span>', $src);
});

// 4а) Верхня панель. Прибрано те, що на сторінках VNESOK не працює або не діє: вибір періоду (скрипт періоду Firefly III
//     на цих сторінках не завантажується — пункти нічого не роблять), «око» (приховує суми лише на сторінках Firefly III,
//     прибраних із меню), «?» (загальна довідка Firefly III, не про VNESOK), «+» (створення транзакцій, рахунків,
//     бюджетів, правил — розділів, яких немає в меню). Перемикач теми лагодиться: він звертався до window.axios, якого
//     на цих сторінках немає, тож тема не змінювалась і не зберігалась. Меню користувача — власне (corp::user-menu):
//     профіль, системні налаштування (лише власнику), вихід.
patch("{$root}/resources/views/layout/v3/session.blade.php", 'corp-topbar', static function (string $src): string {
    $cut = static function (string $src, string $from, string $to): string {
        $a = strpos($src, $from);
        $b = false === $a ? false : strpos($src, $to, $a);
        if (false === $a || false === $b || 1 !== substr_count($src, $from)) {
            fail("у session.blade.php не знайдено блок «{$from}» (Firefly III оновлено?)");
        }
        $a = (int) strrpos(substr($src, 0, $a), "\n") + 1;
        $b = strpos($src, "\n", $b + strlen($to));

        return substr($src, 0, $a) . substr($src, false === $b ? strlen($src) : $b + 1);
    };
    $swap = static function (string $src, string $find, string $put): string {
        if (1 !== substr_count($src, $find)) {
            fail("у session.blade.php не знайдено «{$find}» (Firefly III оновлено?)");
        }

        return str_replace($find, $put, $src);
    };
    $src = $cut($src, '<!-- start: date range selector -->', '<!-- end: date range selector -->');
    $src = $cut($src, '<!-- anonymous -->', '<!-- end anonymous -->');
    $src = $cut($src, '<!-- help button -->', '<!-- end help button -->');
    $src = $swap($src, '<x-layout.create-menu/>', '{{-- corp-topbar: кнопку «+» прибрано --}}');
    $src = $swap($src, '<x-layout.user-menu/>', "@include('corp::user-menu')");

    return $swap($src, "window.axios.put('api/v1/preferences/darkMode', {data: theme});",
        "fetch('api/v1/preferences/darkMode', {method: 'PUT', credentials: 'same-origin', body: JSON.stringify({data: theme}),\n"
        . "                headers: {'Content-Type': 'application/json', Accept: 'application/json',\n"
        . "                    'X-CSRF-TOKEN': document.querySelector('meta[name=\"csrf-token\"]').content}}).catch(() => {});");
});

// 4б) Логотип VNESOK на сторінках входу, помилок, встановлення й діагностики. Ці сторінки беруть тему із системи,
//     тому варіант логотипа обирає браузер за prefers-color-scheme (без залежності від стилів).
$markLight = $ver("{$root}/public/corp/theme/vnesok-mark-on-light.png");
$markDark  = $ver("{$root}/public/corp/theme/vnesok-mark-on-dark.png");
$picture   = '<picture class="vnesok-mark">'
           . '<source srcset="{{ asset(\'corp/theme/vnesok-mark-on-dark.png\') }}?v=' . $markDark . '" media="(prefers-color-scheme: dark)">'
           . '<img src="{{ asset(\'corp/theme/vnesok-mark-on-light.png\') }}?v=' . $markLight . '" width="83" height="100" alt="VNESOK" title="VNESOK"></picture>';
foreach (['auth', 'blank', 'flush', 'install', 'debug'] as $layout) {
    $file = "{$root}/resources/views/layout/v3/{$layout}.blade.php";
    if (!is_file($file)) {
        echo "[corp-overlay] пропущено (немає файлу): {$file}\n";
        continue;
    }
    patch($file, 'vnesok-mark', static function (string $src) use ($picture): string {
        return (string) preg_replace('#<img\s+src="images/logo-session\.png"[^>]*>#', $picture, $src);
    });
}

// 5) Назва VNESOK замість «Firefly III» в усьому інтерфейсі: переклади (усі мови), шаблони сторінок і листів,
//    заголовки вкладок, назва застосунку для іконок і PWA. Не змінюються рядки з ліцензією та авторством
//    (нижній рядок «Firefly III © James Cole, AGPL…», заголовки «This file is part of Firefly III…»).
const BRAND = 'VNESOK';

function rebrand_text(string $src): string
{
    $keep = '/James Cole|&copy;|©|copyright|AGPL|GNU|General Public License|This file is part of/i';
    $lines = preg_split('/(?<=\n)/', $src);

    return implode('', array_map(static fn (string $l): string => preg_match($keep, $l) ? $l : str_replace('Firefly III', BRAND, $l), $lines));
}

/** @return string[] змінені файли */
function rebrand_files(array $files): array
{
    $changed = [];
    foreach ($files as $file) {
        $src = (string) file_get_contents($file);
        if (!str_contains($src, 'Firefly III')) {
            continue;
        }
        $new = rebrand_text($src);
        if ($new !== $src) {
            file_put_contents($file, $new);
            $changed[] = $file;
        }
    }

    return $changed;
}

if (!is_file("{$root}/resources/lang/en_US/firefly.php")) {
    fail('не знайдено переклади resources/lang/en_US/firefly.php');
}
$lang  = array_merge(glob("{$root}/resources/lang/*/*.php") ?: [], glob("{$root}/resources/lang/*.json") ?: [], glob("{$root}/resources/lang/*/*.json") ?: []);
$views = [];
foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator("{$root}/resources/views", FilesystemIterator::SKIP_DOTS)) as $f) {
    if (str_ends_with($f->getFilename(), '.blade.php')) {
        $views[] = $f->getPathname();
    }
}
$langChanged = rebrand_files($lang);
echo '[corp-overlay] назва VNESOK: переклади — ' . count($langChanged) . ', шаблони — ' . count(rebrand_files($views)) . " файлів\n";
foreach ($langChanged as $file) {
    if (str_ends_with($file, '.php')) {
        exec('php -l ' . escapeshellarg($file) . ' 2>&1', $o, $code);
        if (0 !== $code) {
            fail("після заміни назви файл перекладу зламався: {$file}");
        }
    }
}

// Заголовок головної сторінки задається в коді контролера.
$home    = "{$root}/app/Http/Controllers/HomeController.php";
$homeSrc = is_file($home) ? (string) file_get_contents($home) : '';
if (str_contains($homeSrc, "share('title', 'Firefly III')")) {
    file_put_contents($home, str_replace("share('title', 'Firefly III')", "share('title', '" . BRAND . "')", $homeSrc));
    echo "[corp-overlay] змінено: {$home}\n";
} elseif (!str_contains($homeSrc, "share('title', '" . BRAND . "')")) {
    echo "[corp-overlay] увага: у HomeController не знайдено заголовок 'Firefly III' (пропущено)\n";
}

// Назва застосунку для встановлення на телефон/ПК (PWA).
$manifest = "{$root}/public/manifest.webmanifest";
if (is_file($manifest)) {
    file_put_contents($manifest, str_replace('"Firefly III"', '"' . BRAND . '"', (string) file_get_contents($manifest)));
}

// Іконки VNESOK (лежать в оверлеї під тими ж назвами). Іконка вкладки — favicon.svg: темний логотип на світлій
// вкладці, світлий — на темній; favicon.ico — запасний (sizes="32x32", щоб браузер обирав SVG). Нова версія в посиланнях,
// щоб браузер не тримав старі іконки з кешу.
foreach (['fav-icons', 'fav-icons-clean'] as $component) {
    $fav = "{$root}/resources/views/components/layout/{$component}.blade.php";
    if (!is_file($fav)) {
        continue;
    }
    $src = (string) file_get_contents($fav);
    if (!str_contains($src, 'favicon.svg')) {
        $src = (string) preg_replace('#<link rel="icon" type="image/png" sizes="\d+x\d+" href="favicon-\d+x\d+\.png[^"]*">\R?#', '', $src);
        $src = (string) preg_replace('#<link rel="shortcut icon" href="favicon\.ico[^"]*">#',
            '<link rel="icon" href="favicon.ico?v=vnesok2" sizes="32x32">' . "\n" . '<link rel="icon" href="favicon.svg?v=vnesok2" type="image/svg+xml">', $src);
    }
    file_put_contents($fav, (string) preg_replace('/\?v=[A-Za-z0-9]+/', '?v=vnesok2', $src));
}

echo "[corp-overlay] готово\n";
