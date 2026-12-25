"""Reihenfolge per Drag & Drop: welche Listen sich umsortieren lassen und wie gespeichert wird.

Intern bleibt `sort_order` eine Zahl. Neue Einträge kommen ans Ende ihrer Liste (next_sort_order),
umsortiert wird in der Verwaltung durch Ziehen; reorder() speichert die neue Reihenfolge sofort.
"""

import unicodedata

from django.db import transaction

from .models import (
    Attribute,
    AttributeTemplate,
    AttributeValue,
    Category,
    Color,
    Finishing,
    PersonalizationField,
    Product,
    ProductFinishing,
    ProductImage,
)

# Schlüssel in der URL → (Modell, Feld, innerhalb dessen sortiert wird – None: eine Liste für alle)
ORDERABLE = {
    "finishings": (Finishing, None),
    "categories": (Category, None),
    "colors": (Color, None),
    "attribute-templates": (AttributeTemplate, None),
    "products": (Product, "category"),  # wie im Shop: innerhalb der Kategorie
    "attributes": (Attribute, "product"),
    "attribute-values": (AttributeValue, "attribute"),
    "product-finishings": (ProductFinishing, "product"),
    "product-images": (ProductImage, "product"),
    "personalization-fields": (PersonalizationField, "product"),
}
_SCOPES = {model: scope for model, scope in ORDERABLE.values()}
# Listen mit Knopf „Alphabetisch sortieren“
ALPHABETICAL = {"categories", "products"}


def _siblings(model, scope, instance=None, scope_id=None):
    """Alle Einträge derselben Liste in ihrer jetzigen Reihenfolge."""
    queryset = model.objects.all()
    if scope:
        queryset = queryset.filter(**{f"{scope}_id": scope_id if instance is None else getattr(instance, f"{scope}_id")})
    return queryset.order_by("sort_order", "pk")


def next_sort_order(instance):
    """Position hinter dem letzten Eintrag derselben Liste (für neue Einträge)."""
    model = type(instance)
    last = _siblings(model, _SCOPES[model], instance).exclude(pk=instance.pk).order_by("-sort_order").first()
    return last.sort_order + 1 if last else 0


class ReorderError(ValueError):
    pass


@transaction.atomic
def reorder(kind, ids):
    """Bringt die Einträge `ids` in diese Reihenfolge und gibt das Modell und die betroffene Liste zurück.

    Die ganze Liste wird dabei lückenlos durchnummeriert; `ids` dürfen auch nur ein Ausschnitt sein
    (z. B. eine gefilterte Ansicht) – sie tauschen dann nur untereinander ihre Plätze.
    """
    if kind not in ORDERABLE:
        raise ReorderError("Diese Liste lässt sich nicht sortieren.")
    model, scope = ORDERABLE[kind]
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ReorderError("Ungültige Einträge.") from None
    if not ids or len(set(ids)) != len(ids):
        raise ReorderError("Ungültige Einträge.")
    chosen = {obj.pk: obj for obj in model.objects.select_for_update().filter(pk__in=ids)}
    if len(chosen) != len(ids):
        raise ReorderError("Einträge nicht gefunden.")
    scope_ids = {getattr(obj, f"{scope}_id") for obj in chosen.values()} if scope else {None}
    if len(scope_ids) != 1:
        raise ReorderError("Die Einträge gehören nicht zu einer Liste.")
    siblings = list(_siblings(model, scope, scope_id=next(iter(scope_ids))))
    position = {obj.pk: index for index, obj in enumerate(siblings)}
    slots = sorted(position[pk] for pk in ids)
    new_order = dict(zip(ids, slots))
    changed = []
    for obj in siblings:
        target = new_order.get(obj.pk, position[obj.pk])
        if obj.sort_order != target:
            obj.sort_order = target
            changed.append(obj)
    model.objects.bulk_update(changed, ["sort_order"])
    return model, next(iter(scope_ids))


def name_key(name):
    """Sortierschlüssel wie im Telefonbuch: ohne Groß-/Kleinschreibung, Ä bei A, ß wie ss."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return plain.casefold()


@transaction.atomic
def sort_alphabetically(kind):
    """Nummeriert jede Liste dieser Art nach Namen neu durch und gibt die Anzahl geänderter Einträge zurück."""
    if kind not in ALPHABETICAL:
        raise ReorderError("Diese Liste lässt sich nicht alphabetisch sortieren.")
    model, scope = ORDERABLE[kind]
    groups = {}
    for obj in model.objects.select_for_update().order_by("pk"):
        groups.setdefault(getattr(obj, f"{scope}_id") if scope else None, []).append(obj)
    changed = []
    for objects in groups.values():
        for index, obj in enumerate(sorted(objects, key=lambda o: (name_key(o.name), o.name, o.pk))):
            if obj.sort_order != index:
                obj.sort_order = index
                changed.append(obj)
    model.objects.bulk_update(changed, ["sort_order"])
    return len(changed)
