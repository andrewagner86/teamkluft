"""Verwaltung: Textildesigner für Artikelbilder."""

import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from PIL import Image

from backoffice.decorators import admin_required
from catalog.models import Color, Font, Product, ProductImage
from catalog.personalization import allowed_description

from . import render as renderer
from . import services
from .models import Design, Motif

SOURCE_MAX = 1000  # Kantenlänge der Quellbilder für die Live-Ansicht im Browser


def _image(pk, image_pk):
    return get_object_or_404(ProductImage.objects.select_related("product"), pk=image_pk, product_id=pk)


def _design(pk, image_pk):
    return get_object_or_404(Design.objects.select_related("image__product"), image__pk=image_pk, image__product_id=pk)


def _payload(request):
    try:
        return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


@require_POST
@admin_required
def design_start(request, pk, image_pk):
    design = services.start_design(_image(pk, image_pk))
    return redirect("backoffice:design_editor", pk=pk, image_pk=design.image_id)


def _shown(resolved):
    return {"hex": resolved.hex, "cmyk": resolved.cmyk, "code": resolved.code}


@admin_required
def design_editor(request, pk, image_pk):
    design = _design(pk, image_pk)
    product = design.image.product
    with design.template.open("rb") as handle, Image.open(handle) as template:
        width, height = template.size
    finishings = list(product.finishings.select_related("finishing"))
    finishing_ids = [choice.finishing_id for choice in finishings]
    # Schrift, die eine Personalisierung auf anderen Bildern schon hat: Vorschlag für neue Ebenen
    used_fonts = {}
    for layer in services.personalization_layers(product).exclude(design=design):
        used_fonts.setdefault(layer.personalization_id, layer.font_id)
    data = {
        "template": {"url": design.template.url, "width": width, "height": height},
        "motifs": [{"id": m.pk, "name": m.name, "url": m.image.url} for m in Motif.objects.all()],
        "fonts": [{"id": f.pk, "name": f.name} for f in Font.objects.all()],
        # Nur Farben, die es bei allen Veredelungen des Artikels gibt (ohne Veredelung: alle mit einer);
        # CMYK und Code der ersten Veredelung
        "palette": [
            {"id": c.pk, "name": c.name, **_shown(c.resolve(finishing_ids[0] if finishing_ids else None))}
            for c in Color.objects.prefetch_related("shades")
            if all(c.allowed_for(f) for f in finishing_ids or [None])
        ],
        "personalizations": [
            {"id": f.pk, "label": f.label, "placeholder": f.placeholder, "font": used_fonts.get(f.pk),
             "rules": allowed_description(f)}
            for f in product.personalization_fields.all()
        ],
        "layers": [
            {
                "kind": layer.kind, "motif": layer.motif_id, "font": layer.font_id, "text": layer.text,
                "color": layer.color, "cmyk": layer.cmyk, "paletteColor": layer.palette_color_id,
                "personalization": layer.personalization_id, "corners": layer.corners, "visible": layer.visible,
            }
            for layer in design.layers.all()
        ],
        "urls": {
            "source": reverse("backoffice:design_source"),
            "preview": reverse("backoffice:design_preview", args=[pk, image_pk]),
            "save": reverse("backoffice:design_save", args=[pk, image_pk]),
            "personalization": reverse("backoffice:design_personalization_create", args=[pk]),
            "personalizationList": reverse("backoffice:product_personalization", args=[pk]),
        },
    }
    context = {
        "design": design,
        "product": product,
        "data": data,
        "finishings": finishings,
    }
    return render(request, "backoffice/designer/editor.html", context)


@require_POST
@admin_required
def design_save(request, pk, image_pk):
    design = _design(pk, image_pk)
    try:
        values = services.parse_layers(_payload(request), design.image.product)
        image = services.save_design(design, values)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    return JsonResponse({"ok": True, "image": image.small_url})


@require_POST
@admin_required
def design_preview(request, pk, image_pk):
    """Ungespeicherter Stand mit Veredelungseffekten, verkleinert."""
    design = _design(pk, image_pk)
    payload = _payload(request)
    try:
        values = services.parse_layers(payload, design.image.product)
    except ValidationError as error:
        return HttpResponseBadRequest(" ".join(error.messages))
    choice = services.finishing_choice(design.image.product, payload.get("finishing"))
    image = services.render_design(
        design, values, max_size=services.PREVIEW_SIZE, min_size=services.PREVIEW_SIZE, choice=choice,
        personal=services.PLACEHOLDER,
    )
    return HttpResponse(renderer.encode(image), content_type="image/jpeg")


@require_POST
@admin_required
def design_remove(request, pk, image_pk):
    services.remove_design(_design(pk, image_pk))
    messages.success(request, "Design entfernt, das ursprüngliche Foto ist wieder zu sehen.")
    return redirect("backoffice:product_images", pk=pk)


@require_POST
@admin_required
def personalization_create(request, pk):
    """Neue Personalisierung aus dem Designer („+ Neue Personalisierung …“), Antwort als JSON."""
    product = get_object_or_404(Product, pk=pk)
    payload = _payload(request) or {}
    try:
        field = services.create_personalization(product, payload.get("label"))
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    return JsonResponse({"id": field.pk, "label": field.label, "placeholder": field.placeholder, "font": None,
                         "rules": allowed_description(field)})


@admin_required
def design_source(request):
    """Quellbild einer Ebene für die Live-Ansicht: Text in einer Schrift oder eingefärbtes Motiv."""
    color = request.GET.get("color", "")
    if color and not (len(color) == 7 and color.startswith("#")):
        return HttpResponseBadRequest("Ungültige Farbe.")
    try:
        if request.GET.get("font"):
            font = get_object_or_404(Font, pk=int(request.GET["font"]))
            text = " ".join(request.GET.get("text", "").split())[:200] or " "
            # line=1: personalisierbarer Text, als ganze Zeile (gleiche Höhe für jeden Namen)
            image = renderer.text_source(text, font.file.path, line=request.GET.get("line") == "1")
            color = color or "#000000"
        else:
            motif = get_object_or_404(Motif, pk=int(request.GET.get("motif", "")))
            with motif.image.open("rb") as handle:
                image = Image.open(handle).convert("RGBA")
    except ValueError:
        return HttpResponseBadRequest("Ungültige Angaben.")
    image = renderer.tint(image, color)
    image.thumbnail((SOURCE_MAX, SOURCE_MAX), Image.Resampling.LANCZOS)
    response = HttpResponse(renderer.encode(image, "PNG"), content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    return response
