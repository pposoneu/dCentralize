#!/command/with-contenv /usr/bin/bash
# shellcheck shell=bash
# SPILKA: ініціалізація після міграцій (Голова — єдиний адміністратор, групи, токен рушія).
declare -r log_prefix="[SPILKA]"
cd "${PAPERLESS_SRC_DIR:-/usr/src/paperless/src}" || exit 0

run() {
	if [[ -n "${USER_IS_NON_ROOT}" ]]; then
		python3 manage.py "$@"
	else
		s6-setuidgid paperless python3 manage.py "$@"
	fi
}

shared="${CORP_SHARED_DIR:-/corp-shared}"
if [[ -z "${USER_IS_NON_ROOT}" ]]; then
	mkdir -p "${shared}" && chown paperless:paperless "${shared}" && chmod 0750 "${shared}"
fi

# адміністратора з PAPERLESS_ADMIN_* створюємо тут же (порядок init-скриптів не гарантований)
if [[ -n "${PAPERLESS_ADMIN_USER}" ]]; then
	run manage_superuser || echo "${log_prefix} manage_superuser: помилка (не критично)"
fi
run corp_bootstrap || echo "${log_prefix} corp_bootstrap: помилка (не критично, див. журнал вище)"
