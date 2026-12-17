{{-- corp-topbar: меню користувача VNESOK (замість стандартного меню Firefly III) --}}
<li class="nav-item dropdown">
    <a class="nav-link" data-bs-toggle="dropdown" href="#" aria-expanded="false" aria-label="Обліковий запис" title="Обліковий запис">
        <em class="bi bi-person"></em>
    </a>
    <div class="dropdown-menu dropdown-menu-end">
        <span class="dropdown-item dropdown-header">{{ Auth::user()->email }}</span>
        <div class="dropdown-divider"></div>
        <a href="{{ route('profile.index') }}" class="dropdown-item">
            <em class="bi bi-person me-2"></em> Профіль
        </a>
        @if(Auth::user()->hasRole('owner'))
            <a href="{{ route('settings.index') }}" class="dropdown-item">
                <em class="bi bi-cpu me-2"></em> Системні налаштування
            </a>
        @endif
        @if('web' === config('firefly.authentication_guard'))
            <div class="dropdown-divider"></div>
            <a href="{{ route('logout') }}" class="dropdown-item logout-link">
                <em class="bi bi-box-arrow-right me-2"></em> Вийти
            </a>
        @endif
    </div>
</li>
