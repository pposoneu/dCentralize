"""SPILKA — корпоративна збірка Paperless-ngx для ППОС ОНЕУ (Django-застосунок)."""
import logging

from django.apps import AppConfig

log = logging.getLogger("paperless.corp")


class CorpConfig(AppConfig):
    name = "corp"
    label = "corp"
    verbose_name = "SPILKA · ППОС ОНЕУ"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        """Рівні доступу (corp/access.py): група рівня для нового облікового запису, доступ профкому до кожного
        нового документа архіву й нового тегу, кореспондента, типу документа."""
        from django.contrib.auth.models import User
        from django.db import transaction
        from django.db.models.signals import post_save

        from . import access

        def on_user(sender, instance, created, **kwargs):
            if created and not instance.is_superuser:
                transaction.on_commit(lambda: access.sync_new_user(instance.pk))

        post_save.connect(on_user, sender=User, dispatch_uid="corp_access_user", weak=False)

        try:
            from documents.models import Correspondent, DocumentType, StoragePath, Tag
            from documents.signals import document_consumption_finished
        except ImportError as e:  # інша версія Paperless-ngx — лише групи, без автоматичних дозволів
            log.warning("SPILKA access: сигнали документів недоступні: %s", e)
            return

        def on_document(sender, document=None, **kwargs):
            if document is not None:
                try:
                    access.grant_documents([document.pk])
                except Exception as e:  # noqa: BLE001
                    log.warning("SPILKA access: документ %s: %s", getattr(document, "pk", "?"), e)

        document_consumption_finished.connect(on_document, dispatch_uid="corp_access_document", weak=False)

        # «Обмежений доступ»: тег додано/прибрано вручну або через API — дозволи профкому знімаються/відновлюються
        from django.db.models.signals import m2m_changed
        from documents.models import Document

        def on_doc_tags(sender, instance=None, action="", pk_set=None, reverse=False, **kwargs):
            if reverse or action not in ("post_add", "post_remove") or instance is None or not pk_set:
                return
            try:
                access.on_tags_changed(instance.pk, action, pk_set)
            except Exception as e:  # noqa: BLE001
                log.warning("SPILKA access: теги документа %s: %s", getattr(instance, "pk", "?"), e)

        m2m_changed.connect(on_doc_tags, sender=Document.tags.through, dispatch_uid="corp_access_doc_tags", weak=False)

        def on_taxonomy(sender, instance, created, **kwargs):
            if created:
                try:
                    access.grant_taxonomy(sender, [instance.pk])
                except Exception as e:  # noqa: BLE001
                    log.warning("SPILKA access: %s %s: %s", sender.__name__, instance.pk, e)

        for model in (Tag, Correspondent, DocumentType, StoragePath):
            post_save.connect(on_taxonomy, sender=model, dispatch_uid=f"corp_access_{model.__name__}", weak=False)
