"""Katalogpflege für Admins: Lieferanten, Hersteller, Veredelungen, Kategorien, Schriften, Merkmale, Artikel."""

import json
from collections.abc import Callable
from dataclasses import dataclass

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError, RestrictedError, Value
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from django.http import Http404, HttpResponse, JsonResponse
from django.urls import reverse

from catalog.forms import (
    AttributeTemplateForm,
    AttributeValueFormSet,
    ColorForm,
    ColorShadeFormSet,
    CategoryForm,
    FinishingForm,
    FontForm,
    ManufacturerForm,
    PersonalizationFieldForm,
    ProductFinishingFormSet,
    ProductForm,
    ProductImageEditForm,
    ProductImageUploadForm,
    ProductAttributeForm,
    SupplierForm,
    VariantFormSet,
)
from catalog.models import Attribute, AttributeTemplate, Category, Color, Finishing, Font, Manufacturer, PersonalizationField, Product, ProductImage, Supplier
from catalog import ordering
from catalog.personalization import clean_text
from catalog.services import (
    add_values,
    apply_template,
    copy_attributes,
    sync_variants,
    value_surcharges,
    variant_price,
)

from designer import services as design_services
from designer.forms import MotifForm
from designer.models import Motif

from .decorators import admin_required


# --- Einfache Stammdaten (Lieferanten, Hersteller, Kategorien, Schriften) -----------------
# Alle Bereiche der Verwaltung folgen demselben Ablauf: Liste mit „Neu“-Knopf,
# Anlegen und Bearbeiten auf einer eigenen Seite, Löschen unten auf dieser Seite.


@dataclass(frozen=True)
class Section:
    model: type
    form_class: type
    list_name: str  # URL-Name der Liste, z. B. "suppliers"
    item_name: str  # Präfix für <item>_create, <item>_edit, <item>_delete
    title: str
    new_label: str
    list_template: str
    usage: str | tuple  # Beziehung(en), deren Anzahl das Löschen verhindert
    in_use_message: str
    multipart: bool = False
    after_save: Callable | None = None  # (obj, form) → Zusatz für die Erfolgsmeldung oder ""
    group: str = ""  # Reiter unter einem Menüpunkt: „finishing“ (Veredelung) oder „product“ (Artikel)
    script: str = ""  # zusätzliches Skript für das Formular
    formset_class: type | None = None  # Tabelle unter dem Formular, z. B. Ausprägungen einer Farbe
    formset_title: str = ""
    formset_help: str = ""
    sortable: str = ""  # Schlüssel in catalog.ordering.ORDERABLE: Liste per Drag & Drop sortierbar

    def urls(self):
        return {
            "list_url": f"backoffice:{self.list_name}",
            "create_url": f"backoffice:{self.item_name}_create",
            "edit_url": f"backoffice:{self.item_name}_edit",
            "delete_url": f"backoffice:{self.item_name}_delete",
        }


SUPPLIERS = Section(
    Supplier, SupplierForm, "suppliers", "supplier", "Lieferanten", "Neuer Lieferant",
    "backoffice/catalog/suppliers.html", ("products", "shipped_products"), "wird noch von Artikeln verwendet und kann nicht gelöscht werden.",
    group="catalog",
)
MANUFACTURERS = Section(
    Manufacturer, ManufacturerForm, "manufacturers", "manufacturer", "Hersteller", "Neuer Hersteller",
    "backoffice/catalog/manufacturers.html", "products", "wird noch von Artikeln verwendet und kann nicht gelöscht werden.",
    group="catalog",
)


def _finishing_saved(finishing, form):
    """Neuer Effekt: Designbilder der Artikel mit dieser Veredelung neu erzeugen."""
    if "effect" not in form.changed_data:
        return ""
    products = Product.objects.filter(finishings__finishing=finishing).distinct()
    count = sum(design_services.regenerate_product(product) for product in products)
    return f"{count} Designbild{'er' if count != 1 else ''} neu erzeugt." if count else ""


FINISHINGS = Section(
    Finishing, FinishingForm, "finishings", "finishing", "Veredelungen", "Neue Veredelung",
    "backoffice/catalog/finishings.html", "product_finishings",
    "wird noch von Artikeln verwendet und kann nicht gelöscht werden.",
    after_save=_finishing_saved,
    group="catalog",
    sortable="finishings",
)
def _color_saved(color, form):
    """Designbilder neu erzeugen, deren Ebenen diese Farbe verwenden (Grundwert oder Ausprägung geändert)."""
    products = Product.objects.filter(images__design__layers__palette_color=color).distinct()
    count = sum(design_services.regenerate_product(product) for product in products)
    return f"{count} Designbild{'er' if count != 1 else ''} neu erzeugt." if count else ""


COLORS = Section(
    Color, ColorForm, "colors", "color", "Farben", "Neue Farbe", "backoffice/catalog/colors.html",
    "design_layers",
    "wird noch in Designs verwendet und kann nicht gelöscht werden.",
    after_save=_color_saved,
    group="catalog",
    sortable="colors",
    formset_class=ColorShadeFormSet,
    formset_title="Je Veredelung",
    formset_help="Wie der Veredler die Farbe umsetzt, z. B. gestickt als Madeira 1147 oder gedruckt mit einem "
    "CMYK-Wert. Nur bei Veredelungen mit Zeile ist die Farbe wählbar; leere Zeilen werden ignoriert.",
)
ATTRIBUTE_TEMPLATES = Section(
    AttributeTemplate, AttributeTemplateForm, "attribute_templates", "attribute_template", "Merkmalsvorlagen",
    "Neue Vorlage", "backoffice/catalog/attribute_templates.html", "", "",
    group="catalog",
    sortable="attribute-templates",
)
MOTIFS = Section(
    Motif, MotifForm, "motifs", "motif", "Motive", "Neues Motiv",
    "backoffice/catalog/motifs.html", "layers", "wird noch in Designs verwendet und kann nicht gelöscht werden.",
    multipart=True,
    group="catalog",
)
CATEGORIES = Section(
    Category, CategoryForm, "categories", "category", "Kategorien", "Neue Kategorie",
    "backoffice/catalog/categories.html", "products", "wird noch von Artikeln verwendet und kann nicht gelöscht werden.",
    group="catalog",
    sortable="categories",
)
FONTS = Section(
    Font, FontForm, "fonts", "font", "Schriften", "Neue Schrift",
    "backoffice/catalog/fonts.html", "design_layers", "wird noch in Designs verwendet und kann nicht gelöscht werden.",
    multipart=True,
    group="catalog",
)


def _with_usage(section):
    """Objekte mit Anzahl der Verwendungen (verhindert das Löschen); ohne `usage` immer 0."""
    relations = [section.usage] if isinstance(section.usage, str) else list(section.usage)
    counts = [Count(name, distinct=True) for name in relations if name]
    usage = sum(counts[1:], counts[0]) if counts else Value(0)
    # Mit Count (GROUP BY) gilt Meta.ordering nicht – die Reihenfolge also ausdrücklich angeben
    return section.model.objects.annotate(usage_count=usage).order_by(*section.model._meta.ordering)


def _section_list(request, section):
    objects = _with_usage(section)
    return render(request, section.list_template, {"objects": objects, "section": section, **section.urls()})


def _section_edit(request, section, pk=None):
    instance = get_object_or_404(_with_usage(section), pk=pk) if pk else None
    form = section.form_class(request.POST or None, request.FILES or None, instance=instance)
    formset = None
    if section.formset_class:
        formset = section.formset_class(request.POST or None, instance=instance or section.model(), prefix="rows")
    if request.method == "POST" and form.is_valid() and (formset is None or formset.is_valid()):
        obj = form.save()
        if formset is not None:
            formset.instance = obj
            formset.save()
        extra = section.after_save(obj, form) if section.after_save else ""
        messages.success(request, f"„{obj}“ wurde gespeichert.{' ' + extra if extra else ''}")
        return redirect(f"backoffice:{section.list_name}")
    context = {"form": form, "formset": formset, "object": instance, "section": section, **section.urls()}
    return render(request, "backoffice/catalog/_simple_form.html", context)


def _section_delete(request, section, pk):
    obj = get_object_or_404(_with_usage(section), pk=pk)
    try:
        if obj.usage_count:  # auch für Verwendungen ohne PROTECT, z. B. Farben in Personalisierungen (M2M)
            raise ProtectedError("", set())
        obj.delete()
        messages.success(request, f"„{obj}“ wurde gelöscht.")
    except ProtectedError:
        messages.error(request, f"„{obj}“ {section.in_use_message}")
        return redirect(f"backoffice:{section.item_name}_edit", pk=pk)
    return redirect(f"backoffice:{section.list_name}")


@admin_required
def suppliers(request):
    return _section_list(request, SUPPLIERS)


@admin_required
def supplier_edit(request, pk=None):
    return _section_edit(request, SUPPLIERS, pk)


@require_POST
@admin_required
def supplier_delete(request, pk):
    return _section_delete(request, SUPPLIERS, pk)


@admin_required
def manufacturers(request):
    return _section_list(request, MANUFACTURERS)


@admin_required
def manufacturer_edit(request, pk=None):
    return _section_edit(request, MANUFACTURERS, pk)


@require_POST
@admin_required
def manufacturer_delete(request, pk):
    return _section_delete(request, MANUFACTURERS, pk)


@admin_required
def finishings(request):
    return _section_list(request, FINISHINGS)


@admin_required
def finishing_edit(request, pk=None):
    return _section_edit(request, FINISHINGS, pk)


@require_POST
@admin_required
def finishing_delete(request, pk):
    return _section_delete(request, FINISHINGS, pk)


@admin_required
def motifs(request):
    return _section_list(request, MOTIFS)


@admin_required
def motif_edit(request, pk=None):
    return _section_edit(request, MOTIFS, pk)


@require_POST
@admin_required
def motif_delete(request, pk):
    return _section_delete(request, MOTIFS, pk)


@admin_required
def categories(request):
    return _section_list(request, CATEGORIES)


@admin_required
def category_edit(request, pk=None):
    return _section_edit(request, CATEGORIES, pk)


@require_POST
@admin_required
def category_delete(request, pk):
    return _section_delete(request, CATEGORIES, pk)


@admin_required
def fonts(request):
    return _section_list(request, FONTS)


@admin_required
def font_edit(request, pk=None):
    return _section_edit(request, FONTS, pk)


@require_POST
@admin_required
def font_delete(request, pk):
    return _section_delete(request, FONTS, pk)


# --- Farbpalette ------------------------------------------------------------------


@admin_required
def colors(request):
    return _section_list(request, COLORS)


@admin_required
def color_edit(request, pk=None):
    return _section_edit(request, COLORS, pk)


@require_POST
@admin_required
def color_delete(request, pk):
    return _section_delete(request, COLORS, pk)


# --- Merkmalsvorlagen ------------------------------------------------------------


@admin_required
def attribute_templates(request):
    return _section_list(request, ATTRIBUTE_TEMPLATES)


@admin_required
def attribute_template_edit(request, pk=None):
    return _section_edit(request, ATTRIBUTE_TEMPLATES, pk)


@require_POST
@admin_required
def attribute_template_delete(request, pk):
    return _section_delete(request, ATTRIBUTE_TEMPLATES, pk)


# --- Merkmale eines Artikels ---------------------------------------------------------


def _attributes_url(pk):
    return reverse("backoffice:product_attributes", args=[pk])


@admin_required
def product_attribute_edit(request, pk, attribute_pk=None):
    """Merkmal eines Artikels mit seinen Werten, Aufpreisen und Reihenfolge; danach Varianten neu."""
    product = _get_product(pk)
    attribute = get_object_or_404(Attribute, pk=attribute_pk, product=product) if attribute_pk else None
    form = ProductAttributeForm(product, request.POST or None, instance=attribute)
    formset = AttributeValueFormSet(request.POST or None, instance=attribute or Attribute(product=product), prefix="values")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        new_values = form.cleaned_data["new_values"]
        if not new_values and not any(
            f.cleaned_data and not f.cleaned_data.get("DELETE") for f in formset.forms
        ):
            form.add_error("new_values", "Bitte mindestens einen Wert angeben.")
        else:
            try:
                with transaction.atomic():
                    attribute = form.save()
                    formset.instance = attribute
                    formset.save()
                    add_values(product, attribute.name, new_values)
                    sync_variants(product)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(
                    request, f"Merkmal „{attribute}“ gespeichert, {product.variants.filter(is_available=True).count()} Varianten."
                )
                return redirect(_attributes_url(pk))
    context = {"product": product, "attribute": attribute, "form": form, "formset": formset}
    return render(request, "backoffice/catalog/product_attribute_form.html", context)


@require_POST
@admin_required
def product_attribute_delete(request, pk, attribute_pk):
    product = _get_product(pk)
    attribute = get_object_or_404(Attribute, pk=attribute_pk, product=product)
    with transaction.atomic():
        attribute.delete()
        sync_variants(product)
    messages.success(request, f"Merkmal „{attribute}“ gelöscht.")
    return redirect(_attributes_url(pk))


@require_POST
@admin_required
def product_attribute_template(request, pk):
    """Merkmalsvorlage übernehmen: Werte werden in das gleichnamige Merkmal des Artikels kopiert."""
    product = _get_product(pk)
    template = AttributeTemplate.objects.filter(pk=request.POST.get("template") or 0).first()
    if template is None:
        messages.error(request, "Bitte eine Vorlage auswählen.")
        return redirect(_attributes_url(pk))
    try:
        attribute, added = apply_template(product, template)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Vorlage „{template}“ übernommen: {added} Werte bei „{attribute}“ hinzugefügt.")
    return redirect(_attributes_url(pk))


@require_POST
@admin_required
def product_attribute_copy(request, pk):
    """Merkmale samt Werten und Aufpreisen von einem anderen Artikel übernehmen."""
    product = _get_product(pk)
    source = Product.objects.exclude(pk=pk).filter(pk=request.POST.get("source") or 0).first()
    if source is None:
        messages.error(request, "Bitte einen Artikel auswählen.")
        return redirect(_attributes_url(pk))
    try:
        added = copy_attributes(product, source)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Merkmale von „{source}“ übernommen: {added} Werte hinzugefügt.")
    return redirect(_attributes_url(pk))


# --- Artikel -------------------------------------------------------------------


@admin_required
def products(request):
    """Artikel gruppiert nach Kategorie, in derselben Reihenfolge wie im Shop (ohne Kategorie am Ende)."""
    items = (
        Product.objects.select_related("category", "supplier", "shipper")
        .annotate(variant_count=Count("variants"))
        .order_by("sort_order", "name")
    )
    by_category = {}
    for product in items:
        by_category.setdefault(product.category_id, []).append(product)
    groups = [(c, by_category[c.pk]) for c in Category.objects.all() if c.pk in by_category]
    if None in by_category:
        groups.append((None, by_category[None]))
    return render(request, "backoffice/catalog/products.html", {"groups": groups, "has_products": bool(by_category)})


@admin_required
def product_create(request):
    if not Supplier.objects.exists():
        messages.info(request, "Lege zuerst einen Lieferanten an.")
        return redirect("backoffice:supplier_create")
    form = ProductForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        product = form.save()
        sync_variants(product)
        messages.success(request, f"„{product}“ wurde angelegt. Lege jetzt die Merkmale an.")
        return redirect("backoffice:product_attributes", pk=product.pk)
    return render(request, "backoffice/catalog/product_create.html", {"form": form})


# Unterseiten eines Artikels: (Schlüssel, Reiter, URL-Name)
PRODUCT_TABS = [
    ("daten", "Artikeldaten", "product_edit"),
    ("merkmale", "Merkmale & Aufpreise", "product_attributes"),
    ("veredelung", "Veredelung", "product_finishings"),
    ("varianten", "Varianten", "product_variants"),
    ("bilder", "Bilder", "product_images"),
    ("personalisierung", "Personalisierung", "product_personalization"),
]


def _product_page(request, product, tab, context=None, status=200):
    """Eine Unterseite des Artikels mit Kopfzeile und Reitern (mit Anzahl, wo sinnvoll)."""
    counts = {
        "merkmale": product.attributes.count(),
        "veredelung": product.finishings.count(),
        "varianten": product.variants.count(),
        "bilder": product.images.count(),
        "personalisierung": product.personalization_fields.count(),
    }
    tabs = [(key, label, url_name, counts.get(key)) for key, label, url_name in PRODUCT_TABS]
    title = next(label for key, label, _ in PRODUCT_TABS if key == tab)
    context = {"product": product, "tab": tab, "tab_title": title, "tabs": tabs, **(context or {})}
    return render(request, f"backoffice/catalog/product/{tab}.html", context, status=status)


def _get_product(pk):
    return get_object_or_404(Product.objects.select_related("supplier", "shipper", "category"), pk=pk)


@admin_required
def product_edit(request, pk):
    """Unterseite Artikeldaten."""
    product = _get_product(pk)
    form = ProductForm(request.POST or None, request.FILES or None, instance=product)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Artikeldaten gespeichert.")
        return redirect("backoffice:product_edit", pk=pk)
    return _product_page(request, product, "daten", {"form": form})


@admin_required
def product_attributes(request, pk):
    """Unterseite Merkmale & Aufpreise; bearbeitet wird je Merkmal (product_attribute_edit)."""
    product = _get_product(pk)
    return _product_page(request, product, "merkmale", {
        "attributes": product.attributes.prefetch_related("values"),
        "attribute_templates": AttributeTemplate.objects.all(),
        "copy_sources": Product.objects.exclude(pk=product.pk).filter(attributes__isnull=False).distinct(),
        "variant_count": product.variants.count(),
    })


@admin_required
def product_finishings(request, pk):
    """Unterseite Veredelung: welche Veredelungen der Artikel anbietet, mit Aufpreisen."""
    product = _get_product(pk)
    formset = ProductFinishingFormSet(request.POST or None, instance=product, prefix="finishings")
    if request.method == "POST" and formset.is_valid():
        before = design_services.finishing_signature(product)
        formset.save()
        message = "Veredelung gespeichert."
        if design_services.finishing_signature(product) != before:
            # Die Designbilder zeigen die Veredelungen des Artikels: neu erzeugen
            count = design_services.regenerate_product(product)
            if count:
                message += f" {count} Designbild{'er' if count != 1 else ''} neu erzeugt."
        messages.success(request, message)
        return redirect("backoffice:product_finishings", pk=pk)
    return _product_page(request, product, "veredelung", {
        "finishing_formset": formset, "has_finishings": Finishing.objects.exists(),
    })


@admin_required
def product_variants(request, pk):
    """Unterseite Varianten: Lieferbarkeit, Artikelnummer und fester Preis je Kombination."""
    product = _get_product(pk)
    variants = product.variants.prefetch_related("values")
    formset = VariantFormSet(request.POST or None, queryset=variants, prefix="variants")
    if request.method == "POST" and formset.is_valid():
        formset.save()
        messages.success(request, "Varianten gespeichert.")
        return redirect("backoffice:product_variants", pk=pk)
    surcharges = value_surcharges(product)
    rows = [(f, f.instance.label, variant_price(product, f.instance, surcharges)) for f in formset]
    return _product_page(request, product, "varianten", {"variant_formset": formset, "variant_rows": rows})


@admin_required
def product_images(request, pk):
    """Unterseite Bilder: Liste mit Einstellungen je Bild, Hochladen eines oder mehrerer Bilder."""
    product = _get_product(pk)
    form = ProductImageUploadForm(product, request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        count = len(form.save())
        messages.success(request, "Bild hinzugefügt." if count == 1 else f"{count} Bilder hinzugefügt.")
        return redirect("backoffice:product_images", pk=pk)
    images = product.images.prefetch_related("restrict_to__attribute").select_related("design")
    return _product_page(request, product, "bilder", {
        "image_form": form,
        "image_rows": [(img, ProductImageEditForm(product, instance=img, prefix=f"img{img.pk}")) for img in images],
    })


@admin_required
def product_personalization(request, pk):
    """Unterseite Personalisierung: Regeln je Feld, wo es im Design steht und was noch fehlt."""
    product = _get_product(pk)
    return _product_page(request, product, "personalisierung", {
        "overview": design_services.personalization_overview(product),
    })


@require_POST
@admin_required
def product_delete(request, pk):
    product = _get_product(pk)
    try:
        product.delete()
    except ProtectedError:
        messages.error(request, f"„{product}“ wurde bereits bestellt und kann nicht gelöscht werden. Deaktiviere ihn stattdessen.")
        return redirect("backoffice:product_edit", pk=pk)
    messages.success(request, f"„{product}“ wurde gelöscht.")
    return redirect("backoffice:products")


# --- Personalisierung ------------------------------------------------------------


@admin_required
def personalization_edit(request, pk, field_pk=None):
    """Regeln einer Personalisierung; Schrift, Farbe und Lage legen Textebenen im Designer fest."""
    product = _get_product(pk)
    field = get_object_or_404(PersonalizationField, pk=field_pk, product=product) if field_pk else PersonalizationField(product=product)
    form = PersonalizationFieldForm(request.POST or None, instance=field)
    if request.method == "POST" and form.is_valid():
        field = form.save()
        messages.success(request, f"Personalisierung „{field}“ gespeichert.")
        return redirect("backoffice:personalization_edit", pk=pk, field_pk=field.pk)
    overview = None
    if field.pk:
        overview = next(o for o in design_services.personalization_overview(product) if o["field"].pk == field.pk)
    return render(
        request,
        "backoffice/catalog/personalization_form.html",
        {"product": product, "field": field, "form": form, "overview": overview,
         "test_text": request.GET.get("text") or field.placeholder},
    )


@require_POST
@admin_required
def personalization_delete(request, pk, field_pk):
    product = _get_product(pk)
    field = get_object_or_404(PersonalizationField, pk=field_pk, product=product)
    try:
        field.delete()
    except RestrictedError:
        messages.error(
            request,
            f"„{field}“ wird noch in Designs verwendet und kann nicht gelöscht werden. "
            "Löse zuerst im Designer die Verknüpfung der Textebenen.",
        )
        return redirect("backoffice:personalization_edit", pk=pk, field_pk=field.pk)
    messages.success(request, f"Personalisierung „{field}“ gelöscht.")
    return redirect("backoffice:product_personalization", pk=pk)


@admin_required
def personalization_preview(request, pk, field_pk):
    """Artikel mit Testtext, so wie er in Bestellungen und Listen erscheint (vom Server gezeichnet)."""
    product = _get_product(pk)
    field = get_object_or_404(PersonalizationField, pk=field_pk, product=product)
    try:
        text = clean_text(field, request.GET.get("text") or field.placeholder)
    except ValidationError as error:
        return HttpResponse("; ".join(error.messages), status=400, content_type="text/plain; charset=utf-8")
    image = design_services.personalized_image(product, [], {field.pk: text}, field=field, max_size=800)
    if image is None:
        raise Http404
    return HttpResponse(image, content_type="image/jpeg")


# --- Reihenfolge ------------------------------------------------------------------


@require_POST
@admin_required
def reorder(request, kind):
    """Neue Reihenfolge einer Liste nach Drag & Drop, sofort gespeichert. Anfrage: {"ids": [...]}."""
    try:
        ids = json.loads(request.body or b"{}")["ids"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "error": "Ungültige Anfrage."}, status=400)
    product = None
    if kind == "product-finishings" and isinstance(ids, list) and ids:
        # Die erste Veredelung bestimmt die Designbilder: bei Wechsel neu erzeugen
        product = Product.objects.filter(finishings__pk=ids[0]).first()
        before = design_services.finishing_signature(product) if product else None
    try:
        ordering.reorder(kind, ids)
    except ordering.ReorderError as error:
        return JsonResponse({"ok": False, "error": str(error)}, status=400)
    message = "Reihenfolge gespeichert."
    if product and design_services.finishing_signature(product) != before:
        count = design_services.regenerate_product(product)
        if count:
            message += f" {count} Designbild{'er' if count != 1 else ''} neu erzeugt."
    return JsonResponse({"ok": True, "message": message})


ALPHABETICAL_TARGETS = {"categories": ("backoffice:categories", "Kategorien"), "products": ("backoffice:products", "Artikel")}


@require_POST
@admin_required
def sort_alphabetically(request, kind):
    """Knopf „Alphabetisch sortieren“: Kategorien bzw. Artikel (je Kategorie) nach Namen ordnen."""
    if kind not in ALPHABETICAL_TARGETS:
        raise Http404
    url_name, label = ALPHABETICAL_TARGETS[kind]
    ordering.sort_alphabetically(kind)
    messages.success(request, f"{label} alphabetisch sortiert.")
    return redirect(url_name)


# --- Artikelbilder -------------------------------------------------------------


def _get_image(product_pk, image_pk):
    product = _get_product(product_pk)
    return product, get_object_or_404(ProductImage, pk=image_pk, product=product)


@require_POST
@admin_required
def product_image_edit(request, pk, image_pk):
    """Einstellungen eines Bilds speichern. Die Bilderseite speichert per fetch (Antwort JSON), damit
    ungespeicherte Änderungen an anderen Bildern erhalten bleiben; ohne JavaScript wie gewohnt mit Reload."""
    product, image = _get_image(pk, image_pk)
    form = ProductImageEditForm(product, request.POST, instance=image, prefix=f"img{image.pk}")
    wants_json = "application/json" in request.headers.get("Accept", "")
    if form.is_valid():
        form.save()
        if wants_json:
            return JsonResponse({"ok": True})
        messages.success(request, "Bild gespeichert.")
    else:
        if wants_json:
            errors = {form[name].html_name if name in form.fields else "": list(messages_)
                      for name, messages_ in form.errors.items()}
            return JsonResponse({"ok": False, "errors": errors}, status=400)
        messages.error(request, "Das Bild konnte nicht gespeichert werden.")
    return redirect("backoffice:product_images", pk=pk)


@require_POST
@admin_required
def product_image_delete(request, pk, image_pk):
    _, image = _get_image(pk, image_pk)
    image.delete()  # Dateien räumt catalog.signals auf
    messages.success(request, "Bild gelöscht.")
    return redirect("backoffice:product_images", pk=pk)
