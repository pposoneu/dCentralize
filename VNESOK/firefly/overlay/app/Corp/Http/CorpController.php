<?php

/*
 * Корпоративна збірка VNESOK (на основі Firefly III) для ППОС ОНЕУ.
 * Сторінки модулів і проксі до corp-engine (внутрішня мережа Docker).
 */

declare(strict_types=1);

namespace FireflyIII\Corp\Http;

use FireflyIII\Http\Controllers\Controller;
use FireflyIII\Support\Facades\AppConfiguration;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;
use Symfony\Component\HttpFoundation\Response;
use Throwable;

final class CorpController extends Controller
{
    /** сторінка => [заголовок, іконка, підзаголовок, розділ бічного меню] */
    private const PAGES = [
        'dashboards' => ['Дашборди', 'bi-graph-up-arrow', 'Потік доходів і витрат ППОС ОНЕУ', 'Аналітика'],
        'analytics'  => ['ШІ-аналітика', 'bi-robot', 'Фінансовий стан, формули та висновки', 'Аналітика'],
        'inventory'  => ['Інвентар', 'bi-box-seam', 'Журнал обліку інвентаря', 'Облік'],
        'reporting'  => ['Звітність', 'bi-file-earmark-text', 'Звіт, Кошторис, квартальні документи, підписання, архів', 'Облік'],
        'risks'      => ['Реєстр ризиків', 'bi-shield-exclamation', 'Носії ризиків, комплаєнс-календар, методика', 'Ризик-аналітика'],
        'matrix'     => ['Матриця ризиків', 'bi-grid-3x3-gap', 'Ймовірність × вплив', 'Ризик-аналітика'],
        'settings'   => ['Налаштування ППОС', 'bi-sliders', 'Банки, правила категорій, підключення', 'Інше'],
    ];

    public function dashboards(): mixed
    {
        return $this->page('dashboards');
    }

    public function analytics(): mixed
    {
        return $this->page('analytics');
    }

    public function inventory(): mixed
    {
        return $this->page('inventory');
    }

    public function reporting(): mixed
    {
        return $this->page('reporting');
    }

    public function risks(): mixed
    {
        return $this->page('risks');
    }

    public function matrix(): mixed
    {
        return $this->page('matrix');
    }

    public function settings(): mixed
    {
        return $this->page('settings');
    }

    private function page(string $page): mixed
    {
        [$title, $icon, $sub, $section] = self::PAGES[$page];
        $user                 = auth()->user();
        $this->provisionEngineToken();

        return view('corp::page', [
            'title'         => $title,
            'mainTitleIcon' => $icon,
            'subTitle'      => $sub,
            'corpPage'      => $page,
            'corpTitle'     => $title,
            'corpSection'   => $section,
            'corpRole'      => $this->role(),
            'corpEmail'     => (string) $user->email,
            'corpVersion'   => $this->assetVersion(),
        ]);
    }

    /** Версія для скидання кешу браузера: змінюється разом із файлами corp.js / corp.css. */
    private function assetVersion(): string
    {
        $mtime = 0;
        foreach (['corp/corp.js', 'corp/corp.css'] as $file) {
            $mtime = max($mtime, (int) @filemtime(public_path($file)));
        }

        return config('firefly.version') . '-' . $mtime;
    }

    private function role(): string
    {
        $email    = strtolower((string) auth()->user()->email);
        $director = (string) config('corp.director_email');
        if ($email === $director) {
            return 'director';
        }
        $editors = (array) config('corp.editor_emails', []);
        if (in_array($email, $editors, true) || auth()->user()->hasRole('owner')) {
            return 'editor';
        }

        return 'viewer';
    }

    /**
     * Автоматично видає рушію Personal Access Token Голови (одноразово),
     * щоб він міг записувати банківські операції у Firefly III.
     */
    private function provisionEngineToken(): void
    {
        if ('director' !== $this->role()) {
            return;
        }
        try {
            $flag = AppConfiguration::get('corp_engine_token', '');
            if ('' !== (string) ($flag?->data ?? '')) {
                return;
            }
            $token = auth()->user()->createToken('ППОС ОНЕУ · corp-engine')->accessToken;
            $res   = $this->engine()->post('/api/firefly/token', ['token' => $token]);
            if ($res->successful()) {
                AppConfiguration::set('corp_engine_token', now()->toIso8601String());
            } else {
                Log::warning(sprintf('corp-engine token: %s', $res->body()));
            }
        } catch (Throwable $e) {
            Log::warning(sprintf('corp-engine token provisioning failed: %s', $e->getMessage()));
        }
    }

    private function engine(): \Illuminate\Http\Client\PendingRequest
    {
        $user = auth()->user();

        return Http::baseUrl(rtrim((string) config('corp.engine_url'), '/'))
            ->timeout(300)
            ->withHeaders([
                'X-Corp-Secret'     => (string) config('corp.engine_secret'),
                'X-Corp-User-Email' => null !== $user ? (string) $user->email : '',
                'X-Corp-User-Owner' => null !== $user && $user->hasRole('owner') ? '1' : '0',
                'Accept'            => 'application/json',
            ]);
    }

    public function proxy(Request $request, string $path): Response
    {
        if (!preg_match('#^[\w\-./]+$#u', $path) || str_contains($path, '..')) {
            return response()->json(['detail' => 'Некоректний шлях'], 400);
        }
        $method = strtoupper($request->method());
        $client = $this->engine();
        $url    = '/api/'.$path;
        $query  = $request->query();

        try {
            if (count($request->allFiles()) > 0) {
                foreach ($request->allFiles() as $name => $file) {
                    $file   = is_array($file) ? $file[0] : $file;
                    $client = $client->attach($name, (string) file_get_contents($file->getRealPath()), $file->getClientOriginalName());
                }
                $res = $client->withQueryParameters($query)->post($url, $this->formFields($request));
            } elseif (in_array($method, ['GET', 'HEAD'], true)) {
                $res = $client->get($url, $query);
            } else {
                $body = $request->json()->all();
                $res  = $client->withQueryParameters($query)->send($method, $url, ['json' => (object) $body]);
            }
        } catch (Throwable $e) {
            Log::error(sprintf('corp-engine proxy: %s', $e->getMessage()));

            return response()->json(['detail' => 'Рушій ППОС ОНЕУ недоступний: '.$e->getMessage()], 502);
        }

        // Дані Головного бухгалтера зберігаються також у базі Firefly III.
        if ('signers/finance-director' === $path && 'PUT' === $method && $res->successful()) {
            AppConfiguration::set('corp_finance_director', $res->body());
        }

        $headers = ['Content-Type' => $res->header('Content-Type') ?: 'application/json', 'Cache-Control' => 'no-store'];
        if ('' !== $res->header('Content-Disposition')) {
            $headers['Content-Disposition'] = $res->header('Content-Disposition');
        }

        return response($res->body(), $res->status(), $headers);
    }

    private function formFields(Request $request): array
    {
        $fields = [];
        foreach ($request->except(array_merge(array_keys($request->allFiles()), ['_token'])) as $name => $value) {
            if (is_scalar($value)) {
                $fields[$name] = (string) $value;
            }
        }

        return $fields;
    }

    public function monokepCallback(Request $request): Response
    {
        try {
            Http::baseUrl(rtrim((string) config('corp.engine_url'), '/'))
                ->timeout(30)
                ->withHeaders(['X-Corp-Secret' => (string) config('corp.engine_secret'), 'X-Corp-User-Email' => 'monobank-callback'])
                ->post('/api/monokep/callback', ['received' => true]);
        } catch (Throwable $e) {
            Log::warning(sprintf('monoKEP callback: %s', $e->getMessage()));
        }

        return response()->json(['ok' => true]);
    }
}
