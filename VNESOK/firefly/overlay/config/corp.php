<?php

/*
 * Налаштування корпоративної збірки ППОС ОНЕУ (з .env).
 */

declare(strict_types=1);

return [
    'engine_url'     => env('CORP_ENGINE_URL', 'http://corp-engine:8000'),
    'engine_secret'  => env('CORP_ENGINE_SECRET', ''),
    'director_email' => strtolower((string) env('CORP_DIRECTOR_EMAIL', 'comitee@pposoneu.org')),
    'editor_emails'  => array_values(array_filter(array_map('trim', explode(',', strtolower((string) env('CORP_EDITOR_EMAILS', '')))))),
    'edrpou'         => env('CORP_EDRPOU', '35991611'),
];
