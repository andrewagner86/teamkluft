"""Löschen eines Mandanten mit allen Daten.

Bestellungen schützen Artikel, Varianten und Sammelbestellungen (PROTECT), Artikel
schützen Lieferanten und Merkmalswerte, Personalisierungen ihre Schrift. Deshalb wird
in fester Reihenfolge gelöscht. Bilddateien räumt catalog.signals auf, danach wird
der Medienordner des Mandanten entfernt.
"""

import shutil
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.db import transaction

from accounts.models import Membership, User

from .models import TenantAwareModel

# Reihenfolge: abhängige Daten zuerst
DELETE_ORDER = [
    "orders.Order",
    "orders.OrderRound",
    "catalog.Product",
    "catalog.Font",
    "catalog.Attribute",
    "catalog.Supplier",
    "catalog.Category",
]


def tenant_models():
    """Alle Modelle mit Mandantenspalte, die bekannten in Löschreihenfolge, unbekannte danach."""
    ordered = [apps.get_model(label) for label in DELETE_ORDER]
    others = [
        m for m in apps.get_models() if issubclass(m, TenantAwareModel) and not m._meta.abstract and m not in ordered
    ]
    return ordered + others


def accounts_only_in(tenant):
    """Konten, die nach dem Löschen zu keinem Mandanten mehr gehören (ohne System-Admins)."""
    other_members = Membership.objects.exclude(tenant=tenant).values("user")
    return (
        User.objects.filter(memberships__tenant=tenant, is_staff=False, is_superuser=False)
        .exclude(pk__in=other_members)
        .exclude(orders__in=apps.get_model("orders.Order").all_objects.exclude(tenant=tenant))
        .distinct()
    )


def deletion_summary(tenant):
    Order = apps.get_model("orders.Order")
    return {
        "orders": Order.all_objects.filter(tenant=tenant).exclude(status=Order.Status.DRAFT).count(),
        "rounds": apps.get_model("orders.OrderRound").all_objects.filter(tenant=tenant).count(),
        "products": apps.get_model("catalog.Product").all_objects.filter(tenant=tenant).count(),
        "memberships": Membership.objects.filter(tenant=tenant).count(),
        "accounts": accounts_only_in(tenant).count(),
    }


def media_dir(tenant_id):
    return Path(settings.MEDIA_ROOT) / "tenants" / str(tenant_id)


def delete_tenant(tenant, delete_accounts=False):
    """Löscht den Mandanten mit Bestellungen, Katalog, Zugängen und Dateien.

    delete_accounts: auch Konten löschen, die zu keinem anderen Mandanten gehören.
    Gibt die Zahl der gelöschten Konten zurück.
    """
    tenant_id = tenant.pk
    with transaction.atomic():
        user_ids = list(accounts_only_in(tenant).values_list("pk", flat=True)) if delete_accounts else []
        for model in tenant_models():
            model.all_objects.filter(tenant=tenant).delete()
        tenant.delete()  # Zugänge
        User.objects.filter(pk__in=user_ids).delete()
        transaction.on_commit(lambda: shutil.rmtree(media_dir(tenant_id), ignore_errors=True))
    return len(user_ids)
