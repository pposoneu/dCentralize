"""Маршрути SPILKA: проксі до рушія, публічна сторінка підписанта, синхронізація рівнів доступу (для рушія).
Сторінки інтерфейсу (/corp/blanky, /corp/instruktsiia, /corp/osnovni, /corp/pomichnyk, /corp/nalashtuvannia) — маршрути
Angular; Django віддає для них звичайний index.html (решта шаблонів не збігається)."""
from django.urls import re_path

from . import views

urlpatterns = [
    re_path(r"^api/(?P<path>[\w\-./]+)$", views.proxy, name="corp_api"),
    re_path(r"^internal/access-sync$", views.access_sync, name="corp_access_sync"),
    re_path(r"^sign/(?P<token>[\w\-]{16,80})/file$", views.public_sign_file, name="corp_sign_file"),
    re_path(r"^sign/(?P<token>[\w\-]{16,80})/?$", views.public_sign, name="corp_sign"),
]
