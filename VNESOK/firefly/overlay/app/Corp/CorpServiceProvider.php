<?php

/*
 * Корпоративна збірка Firefly III для ППОС ОНЕУ (ЄДРПОУ 35991611).
 * Додає сторінки «Дашборди», «ШІ-аналітика», «Інвентар», «Звітність», «Налаштування ППОС»
 * та захищений проксі до внутрішнього рушія corp-engine.
 */

declare(strict_types=1);

namespace FireflyIII\Corp;

use Illuminate\Support\Facades\Route;
use Illuminate\Support\ServiceProvider;

final class CorpServiceProvider extends ServiceProvider
{
    public function boot(): void
    {
        $this->loadViewsFrom(base_path('resources/views/corp'), 'corp');

        if ($this->app->routesAreCached()) {
            return;
        }

        Route::middleware(['web', 'user-full-auth'])
            ->prefix('corp')
            ->as('corp.')
            ->group(static function (): void {
                Route::get('dashboards', [Http\CorpController::class, 'dashboards'])->name('dashboards');
                Route::get('analytics', [Http\CorpController::class, 'analytics'])->name('analytics');
                Route::get('inventory', [Http\CorpController::class, 'inventory'])->name('inventory');
                Route::get('reporting', [Http\CorpController::class, 'reporting'])->name('reporting');
                Route::get('risks', [Http\CorpController::class, 'risks'])->name('risks');
                Route::get('matrix', [Http\CorpController::class, 'matrix'])->name('matrix');
                Route::get('settings', [Http\CorpController::class, 'settings'])->name('settings');
                Route::any('api/{path}', [Http\CorpController::class, 'proxy'])->where('path', '.*')->name('api');
            });

        // Сповіщення monobank про зміну статусу підпису monoКЕП (без сесії та CSRF).
        Route::post('corp-callback/monokep', [Http\CorpController::class, 'monokepCallback'])
            ->middleware('throttle:30,1')
            ->name('corp.callback.monokep');
    }
}
