@extends('layout.v3.session')
@section('breadcrumbs')
    <ol class="breadcrumb float-sm-end">
        <li class="breadcrumb-item"><a href="{{ route('index') }}">VNESOK</a></li>
        <li class="breadcrumb-item">{{ $corpSection }}</li>
        <li class="breadcrumb-item active" aria-current="page">{{ $corpTitle }}</li>
    </ol>
@endsection
@section('content')
    <link rel="stylesheet" href="corp/corp.css?v={{ $corpVersion }}">
    <div id="corp-app"
         data-page="{{ $corpPage }}"
         data-api="{{ url('corp/api') }}"
         data-base="{{ url('/') }}"
         data-role="{{ $corpRole }}"
         data-user="{{ $corpEmail }}"
         data-csrf="{{ csrf_token() }}">
        <div class="text-center text-muted p-5">
            <span class="spinner-border spinner-border-sm" role="status"></span> Завантаження…
        </div>
    </div>
@endsection
@section('scripts')
    <script src="corp/lib/chart.umd.min.js?v={{ $corpVersion }}" nonce="{{ $JS_NONCE }}"></script>
    <script src="corp/corp.js?v={{ $corpVersion }}" nonce="{{ $JS_NONCE }}"></script>
@endsection
