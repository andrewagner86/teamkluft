"""Designs anlegen, Ebenen aus dem Editor übernehmen und die fertigen Artikelbilder erzeugen.

Personalisierbare Textebenen (Layer.personalization) zeigen die fertigen Artikelbilder nicht; sie
erscheinen in der Vorschau des Designers mit ihrem Platzhalter und im Shop bzw. in Bestelllisten
mit dem eingegebenen Namen (personal=… in specs_for).
"""

import math
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image

from catalog.colors import format_cmyk, parse_cmyk
from catalog.models import Color, Finishing, FinishingImage, Font, PersonalizationField

from . import render
from .models import Design, Layer, Motif

MAX_LAYERS = 30
PREVIEW_SIZE = 1200
PLACEHOLDER = "placeholder"  # personal=PLACEHOLDER: personalisierbare Texte mit ihrem Platzhalter zeigen


# --- Design anlegen und entfernen ------------------------------------------------------


@transaction.atomic
def start_design(product_image):
    """Das bisherige Foto wird zur Vorlage; das Artikelbild bleibt, bis etwas gestaltet ist, unverändert."""
    existing = Design.objects.filter(image=product_image).first()
    if existing:
        return existing
    design = Design(image=product_image)
    with product_image.image.open("rb") as handle:
        design.template.save(Path(product_image.image.name).name, ContentFile(handle.read()), save=False)
    design.save()
    return design


@transaction.atomic
def remove_design(design):
    """Stellt das ursprüngliche Foto wieder her und löscht das Design."""
    image = design.image
    with design.template.open("rb") as handle:
        image.image.save(Path(design.template.name).name, ContentFile(handle.read()), save=True)
    image.finishing_images.all().delete()
    design.delete()


# --- Ebenen aus dem Editor --------------------------------------------------------------


def _corners(value):
    if not (isinstance(value, list) and len(value) == 4):
        raise ValidationError("Jede Ebene braucht vier Eckpunkte.")
    points = []
    for point in value:
        if not (isinstance(point, list) and len(point) == 2 and all(isinstance(v, (int, float)) for v in point)):
            raise ValidationError("Ungültiger Eckpunkt.")
        if not all(math.isfinite(v) and -2 <= v <= 3 for v in point):
            raise ValidationError("Ein Eckpunkt liegt weit außerhalb des Bildes.")
        points.append([round(float(point[0]), 5), round(float(point[1]), 5)])
    return points


def parse_layers(payload, product):
    """Ebenen aus dem JSON des Editors prüfen → Liste von Feldwerten für Layer.

    Motive und Schriften müssen existieren. Die Veredelung legt der Artikel fest, nicht die Ebene.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("layers"), list):
        raise ValidationError("Ungültige Daten.")
    entries = payload["layers"]
    if len(entries) > MAX_LAYERS:
        raise ValidationError(f"Höchstens {MAX_LAYERS} Ebenen.")
    motifs = {m.pk: m for m in Motif.objects.filter(pk__in=[e.get("motif") for e in entries if isinstance(e, dict)])}
    fonts = {f.pk: f for f in Font.objects.filter(pk__in=[e.get("font") for e in entries if isinstance(e, dict)])}
    fields = {f.pk: f for f in PersonalizationField.objects.filter(product=product)}
    first = product.finishings.first()
    first_finishing = first.finishing_id if first else None
    palette = {
        c.pk: c
        for c in Color.objects.prefetch_related("shades").filter(
            pk__in=[e.get("paletteColor") for e in entries if isinstance(e, dict) and isinstance(e.get("paletteColor"), int)]
        )
    }
    result = []
    for number, entry in enumerate(entries, 1):
        try:
            if not isinstance(entry, dict):
                raise ValidationError("Ungültige Daten.")
            kind = entry.get("kind")
            values = {
                "kind": kind,
                "corners": _corners(entry.get("corners")),
                "visible": bool(entry.get("visible", True)),
                "sort_order": number,
                "motif": None,
                "font": None,
                "text": "",
                "personalization": None,
            }
            if kind == Layer.Kind.MOTIF:
                values["motif"] = motifs.get(entry.get("motif"))
                if values["motif"] is None:
                    raise ValidationError("Motiv nicht gefunden.")
            elif kind == Layer.Kind.TEXT:
                text = " ".join(str(entry.get("text", "")).split())
                if not text or len(text) > 200:
                    raise ValidationError("Text fehlt oder ist zu lang (höchstens 200 Zeichen).")
                values["text"] = text
                values["font"] = fonts.get(entry.get("font"))
                if values["font"] is None:
                    raise ValidationError("Schrift nicht gefunden.")
                if entry.get("personalization") is not None:
                    values["personalization"] = fields.get(entry.get("personalization"))
                    if values["personalization"] is None:
                        raise ValidationError("Personalisierung gehört nicht zu diesem Artikel.")
            else:
                raise ValidationError("Unbekannte Ebenenart.")
            color = str(entry.get("color") or "").lower()
            if color and not (len(color) == 7 and color[0] == "#" and all(c in "0123456789abcdef" for c in color[1:])):
                raise ValidationError("Ungültige Farbe.")
            if kind == Layer.Kind.TEXT and not color:
                color = "#000000"
            values["color"] = color
            values["cmyk"] = format_cmyk(parse_cmyk(entry.get("cmyk"))) if color else ""
            values["palette_color"] = None
            if color and entry.get("paletteColor") is not None:
                # Farbe aus der Palette: Bildschirmfarbe festhalten, CMYK der ersten Veredelung
                values["palette_color"] = palette.get(entry.get("paletteColor"))
                if values["palette_color"] is None:
                    raise ValidationError("Farbe nicht in der Palette.")
                resolved = values["palette_color"].resolve(first_finishing)
                values["color"], values["cmyk"] = resolved.hex, resolved.cmyk
        except ValidationError as error:
            raise ValidationError(f"Ebene {number}: {' '.join(error.messages)}") from None
        result.append(values)
    return result


# --- Erzeugen ---------------------------------------------------------------------------


def _source_cache():
    cache = {}

    def source(values, text=None):
        """Quellbild der Ebene; personalisierbare Texte als ganze Zeile, wahlweise mit anderem Text."""
        if values["kind"] == Layer.Kind.MOTIF:
            key = ("motif", values["motif"].pk)
            if key not in cache:
                with values["motif"].image.open("rb") as handle:
                    cache[key] = Image.open(handle).convert("RGBA")
        else:
            text = values["text"] if text is None else text
            line = bool(values.get("personalization"))
            key = ("text", values["font"].pk, text, line)
            if key not in cache:
                cache[key] = render.text_source(text, values["font"].file.path, line=line)
        return cache[key]

    return source


def _field_id(values):
    field = values.get("personalization")
    return getattr(field, "pk", field)


def product_finishing(product):
    """Die erste Veredelung des Artikels: Das Artikelbild selbst zeigt ihren Effekt."""
    choice = product.finishings.select_related("finishing").first()
    return choice.finishing if choice else None


def finishing_signature(product):
    """Was die Designbilder eines Artikels bestimmt: seine Veredelungen mit Effekt, in Reihenfolge."""
    return [(choice.pk, choice.finishing.effect) for choice in product.finishings.select_related("finishing")]


def finishing_choice(product, product_finishing_id=None):
    """Veredelung des Artikels (ProductFinishing) zur ID; ohne passende Angabe die erste, ohne Veredelung None."""
    choices = list(product.finishings.select_related("finishing"))
    chosen = next((c for c in choices if str(c.pk) == str(product_finishing_id)), None) if product_finishing_id else None
    return chosen or (choices[0] if choices else None)


def effect_for(product, finishing_id=None):
    """Effekt für eine Veredelung des Artikels (ProductFinishing-ID); ohne Angabe die erste, ohne Veredelung Druck."""
    chosen = finishing_choice(product, finishing_id)
    return chosen.finishing.effect if chosen else Finishing.Effect.PRINT


def layer_colors(layer_values, finishing_id=None):
    """Farbe je Ebene: Palettenfarben mit ihrer aktuellen Bildschirmfarbe, sonst wie gewählt.

    Die Bildschirmfarbe ist bei allen Veredelungen gleich; `finishing_id` bleibt für die Aufrufer.
    """
    return tuple(
        values["palette_color"].hex if values.get("palette_color") and values["color"] else values["color"]
        for values in layer_values
    )


def specs_for(layer_values, effect=Finishing.Effect.PRINT, finishing_id=None, personal=None):
    """Feldwerte (aus parse_layers oder gespeicherten Ebenen) → LayerSpec für die sichtbaren Ebenen.

    personal: Was personalisierbare Texte zeigen – None: nichts (fertige Artikelbilder),
    PLACEHOLDER: ihren Platzhalter, {Feld-ID: Text}: den eingegebenen Text, gleich hoch und um die
    Mitte der Ebene so viel breiter oder schmaler wie er im Vergleich zum Platzhalter ist.
    """
    source = _source_cache()
    specs = []
    for values, color in zip(layer_values, layer_colors(layer_values, finishing_id)):
        if not values["visible"]:
            continue
        corners, image = values["corners"], None
        field_id = _field_id(values)
        if field_id is not None:
            if personal is None:
                continue
            if personal != PLACEHOLDER:
                text = personal.get(field_id)
                if not text:
                    continue
                image = source(values, text)
                ratio = image.width / max(1, source(values).width)
                corners = render.stretch_corners(corners, ratio)
        specs.append(render.LayerSpec(source=image or source(values), corners=corners, color=color, effect=effect))
    return specs


def has_fixed_layers(layer_values):
    """Gibt es sichtbare Ebenen, die das fertige Artikelbild zeigt (also keine personalisierbaren)?"""
    return any(values["visible"] and _field_id(values) is None for values in layer_values)


def saved_values(design):
    return [
        {
            "kind": layer.kind, "motif": layer.motif, "font": layer.font, "text": layer.text, "color": layer.color,
            "cmyk": layer.cmyk, "palette_color": layer.palette_color, "corners": layer.corners,
            "visible": layer.visible, "sort_order": layer.sort_order, "personalization": layer.personalization,
        }
        for layer in design.layers.select_related("motif", "font", "palette_color", "personalization")
        .prefetch_related("palette_color__shades")
    ]


def _open_template(design):
    with design.template.open("rb") as handle, Image.open(handle) as template:
        return template.copy()  # unabhängig von der geschlossenen Datei


def render_design(design, layer_values, max_size=None, min_size=render.MIN_SIZE, choice=None, personal=None):
    """Bild mit den Ebenen für eine Veredelung des Artikels (ProductFinishing); ohne Angabe die erste.

    Der Effekt und die Ausprägung der Palettenfarben kommen von dieser Veredelung.
    personal: siehe specs_for.
    """
    choice = choice or finishing_choice(design.image.product)
    effect = choice.finishing.effect if choice else Finishing.Effect.PRINT
    specs = specs_for(layer_values, effect, choice.finishing_id if choice else None, personal=personal)
    return render.render(_open_template(design), specs, max_size=max_size, min_size=min_size)


@transaction.atomic
def save_design(design, layer_values):
    """Ebenen ersetzen und das Artikelbild neu erzeugen. Ohne sichtbare Ebene zeigt es wieder das Foto."""
    design.layers.all().delete()
    Layer.objects.bulk_create([Layer(design=design, **values) for values in layer_values])
    image = _generate(design, layer_values)
    design.save()  # updated_at
    return image


def _generate(design, layer_values):
    """Artikelbild aus den Ebenen erzeugen, dazu je weiterer Veredelung des Artikels eine Fassung.

    Ohne sichtbare Ebene zeigt das Artikelbild wieder das Foto, Fassungen entfallen. Personalisierbare
    Texte zählen dabei nicht: Die Artikelbilder zeigen sie nie.
    """
    image = design.image
    choices = list(image.product.finishings.select_related("finishing"))
    variants = {v.finishing_id: v for v in image.finishing_images.all()}
    if not has_fixed_layers(layer_values):
        with design.template.open("rb") as handle:
            image.image.save(Path(design.template.name).name, ContentFile(handle.read()), save=True)
        image.finishing_images.all().delete()
        return image

    template = _open_template(design)
    encoded = {}  # gleicher Effekt und gleiche Farben bei zwei Veredelungen: nur einmal rechnen

    def content(choice):
        effect = choice.finishing.effect if choice else Finishing.Effect.PRINT
        finishing_id = choice.finishing_id if choice else None
        key = (effect, layer_colors(layer_values, finishing_id))
        if key not in encoded:
            encoded[key] = render.encode(render.render(template, specs_for(layer_values, effect, finishing_id)))
        return ContentFile(encoded[key])

    image.image.save("design.jpg", content(choices[0] if choices else None), save=True)
    for choice in choices[1:]:
        variant = variants.pop(choice.pk, None) or FinishingImage(product_image=image, finishing=choice)
        variant.image.save("design.jpg", content(choice), save=True)
    for stale in variants.values():  # Veredelung nicht mehr am Artikel oder jetzt die erste
        stale.delete()
    return image


@transaction.atomic
def regenerate_product(product):
    """Alle Designbilder eines Artikels neu erzeugen, z. B. nachdem seine Veredelung geändert wurde.

    Gibt die Anzahl der erzeugten Bilder zurück.
    """
    designs = Design.objects.filter(image__product=product).select_related("image__product")
    count = 0
    for design in designs:
        values = saved_values(design)
        if has_fixed_layers(values):
            _generate(design, values)
            count += 1
    return count


# --- Personalisierung ---------------------------------------------------------------------


def personalization_layers(product):
    """Alle personalisierbaren Textebenen des Artikels, mit Bild und Design."""
    return (
        Layer.objects.filter(design__image__product=product, personalization__isnull=False)
        .select_related("design__image", "font", "palette_color", "personalization")
        .prefetch_related("palette_color__shades", "design__image__restrict_to")
        .order_by("design__image__sort_order", "design__image_id", "sort_order")
    )


def image_fits(image, value_ids):
    """Passt das Bild zur Auswahl? Je Merkmal, auf das es beschränkt ist, muss der gewählte Wert dabei sein."""
    allowed = {}
    for value in image.restrict_to.all():
        allowed.setdefault(value.attribute_id, set()).add(value.pk)
    chosen = set(value_ids)
    return all(ids & chosen for ids in allowed.values())


def layer_for(product, field_id, value_ids):
    """Die Textebene, die für das Feld bei dieser Variante gilt: auf dem ersten passenden Bild,
    sonst auf irgendeinem Bild des Artikels; None, wenn das Feld in keinem Design vorkommt."""
    layers = [layer for layer in personalization_layers(product) if layer.personalization_id == field_id]
    return next((layer for layer in layers if image_fits(layer.design.image, value_ids)), layers[0] if layers else None)


def ordered_look(layer, finishing_id):
    """Schrift und Farbe für die Bestellung aus der Ebene, die Farbe in der Ausprägung der Veredelung."""
    if layer is None:
        return {"font_name": "", "color_name": "", "color_hex": "", "color_cmyk": "", "color_code": ""}
    if layer.palette_color:
        resolved = layer.palette_color.resolve(finishing_id)
        color = {"color_name": resolved.name, "color_hex": resolved.hex, "color_cmyk": resolved.cmyk,
                 "color_code": resolved.code}
    else:
        color = {"color_name": "", "color_hex": layer.color, "color_cmyk": layer.cmyk, "color_code": ""}
    return {"font_name": layer.font.name if layer.font else "", **color}


def personalized_image(product, value_ids, texts, product_finishing_id=None, field=None, max_size=PREVIEW_SIZE):
    """Artikelbild mit eingegebenen Namen (JPEG-Bytes) oder None.

    texts: {Feld-ID: Text}. Gezeichnet wird das Design des Bilds, auf dem `field` (sonst das erste
    Feld mit Text) für diese Variante steht, mit dem Effekt der Veredelung.
    """
    field_id = field.pk if field else next((fid for fid, text in texts.items() if text), None)
    layer = layer_for(product, field_id, value_ids) if field_id else None
    if layer is None:
        return None
    choice = finishing_choice(product, product_finishing_id)
    image = render_design(layer.design, saved_values(layer.design), max_size=max_size, min_size=min(max_size, render.MIN_SIZE),
                          choice=choice, personal=texts)
    return render.encode(image)


def create_personalization(product, label):
    """Neue Personalisierung mit Standardregeln, z. B. aus dem Designer heraus."""
    label = " ".join(str(label or "").split())[:100]
    if not label:
        raise ValidationError("Bitte eine Bezeichnung angeben.")
    last = product.personalization_fields.order_by("-sort_order").first()
    return PersonalizationField.objects.create(
        product=product, label=label, sort_order=(last.sort_order + 1) if last else 0
    )


@transaction.atomic
def add_personalization_layer(product_image, field, font, area, palette_color=None, color="#000000"):
    """Verknüpfte Textebene aus einem Bereich in Prozent anlegen (Demo-Daten, Katalogimport).

    Großbuchstaben füllen die Höhe des Bereichs (render.area_corners). Legt das Design bei Bedarf an;
    das Artikelbild bleibt unverändert, weil es personalisierbare Texte nicht zeigt.
    """
    design = start_design(product_image)
    with design.template.open("rb") as handle, Image.open(handle) as template:
        size = template.size
    text = field.placeholder
    first = product_image.product.finishings.first()
    if palette_color is not None:
        resolved = palette_color.resolve(first.finishing_id if first else None)
        color, cmyk = resolved.hex, resolved.cmyk
    else:
        cmyk = ""
    last = design.layers.order_by("-sort_order").first()
    return Layer.objects.create(
        design=design, kind=Layer.Kind.TEXT, text=text, font=font, color=color, cmyk=cmyk,
        palette_color=palette_color, personalization=field,
        corners=render.area_corners(area, size, font.file.path, text),
        visible=True, sort_order=(last.sort_order + 1) if last else 1,
    )


def personalization_overview(product):
    """Je Personalisierung des Artikels: ihre Textebenen (mit Bild) und Warnungen für die Verwaltung.

    Gewarnt wird, wenn das Feld in keinem Design steht, wenn es für eine lieferbare Variante kein
    passendes Bild mit dem Feld gibt (dort gälten Schrift und Farbe eines anderen Bilds), wenn die
    Ebenen verschiedene Schriften nutzen und wenn einer Schrift erlaubte Sonderzeichen fehlen.
    """
    from catalog.personalization import missing_glyphs

    layers = list(personalization_layers(product))
    restricting = {
        value.attribute_id for image in product.images.prefetch_related("restrict_to") for value in image.restrict_to.all()
    }
    variants = list(product.variants.filter(is_available=True).prefetch_related("values__attribute"))
    result = []
    for field in product.personalization_fields.all():
        own = [layer for layer in layers if layer.personalization_id == field.pk]
        warnings = []
        if not own:
            warnings.append(
                "Noch in keinem Design verwendet: Der Shop zeigt den Namen nicht auf dem Artikel, und für die "
                "Bestellung fehlen Schrift und Farbe. Verknüpfe im Designer eine Textebene mit dieser Personalisierung."
            )
        else:
            uncovered, partly = set(), False
            for variant in variants:
                values = list(variant.values.all())
                if not any(image_fits(layer.design.image, [v.pk for v in values]) for layer in own):
                    labels = {f"{v.attribute.name} {v.value}" for v in values if v.attribute_id in restricting}
                    uncovered |= labels
                    partly = partly or not labels
            if uncovered or partly:
                which = ", ".join(sorted(uncovered)) if uncovered else "einige Varianten"
                warnings.append(
                    f"Kein Bild mit dieser Personalisierung für {which}: Dort gelten Schrift und Farbe eines "
                    "anderen Bilds, und der Shop zeigt den Namen erst auf diesem."
                )
            fonts = {layer.font for layer in own}
            if len(fonts) > 1:
                warnings.append("Unterschiedliche Schriften: " + ", ".join(sorted(f.name for f in fonts)) + ".")
            for font in sorted(fonts, key=lambda f: f.name):
                missing = missing_glyphs(font, field.extra_chars)
                if missing:
                    warnings.append(
                        f"Die Schrift „{font}“ enthält diese erlaubten Zeichen nicht: {' '.join(missing)} – "
                        "sie würden als Ersatzzeichen erscheinen."
                    )
        images = list({layer.design.image_id: layer.design.image for layer in own}.values())
        result.append({"field": field, "images": images, "warnings": warnings})
    return result
