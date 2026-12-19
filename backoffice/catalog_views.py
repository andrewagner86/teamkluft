"""Katalogpflege für Mandanten-Admins: Lieferanten, Kategorien, Merkmale, Artikel."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from django.http import HttpResponse
from django.urls import reverse

from catalog.forms import (
    AttributeForm,
    AttributeValueFormSet,
    CategoryForm,
    FontForm,
    PersonalizationColorFormSet,
    PersonalizationFieldForm,
    ProductForm,
    ProductImageEditForm,
    ProductImageForm,
    ProductOptionsForm,
    SupplierForm,
    VariantFormSet,
)
from catalog.models import Attribute, Category, Font, PersonalizationField, Product, ProductImage, Supplier
from catalog.personalization import clean_text, render_preview
from catalog.services import preview_image_for, sync_variants, variant_price

from .decorators import tenant_admin_required


# --- Einfache Stammdaten (Lieferanten, Kategorien) ----------------------------


def _simple_list(request, model, form_class, template, title, url_prefix, list_name, pk=None):
    """Liste mit Formular zum Anlegen bzw. Bearbeiten auf derselben Seite.

    URL-Namen: backoffice:<list_name>, backoffice:<url_prefix>_edit, backoffice:<url_prefix>_delete
    """
    list_url = f"backoffice:{list_name}"
    instance = get_object_or_404(model.objects, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        messages.success(request, f"„{obj}“ wurde gespeichert.")
        return redirect(list_url)
    objects = model.objects.annotate(product_count=Count("products"))
    urls = {"list_url": list_url, "edit_url": f"backoffice:{url_prefix}_edit", "delete_url": f"backoffice:{url_prefix}_delete"}
    return render(request, template, {"objects": objects, "form": form, "editing": instance, "title": title, **urls})


def _simple_delete(request, model, pk, redirect_to):
    obj = get_object_or_404(model.objects, pk=pk)
    try:
        obj.delete()
        messages.success(request, f"„{obj}“ wurde gelöscht.")
    except ProtectedError:
        messages.error(request, f"„{obj}“ wird noch von Artikeln verwendet und kann nicht gelöscht werden.")
    return redirect(redirect_to)


@tenant_admin_required
def suppliers(request, pk=None):
    return _simple_list(
        request, Supplier, SupplierForm, "backoffice/catalog/suppliers.html", "Lieferanten", "supplier", "suppliers", pk
    )


@require_POST
@tenant_admin_required
def supplier_delete(request, pk):
    return _simple_delete(request, Supplier, pk, "backoffice:suppliers")


@tenant_admin_required
def categories(request, pk=None):
    return _simple_list(
        request, Category, CategoryForm, "backoffice/catalog/categories.html", "Kategorien", "category", "categories", pk
    )


@require_POST
@tenant_admin_required
def category_delete(request, pk):
    return _simple_delete(request, Category, pk, "backoffice:categories")


# --- Merkmale ------------------------------------------------------------------


@tenant_admin_required
def attributes(request):
    items = Attribute.objects.prefetch_related("values")
    return render(request, "backoffice/catalog/attributes.html", {"attributes": items})


@tenant_admin_required
def attribute_edit(request, pk=None):
    attribute = get_object_or_404(Attribute.objects, pk=pk) if pk else Attribute()
    form = AttributeForm(request.POST or None, instance=attribute)
    formset = AttributeValueFormSet(request.POST or None, instance=attribute, prefix="values")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        try:
            with transaction.atomic():
                attribute = form.save()
                formset.instance = attribute
                formset.save()
        except ProtectedError:
            messages.error(request, "Ein Wert wird noch von Artikeln verwendet. Entferne ihn dort zuerst.")
        else:
            messages.success(request, f"Merkmal „{attribute}“ wurde gespeichert.")
            return redirect("backoffice:attributes")
    return render(request, "backoffice/catalog/attribute_form.html", {"form": form, "formset": formset, "attribute": attribute})


@require_POST
@tenant_admin_required
def attribute_delete(request, pk):
    return _simple_delete(request, Attribute, pk, "backoffice:attributes")


# --- Artikel -------------------------------------------------------------------


@tenant_admin_required
def products(request):
    items = Product.objects.select_related("category", "supplier").annotate(variant_count=Count("variants"))
    return render(request, "backoffice/catalog/products.html", {"products": items})


@tenant_admin_required
def product_create(request):
    if not Supplier.objects.exists():
        messages.info(request, "Lege zuerst einen Lieferanten an.")
        return redirect("backoffice:suppliers")
    form = ProductForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        product = form.save()
        sync_variants(product)
        messages.success(request, f"„{product}“ wurde angelegt. Wähle jetzt die Merkmale aus.")
        return redirect("backoffice:product_edit", pk=product.pk)
    return render(request, "backoffice/catalog/product_create.html", {"form": form})


def _product_page(request, product, **forms):
    """Artikelseite mit allen Bereichen; einzelne Formulare können mit Fehlern übergeben werden."""
    variants = product.variants.prefetch_related("values")
    surcharges = {o.value_id: o.surcharge for o in product.options.all()}
    variant_formset = forms.get("variant_formset") or VariantFormSet(queryset=variants, prefix="variants")
    variant_rows = [(f, f.instance.label, variant_price(product, f.instance, surcharges)) for f in variant_formset]
    images = product.images.prefetch_related("restrict_to__attribute")
    context = {
        "product": product,
        "form": forms.get("form") or ProductForm(instance=product),
        "options_form": forms.get("options_form") or ProductOptionsForm(product),
        "variant_formset": variant_formset,
        "variant_rows": variant_rows,
        "image_form": forms.get("image_form") or ProductImageForm(product),
        "image_rows": [(img, ProductImageEditForm(product, instance=img, prefix=f"img{img.pk}")) for img in images],
        "personalization_fields": product.personalization_fields.select_related("font").prefetch_related("colors"),
    }
    return render(request, "backoffice/catalog/product_edit.html", context)


def _get_product(pk):
    return get_object_or_404(Product.objects.select_related("supplier", "category"), pk=pk)


@tenant_admin_required
def product_edit(request, pk):
    product = _get_product(pk)
    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, "Artikeldaten gespeichert.")
            return redirect("backoffice:product_edit", pk=pk)
        return _product_page(request, product, form=form)
    return _product_page(request, product)


@require_POST
@tenant_admin_required
def product_options(request, pk):
    product = _get_product(pk)
    form = ProductOptionsForm(product, request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                form.save()
                sync_variants(product)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Merkmale gespeichert, {product.variants.count()} Varianten.")
            return redirect("backoffice:product_edit", pk=pk)
    return _product_page(request, product, options_form=form)


@require_POST
@tenant_admin_required
def product_variants(request, pk):
    product = _get_product(pk)
    formset = VariantFormSet(request.POST, queryset=product.variants.prefetch_related("values"), prefix="variants")
    if formset.is_valid():
        formset.save()
        messages.success(request, "Varianten gespeichert.")
        return redirect("backoffice:product_edit", pk=pk)
    return _product_page(request, product, variant_formset=formset)


@require_POST
@tenant_admin_required
def product_delete(request, pk):
    product = _get_product(pk)
    try:
        product.delete()
    except ProtectedError:
        messages.error(request, f"„{product}“ wurde bereits bestellt und kann nicht gelöscht werden. Deaktiviere ihn stattdessen.")
        return redirect("backoffice:product_edit", pk=pk)
    messages.success(request, f"„{product}“ wurde gelöscht.")
    return redirect("backoffice:products")


# --- Schriften -------------------------------------------------------------------


@tenant_admin_required
def fonts(request):
    form = FontForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        font = form.save()
        messages.success(request, f"Schrift „{font}“ wurde hochgeladen.")
        return redirect("backoffice:fonts")
    items = Font.objects.annotate(field_count=Count("fields"))
    return render(request, "backoffice/catalog/fonts.html", {"fonts": items, "form": form})


@require_POST
@tenant_admin_required
def font_delete(request, pk):
    font = get_object_or_404(Font.objects, pk=pk)
    try:
        font.delete()
    except ProtectedError:
        messages.error(request, f"„{font}“ wird noch für Personalisierungen verwendet.")
    else:
        font.file.delete(save=False)
        messages.success(request, f"„{font}“ wurde gelöscht.")
    return redirect("backoffice:fonts")


# --- Personalisierung ------------------------------------------------------------


@tenant_admin_required
def personalization_edit(request, pk, field_pk=None):
    product = _get_product(pk)
    if not Font.objects.exists():
        messages.info(request, "Lade zuerst eine Schrift hoch.")
        return redirect("backoffice:fonts")
    field = get_object_or_404(PersonalizationField, pk=field_pk, product=product) if field_pk else PersonalizationField(product=product)
    form = PersonalizationFieldForm(request.POST or None, instance=field)
    formset = PersonalizationColorFormSet(request.POST or None, instance=field, prefix="colors")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            field = form.save()
            formset.instance = field
            formset.save()
        messages.success(request, f"Personalisierung „{field}“ gespeichert.")
        return redirect("backoffice:personalization_edit", pk=pk, field_pk=field.pk)
    preview_image = preview_image_for(product, [])
    return render(
        request,
        "backoffice/catalog/personalization_form.html",
        {"product": product, "field": field, "form": form, "formset": formset, "preview_image": preview_image},
    )


@require_POST
@tenant_admin_required
def personalization_delete(request, pk, field_pk):
    product = _get_product(pk)
    field = get_object_or_404(PersonalizationField, pk=field_pk, product=product)
    field.delete()
    messages.success(request, f"Personalisierung „{field}“ gelöscht.")
    return redirect(reverse("backoffice:product_edit", args=[pk]) + "#personalisierung")


@tenant_admin_required
def personalization_preview(request, pk, field_pk):
    """Serverseitig gezeichnete Vorschau, wie sie später in Bestätigungen und Listen erscheint."""
    product = _get_product(pk)
    field = get_object_or_404(PersonalizationField.objects.select_related("font"), pk=field_pk, product=product)
    try:
        text = clean_text(field, request.GET.get("text", "Mustermann"))
    except ValidationError as error:
        return HttpResponse("; ".join(error.messages), status=400, content_type="text/plain; charset=utf-8")
    colors = {c.hex.lower(): c.hex for c in field.colors.all()}
    color = colors.get(request.GET.get("color", "").lower()) or next(iter(colors.values()), "#000000")
    image = preview_image_for(product, [int(v) for v in request.GET.getlist("value") if v.isdigit()])
    png = render_preview(field, text, color, image.image.path if image else None)
    return HttpResponse(png, content_type="image/png")


# --- Artikelbilder -------------------------------------------------------------


@require_POST
@tenant_admin_required
def product_image_add(request, pk):
    product = _get_product(pk)
    form = ProductImageForm(product, request.POST, request.FILES)
    if form.is_valid():
        form.save()
        messages.success(request, "Bild hinzugefügt.")
        return redirect("backoffice:product_edit", pk=pk)
    return _product_page(request, product, image_form=form)


def _get_image(product_pk, image_pk):
    product = _get_product(product_pk)
    return product, get_object_or_404(ProductImage, pk=image_pk, product=product)


@require_POST
@tenant_admin_required
def product_image_edit(request, pk, image_pk):
    product, image = _get_image(pk, image_pk)
    form = ProductImageEditForm(product, request.POST, instance=image, prefix=f"img{image.pk}")
    if form.is_valid():
        form.save()
        messages.success(request, "Bild gespeichert.")
    else:
        messages.error(request, "Das Bild konnte nicht gespeichert werden.")
    return redirect("backoffice:product_edit", pk=pk)


@require_POST
@tenant_admin_required
def product_image_delete(request, pk, image_pk):
    _, image = _get_image(pk, image_pk)
    image.image.delete(save=False)
    image.delete()
    messages.success(request, "Bild gelöscht.")
    return redirect("backoffice:product_edit", pk=pk)
